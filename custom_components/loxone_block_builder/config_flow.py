"""Config flow for Loxone Block Builder."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN


class LoxoneBlockBuilderConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the setup dialog.

    Hello world version: one confirm step, no fields. The Miniserver host and
    credentials will be asked here later.
    """

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show a confirm step, then create the entry."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        if user_input is not None:
            return self.async_create_entry(title="Loxone Block Builder", data={})

        return self.async_show_form(step_id="user")
