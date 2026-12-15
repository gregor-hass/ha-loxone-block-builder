"""Diagnostics: connection info, program checks and the Wallbox template.

Never includes the login or the full program (it contains credentials).
"""

from __future__ import annotations

import dataclasses
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import LoxoneBlockBuilderConfigEntry
from .blocks import WALLBOX
from .program import extract_template
from .program_access import async_check_program

TO_REDACT = {CONF_HOST, CONF_PASSWORD, CONF_USERNAME, "serialNr", "macAddress"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: LoxoneBlockBuilderConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    info: dict[str, Any] = {"entry": async_redact_data(dict(entry.data), TO_REDACT)}
    try:
        _, _, result, xml = await async_check_program(hass, dict(entry.data))
        info["program_check"] = dataclasses.asdict(result) | {"ok": result.ok}
        if xml is not None:
            info["wallbox_template"] = await hass.async_add_executor_job(
                extract_template, xml, WALLBOX.program_type
            )
    except Exception as err:  # noqa: BLE001 - diagnostics must not fail
        info["program_error"] = f"{type(err).__name__}: {err}"
    return info
