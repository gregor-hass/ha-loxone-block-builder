"""Read-only sensors: what the Miniserver structure contains, and live states."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import EntityCategory, UnitOfPower
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import LoxoneBlockBuilderConfigEntry
from .block_flow import (
    CONF_BLOCK_TYPE,
    CONF_CATEGORY,
    CONF_INPUTS,
    CONF_ROOM,
    STATUS_APPLIED,
    STATUS_DRAFT,
)
from .blocks import BLOCK_TYPES
from .const import DOMAIN
from .coordinator import StructureCoordinator
from .miniserver import controls_of_type, named_items
from .output_entities import BlockOutputEntity
from .outputs import WALLBOX_OUTPUTS
from .tagged import CONF_ITEMS, SUBENTRY_TYPE, classify, current_entity_id, tagged_entities


@dataclass(frozen=True, kw_only=True)
class StructureSensorDescription(SensorEntityDescription):
    """A sensor whose state is a count and whose attribute is the list."""

    items_fn: Callable[[dict[str, Any]], list[dict[str, Any]]]


SENSORS: tuple[StructureSensorDescription, ...] = (
    StructureSensorDescription(
        key="rooms",
        translation_key="rooms",
        icon="mdi:floor-plan",
        items_fn=lambda s: named_items(s, "rooms"),
    ),
    StructureSensorDescription(
        key="categories",
        translation_key="categories",
        icon="mdi:shape",
        items_fn=lambda s: named_items(s, "cats"),
    ),
    StructureSensorDescription(
        key="wallboxes",
        translation_key="wallboxes",
        icon="mdi:ev-station",
        items_fn=lambda s: controls_of_type(s, "Wallbox2"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LoxoneBlockBuilderConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the structure sensors."""
    coordinator = entry.runtime_data
    async_add_entities(StructureSensor(coordinator, d) for d in SENSORS)
    async_add_entities([LiveConnectionSensor(coordinator)])
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type == SUBENTRY_TYPE:
            async_add_entities([TaggedStatusSensor(hass, subentry)], config_subentry_id=subentry_id)
            continue
        if subentry.subentry_type != "block":
            continue
        definition = BLOCK_TYPES[subentry.data[CONF_BLOCK_TYPE]]
        entities: list[SensorEntity] = [BlockStatusSensor(subentry)]
        if definition.control_type == "Wallbox2":
            entities.append(ChargingModeSensor(coordinator, subentry))
            entities += [OutputSensor(coordinator, subentry, o) for o in WALLBOX_OUTPUTS if not o.binary]
        async_add_entities(entities, config_subentry_id=subentry_id)


@callback
def async_register_devices(entry: LoxoneBlockBuilderConfigEntry, hass: HomeAssistant) -> None:
    """The hub device and one named device per block, before the platforms start.

    Every block entity then gets the block's name in its entity ID.
    """
    registry = dr.async_get(hass)
    hub = registry.async_get_or_create(
        config_entry_id=entry.entry_id, **_hub_device(entry.runtime_data)
    )
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type == SUBENTRY_TYPE:
            device = registry.async_get_or_create(
                config_entry_id=entry.entry_id,
                config_subentry_id=subentry_id,
                identifiers={(DOMAIN, subentry_id)},
                name=subentry.title,
                manufacturer="Loxone Block Builder",
                model="Tagged entities",
            )
            if device.via_device_id != hub.id:
                registry.async_update_device(device.id, via_device_id=hub.id)
            continue
        if subentry.subentry_type != "block":
            continue
        definition = BLOCK_TYPES[subentry.data[CONF_BLOCK_TYPE]]
        device = registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            config_subentry_id=subentry_id,
            identifiers={(DOMAIN, subentry_id)},
            name=subentry.title,
            manufacturer="Loxone Block Builder",
            model=f"{definition.label} ({definition.control_type})",
        )
        if device.via_device_id != hub.id:
            # Set by id: works on every supported Home Assistant version.
            registry.async_update_device(device.id, via_device_id=hub.id)


def _hub_device(coordinator: StructureCoordinator) -> dict[str, Any]:
    """The Miniserver device's fields, as a plain dict for the device registry."""
    entry = coordinator.config_entry
    return {
        "identifiers": {(DOMAIN, entry.entry_id)},
        "name": f"Loxone Block Builder ({entry.title})",
        "manufacturer": "Loxone Block Builder",
        "serial_number": (coordinator.data or {}).get("msInfo", {}).get("serialNr"),
    }


def hub_device_info(coordinator: StructureCoordinator) -> DeviceInfo:
    """The Miniserver device that the sensors and blocks belong to."""
    return DeviceInfo(**_hub_device(coordinator))


class StructureSensor(CoordinatorEntity[StructureCoordinator], SensorEntity):
    """Count of rooms, categories or blocks, with the full list as an attribute."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT

    entity_description: StructureSensorDescription

    def __init__(
        self, coordinator: StructureCoordinator, description: StructureSensorDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{description.key}"
        self._attr_device_info = hub_device_info(coordinator)

    @property
    def _items(self) -> list[dict[str, Any]]:
        return self.entity_description.items_fn(self.coordinator.data or {})

    @property
    def native_value(self) -> int:
        """Number of items."""
        return len(self._items)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The full list, as name and uuid (blocks also carry room and category)."""
        return {"items": self._items}


class BlockStatusSensor(SensorEntity):
    """Status of one block draft (one per "Loxone block" subentry)."""

    _attr_has_entity_name = True
    _attr_translation_key = "block_status"
    _attr_icon = "mdi:puzzle"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [STATUS_DRAFT, STATUS_APPLIED]

    def __init__(self, subentry: ConfigSubentry) -> None:
        """Initialize from the subentry."""
        data = subentry.data
        definition = BLOCK_TYPES[data[CONF_BLOCK_TYPE]]
        self._attr_unique_id = f"{subentry.subentry_id}_status"
        self._attr_native_value = data.get("status", STATUS_DRAFT)
        # The device itself is created in async_setup_entry.
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, subentry.subentry_id)})
        self._attr_extra_state_attributes = {
            "block_type": definition.control_type,
            "room": (data.get(CONF_ROOM) or {}).get("name"),
            "category": (data.get(CONF_CATEGORY) or {}).get("name"),
            "inputs": {
                i.loxone: data.get(CONF_INPUTS, {}).get(i.key) for i in definition.inputs
            },
        }


class TaggedStatusSensor(SensorEntity):
    """Loxone sync: draft or applied, and which tagged entities are not set up yet."""

    _attr_has_entity_name = True
    _attr_translation_key = "block_status"
    _attr_icon = "mdi:tag-arrow-right"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [STATUS_DRAFT, STATUS_APPLIED]

    def __init__(self, hass: HomeAssistant, subentry: ConfigSubentry) -> None:
        self._items = dict(subentry.data.get(CONF_ITEMS) or {})
        self._attr_unique_id = f"{subentry.subentry_id}_status"
        self._attr_native_value = subentry.data.get("status", STATUS_DRAFT)
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, subentry.subentry_id)})

    async def async_added_to_hass(self) -> None:
        # Tags change at any time: look again when labels are edited.
        self.async_on_remove(self.hass.bus.async_listen(
            er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_updated
        ))

    @callback
    def _registry_updated(self, _event) -> None:
        self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Synced entities, tagged ones not set up yet, and set-up ones no longer tagged."""
        tagged = tagged_entities(self.hass)
        ids = {e.id for e in tagged}
        return {
            "synced": {
                current_entity_id(self.hass, rid, i.get("entity_id", "")): i["name"]
                for rid, i in self._items.items()
            },
            "tagged_not_set_up": [
                e.entity_id for e in tagged if e.id not in self._items
                and classify(self.hass.states.get(e.entity_id), e.entity_id)[0] is not None
            ],
            "cannot_be_mapped": [
                e.entity_id for e in tagged
                if classify(self.hass.states.get(e.entity_id), e.entity_id)[0] is None
            ],
            "no_longer_tagged": [
                current_entity_id(self.hass, rid, i.get("entity_id", ""))
                for rid, i in self._items.items() if rid not in ids
            ],
        }


LIVE_STATUSES = ["connecting", "connected", "disconnected", "login_refused", "stopped"]
MANUAL_MODE_ID = 99


class LiveConnectionSensor(SensorEntity):
    """State of the live (websocket) connection to the Miniserver."""

    _attr_has_entity_name = True
    _attr_translation_key = "live_connection"
    _attr_icon = "mdi:lan-connect"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = LIVE_STATUSES
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, coordinator: StructureCoordinator) -> None:
        """Initialize."""
        self._live = coordinator.live
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_live_connection"
        self._attr_device_info = hub_device_info(coordinator)

    async def async_added_to_hass(self) -> None:
        """Follow the connection."""
        if self._live is not None:
            self.async_on_remove(self._live.listen(self._changed))

    @callback
    def _changed(self) -> None:
        # Called for every batch of states too; write when the status changes and once
        # the first states arrive after connecting (not for every batch).
        key = (self.native_value, self._live.detail, bool(self._live.values))
        if key != getattr(self, "_seen", None):
            self._seen = key
            self.async_write_ha_state()

    @property
    def native_value(self) -> str | None:
        """connecting, connected, disconnected, login_refused or stopped."""
        status = self._live.status if self._live is not None else "stopped"
        return status if status in LIVE_STATUSES else "disconnected"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Why it is not connected, and how many states it receives."""
        if self._live is None:
            return {}
        return {"detail": self._live.detail, "states": len(self._live.values)}


def mode_names(text: Any) -> dict[int, str]:
    """Mode id -> name from the Wallbox "modes" state (a JSON list as text)."""
    try:
        modes = json.loads(text) if isinstance(text, str) else text
    except ValueError:
        return {}
    names: dict[int, str] = {}
    for mode in modes if isinstance(modes, list) else []:
        try:
            mode_id = int(mode.get("id"))
        except (AttributeError, TypeError, ValueError):
            continue
        names[mode_id] = (mode.get("name") or "").strip()
    return names


class ChargingModeSensor(CoordinatorEntity[StructureCoordinator], SensorEntity):
    """The Wallbox block's current charging mode, live from the Miniserver."""

    _attr_has_entity_name = True
    _attr_translation_key = "charging_mode"
    _attr_icon = "mdi:ev-plug-type2"

    def __init__(self, coordinator: StructureCoordinator, subentry: ConfigSubentry) -> None:
        """Initialize from the block's subentry."""
        super().__init__(coordinator)
        self._live = coordinator.live
        self._block_name = subentry.data.get("name", subentry.title)
        self._attr_unique_id = f"{subentry.subentry_id}_charging_mode"
        chosen = ((subentry.data.get("charging") or {}).get("sensor_name") or "").strip()
        # Home Assistant puts the device (block) name in front; do not repeat it.
        device = subentry.title.strip()
        if device and chosen.casefold().startswith(device.casefold() + " "):
            chosen = chosen[len(device):].strip()
            chosen = chosen[:1].upper() + chosen[1:]
        if chosen:
            self._attr_name = chosen  # the name chosen in the block dialog
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, subentry.subentry_id)})

    async def async_added_to_hass(self) -> None:
        """Follow the live states."""
        await super().async_added_to_hass()
        if self._live is not None:
            self.async_on_remove(self._live.listen(self._changed))

    @callback
    def _changed(self) -> None:
        state = self._states()
        key = (self._live.values.get(state.get("mode")), self._live.values.get(state.get("modes")),
               self._live.values.get(state.get("limit")), self.available)
        if key != getattr(self, "_seen", None):
            self._seen = key
            self.async_write_ha_state()

    def _control(self) -> dict[str, Any] | None:
        """The block in the structure (by name), once its program runs on the Miniserver."""
        found = [c for c in controls_of_type(self.coordinator.data or {}, "Wallbox2")
                 if c.get("name") == self._block_name]
        return found[0] if len(found) == 1 else None

    def _states(self) -> dict[str, str]:
        control = self._control()
        return ((control or {}).get("structure") or {}).get("states") or {}

    @property
    def available(self) -> bool:
        """Only with a live connection and the block in the running program."""
        return (
            super().available and self._live is not None and self._live.status == "connected"
            and self._live.values.get(self._states().get("mode")) is not None
        )

    def _mode(self) -> tuple[int | None, dict[int, str]]:
        states = self._states()
        value = self._live.values.get(states.get("mode")) if self._live else None
        names = mode_names(self._live.values.get(states.get("modes"))) if self._live else {}
        try:
            return (int(value) if value is not None else None), names
        except (TypeError, ValueError):
            return None, names

    @staticmethod
    def _label(mode_id: int, names: dict[int, str]) -> str:
        if names.get(mode_id):
            return names[mode_id]
        return "Manual" if mode_id == MANUAL_MODE_ID else f"Mode {mode_id}"

    @property
    def native_value(self) -> str | None:
        """The mode's name (as set in Loxone), else "Mode <n>" or "Manual"."""
        mode_id, names = self._mode()
        return None if mode_id is None else self._label(mode_id, names)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Mode number, all mode names and the current power limit (kW)."""
        mode_id, names = self._mode()
        limit = self._live.values.get(self._states().get("limit")) if self._live else None
        details = (((self._control() or {}).get("structure") or {}).get("details") or {})
        return {
            "mode_id": mode_id,
            "modes": {str(k): self._label(k, names) for k in sorted(names)},
            "limit_kw": limit,
            # Which modes only the logic can select (from the app's structure file).
            "set_by_logic": [m.get("id") for m in details.get("modes") or [] if m.get("setByLogic")],
        }


class OutputSensor(BlockOutputEntity, SensorEntity):
    """A number output of the block (power setpoint in kW, priority)."""

    def __init__(self, coordinator, subentry, output) -> None:
        super().__init__(coordinator, subentry, output)
        if output.unit == "kW":
            self._attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
            self._attr_device_class = SensorDeviceClass.POWER
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float | None:
        value = self._value()
        return None if value is None else float(value)

