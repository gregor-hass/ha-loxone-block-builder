"""Shared base of the block output entities (binary sensors and sensors)."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import StructureCoordinator
from .outputs import CONF_OUTPUTS, BlockOutput, block_control, output_value


class BlockOutputEntity(CoordinatorEntity[StructureCoordinator]):
    """One output of the block, live from the Miniserver; read-only."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: StructureCoordinator, subentry: ConfigSubentry,
                 output: BlockOutput) -> None:
        super().__init__(coordinator)
        self._live = coordinator.live
        self._data = dict(subentry.data)
        self._output = output
        self._attr_unique_id = f"{subentry.subentry_id}_{output.key}"
        self._attr_translation_key = output.key
        self._attr_icon = output.icon
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, subentry.subentry_id)})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._live is not None:
            self.async_on_remove(self._live.listen(self._changed))

    def _raw(self) -> Any:
        control = block_control(self.coordinator.data, self._data) or {}
        state = (control.get("states") or {}).get(self._output.state)
        return self._live.values.get(state) if self._live is not None and state else None

    def _value(self) -> bool | float | None:
        return output_value(self._output, self._raw())

    @callback
    def _changed(self) -> None:
        key = (self._raw(), self.available)
        if key != getattr(self, "_seen", None):
            self._seen = key
            self.async_write_ha_state()

    @property
    def available(self) -> bool:
        """Only with a live connection and the state reported by the block."""
        return (
            super().available and self._live is not None and self._live.status == "connected"
            and self._value() is not None
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The raw value and, if wired, the entity it is forwarded to."""
        return {
            "value": self._raw(),
            "wired_to": (self._data.get(CONF_OUTPUTS) or {}).get(self._output.key),
        }
