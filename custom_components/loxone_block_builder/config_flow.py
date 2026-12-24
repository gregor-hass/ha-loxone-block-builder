"""Config flow for Loxone Block Builder: Miniserver address and login."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .block_flow import BlockSubentryFlow
from .tagged import SUBENTRY_TYPE
from .tagged_flow import TaggedSubentryFlow
from .const import DEFAULT_PORT, DOMAIN
from .miniserver import CannotConnect, InvalidAuth, fetch_structure

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): TextSelector(),
        vol.Required(CONF_PORT, default=DEFAULT_PORT): NumberSelector(
            NumberSelectorConfig(min=1, max=65535, mode=NumberSelectorMode.BOX)
        ),
        vol.Required(CONF_USERNAME): TextSelector(),
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
        vol.Required(CONF_VERIFY_SSL, default=True): bool,
    }
)


class LoxoneBlockBuilderConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for the Miniserver and check the login by reading its structure file."""

    VERSION = 3

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Blocks are subentries of the Miniserver entry ("Add Loxone block")."""
        return {"block": BlockSubentryFlow, SUBENTRY_TYPE: TaggedSubentryFlow}

    async def _validate(self, data: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, str]]:
        """Try to read the structure file. Return (structure, errors)."""
        try:
            structure = await fetch_structure(
                async_get_clientsession(self.hass),
                data[CONF_HOST],
                int(data[CONF_PORT]),
                data[CONF_USERNAME],
                data[CONF_PASSWORD],
                data.get(CONF_VERIFY_SSL, True),
            )
        except InvalidAuth:
            return None, {"base": "invalid_auth"}
        except CannotConnect as err:
            _LOGGER.debug("Cannot connect: %s", err)
            return None, {"base": "cannot_connect"}
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error")
            return None, {"base": "unknown"}
        return structure, {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Enter the Miniserver address and login."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input[CONF_PORT] = int(user_input[CONF_PORT])
            structure, errors = await self._validate(user_input)
            if structure is not None:
                ms_info = structure.get("msInfo", {})
                await self.async_set_unique_id(ms_info.get("serialNr"))
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=ms_info.get("msName") or "Loxone Miniserver",
                    data=user_input,
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change address, port, login or SSL; blocks and settings are kept.

        An empty password keeps the stored one. It must be the same Miniserver
        (same serial number).
        """
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, **user_input, CONF_PORT: int(user_input[CONF_PORT])}
            if not user_input.get(CONF_PASSWORD):
                data[CONF_PASSWORD] = entry.data[CONF_PASSWORD]
            structure, errors = await self._validate(data)
            if structure is not None:
                await self.async_set_unique_id(structure.get("msInfo", {}).get("serialNr"))
                self._abort_if_unique_id_mismatch(reason="wrong_miniserver")
                return self.async_update_reload_and_abort(entry, data=data)
        schema = vol.Schema(
            {
                vol.Required(CONF_HOST): TextSelector(),
                vol.Required(CONF_PORT): NumberSelector(
                    NumberSelectorConfig(min=1, max=65535, mode=NumberSelectorMode.BOX)
                ),
                vol.Required(CONF_USERNAME): TextSelector(),
                vol.Optional(CONF_PASSWORD): PASSWORD_SELECTOR,
                vol.Required(CONF_VERIFY_SSL): bool,
            }
        )
        current = {k: v for k, v in entry.data.items() if k != CONF_PASSWORD}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or current),
            errors=errors,
            description_placeholders={
                "local_https": "https://192-168-1-10.SERIAL.dyndns.loxonecloud.com",
                "cloud_dns": "dns.loxonecloud.com",
            },
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start re-login when the Miniserver rejects the stored password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Enter a new username and password."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, **user_input}
            structure, errors = await self._validate(data)
            if structure is not None:
                return self.async_update_reload_and_abort(entry, data=data)
        schema = vol.Schema(
            {
                vol.Required(CONF_USERNAME, default=entry.data[CONF_USERNAME]): TextSelector(),
                vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
            }
        )
        return self.async_show_form(step_id="reauth_confirm", data_schema=schema, errors=errors)
