"""Per block with Home Assistant charging control and no chosen limit entity: the
"Charging limit" number (kW).

The value lives in Home Assistant (restored after a restart, 11 kW until changed). The
block's sync switch sends it to the block's "<block> Limit" virtual input, which feeds
the Wallbox's power limit for the Home Assistant mode (input valmode1).
"""

from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import LoxoneBlockBuilderConfigEntry
from .blocks import DEFAULT_LIMIT_KW, own_limit
from .const import DOMAIN


def limit_unique_id(subentry_id: str) -> str:
    """The number's unique ID (the sync looks the entity up by it)."""
    return f"{subentry_id}_charging_limit"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LoxoneBlockBuilderConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """A limit for each Home Assistant-controlled block without a chosen limit entity."""
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type == "block" and own_limit(subentry.data):
            async_add_entities([ChargingLimit(subentry)], config_subentry_id=subentry_id)


class ChargingLimit(RestoreNumber):
    """The power limit of the block's Home Assistant charging mode."""

    _attr_has_entity_name = True
    _attr_translation_key = "charging_limit"
    _attr_icon = "mdi:speedometer"
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_native_min_value = 0.0
    _attr_native_max_value = 22.0
    _attr_native_step = 0.1
    _attr_mode = NumberMode.BOX

    def __init__(self, subentry: ConfigSubentry) -> None:
        """Initialize from the block's subentry."""
        self._attr_unique_id = limit_unique_id(subentry.subentry_id)
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, subentry.subentry_id)})
        self._attr_native_value = DEFAULT_LIMIT_KW

    async def async_added_to_hass(self) -> None:
        """Restore the last value; 11 kW if it was never changed."""
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self._attr_native_value = last.native_value

    async def async_set_native_value(self, value: float) -> None:
        """Set the limit (sent to Loxone by the sync switch while it is on)."""
        self._attr_native_value = value
        self.async_write_ha_state()
