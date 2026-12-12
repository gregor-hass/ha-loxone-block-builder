"""Read-only sensors: what the Miniserver structure contains."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_PYLOXONE_ENTRY_ID, DOMAIN, PYLOXONE_DOMAIN
from .pyloxone import controls_of_type, get_structure, miniserver_serial, named_items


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
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the structure sensors."""
    structure = get_structure(hass, entry.data[CONF_PYLOXONE_ENTRY_ID]) or {}
    serial = miniserver_serial(structure)
    async_add_entities(StructureSensor(entry, d, serial) for d in SENSORS)


class StructureSensor(SensorEntity):
    """Count of rooms, categories or blocks, with the full list as an attribute."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_should_poll = True  # cheap: reads memory PyLoxone already holds

    entity_description: StructureSensorDescription

    def __init__(
        self,
        entry: ConfigEntry,
        description: StructureSensorDescription,
        miniserver_serial_nr: str | None,
    ) -> None:
        """Initialize the sensor."""
        self.entity_description = description
        self._pyloxone_entry_id = entry.data[CONF_PYLOXONE_ENTRY_ID]
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Loxone Block Builder",
            manufacturer="Loxone Block Builder",
            sw_version="0.2.0",
        )
        if miniserver_serial_nr:
            self._attr_device_info["via_device"] = (PYLOXONE_DOMAIN, miniserver_serial_nr)
        self._items: list[dict[str, Any]] = []

    async def async_added_to_hass(self) -> None:
        """Read the structure once when added."""
        self._read()

    async def async_update(self) -> None:
        """Re-read the structure from PyLoxone."""
        self._read()

    def _read(self) -> None:
        structure = get_structure(self.hass, self._pyloxone_entry_id)
        self._attr_available = structure is not None
        self._items = self.entity_description.items_fn(structure) if structure else []
        self._attr_native_value = len(self._items)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The full list, as name and uuid (blocks also carry room and category)."""
        return {"items": self._items}
