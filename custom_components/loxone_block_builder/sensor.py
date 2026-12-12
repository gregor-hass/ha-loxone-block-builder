"""Read-only sensors: what the Miniserver structure contains."""

from __future__ import annotations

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
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import LoxoneBlockBuilderConfigEntry
from .block_flow import (
    CONF_BLOCK_TYPE,
    CONF_CATEGORY,
    CONF_INPUTS,
    CONF_ROOM,
    STATUS_DRAFT,
)
from .blocks import BLOCK_TYPES
from .const import DOMAIN
from .coordinator import StructureCoordinator
from .miniserver import controls_of_type, named_items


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
    registry = dr.async_get(hass)
    hub = registry.async_get_or_create(
        config_entry_id=entry.entry_id, **hub_device_info(coordinator)
    )
    async_add_entities(StructureSensor(coordinator, d) for d in SENSORS)
    for subentry_id, subentry in entry.subentries.items():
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
        async_add_entities([BlockStatusSensor(subentry)], config_subentry_id=subentry_id)


def hub_device_info(coordinator: StructureCoordinator) -> DeviceInfo:
    """The Miniserver device that the sensors and blocks belong to."""
    entry = coordinator.config_entry
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=f"Loxone Block Builder ({entry.title})",
        manufacturer="Loxone Block Builder",
        serial_number=(coordinator.data or {}).get("msInfo", {}).get("serialNr"),
    )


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
    _attr_options = [STATUS_DRAFT]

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
