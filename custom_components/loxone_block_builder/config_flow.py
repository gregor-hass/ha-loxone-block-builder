"""Config flow for Loxone Block Builder: pick the PyLoxone connection to reuse."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
)

from .const import CONF_PYLOXONE_ENTRY_ID, DOMAIN
from .pyloxone import loaded_pyloxone_entries


class LoxoneBlockBuilderConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the setup dialog."""

    VERSION = 2

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose which PyLoxone Miniserver to use."""
        entries = loaded_pyloxone_entries(self.hass)
        if not entries:
            return self.async_abort(reason="no_pyloxone")

        if user_input is not None:
            entry_id = user_input[CONF_PYLOXONE_ENTRY_ID]
            await self.async_set_unique_id(entry_id)
            self._abort_if_unique_id_configured()
            title = next(e.title for e in entries if e.entry_id == entry_id)
            return self.async_create_entry(
                title=f"Loxone Block Builder ({title})",
                data={CONF_PYLOXONE_ENTRY_ID: entry_id},
            )

        options = [SelectOptionDict(value=e.entry_id, label=e.title) for e in entries]
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_PYLOXONE_ENTRY_ID, default=entries[0].entry_id
                ): SelectSelector(SelectSelectorConfig(options=options)),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)
