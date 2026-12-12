"""Hello world sensor for Loxone Block Builder."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the hello world sensor."""
    async_add_entities([HelloWorldSensor(entry)])


class HelloWorldSensor(SensorEntity):
    """A sensor whose state is always 'Hello, world!'."""

    _attr_has_entity_name = True
    _attr_translation_key = "hello"
    _attr_icon = "mdi:hand-wave"
    _attr_native_value = "Hello, world!"

    def __init__(self, entry: ConfigEntry) -> None:
        """Initialize the sensor."""
        self._attr_unique_id = f"{entry.entry_id}_hello"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Loxone Block Builder",
            manufacturer="Loxone Block Builder",
            sw_version="0.1.0",
        )
