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
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import LoxoneBlockBuilderConfigEntry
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
    async_add_entities(StructureSensor(coordinator, d) for d in SENSORS)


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
        entry = coordinator.config_entry
        ms_info = coordinator.data.get("msInfo", {})
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"Loxone Block Builder ({entry.title})",
            manufacturer="Loxone Block Builder",
            serial_number=ms_info.get("serialNr"),
        )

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
