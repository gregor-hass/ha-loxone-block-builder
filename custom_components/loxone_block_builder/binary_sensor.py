"""Per Wallbox block: its on/off outputs (charging allowed, phase switching, ...)."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import LoxoneBlockBuilderConfigEntry
from .block_flow import CONF_BLOCK_TYPE
from .blocks import BLOCK_TYPES
from .output_entities import BlockOutputEntity
from .outputs import WALLBOX_OUTPUTS


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LoxoneBlockBuilderConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """The binary outputs of each Wallbox block."""
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type != "block":
            continue
        if BLOCK_TYPES[subentry.data[CONF_BLOCK_TYPE]].control_type != "Wallbox2":
            continue
        async_add_entities(
            [OutputBinarySensor(entry.runtime_data, subentry, o) for o in WALLBOX_OUTPUTS if o.binary],
            config_subentry_id=subentry_id,
        )


class OutputBinarySensor(BlockOutputEntity, BinarySensorEntity):
    """An on/off output of the block."""

    @property
    def is_on(self) -> bool | None:
        value = self._value()
        return None if value is None else bool(value)
