"""Read-only access to the Miniserver connection that PyLoxone already holds.

PyLoxone keeps one coordinator per config entry in ``hass.data["loxone"]``.
Its ``miniserver.lox_config.json`` is the parsed structure file
(``LoxAPP3.json``): rooms, categories, controls and Miniserver info.

This module only reads. It sends nothing to the Miniserver.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant

from .const import PYLOXONE_DOMAIN


def loaded_pyloxone_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """Return the PyLoxone config entries that are set up and running."""
    return [
        entry
        for entry in hass.config_entries.async_entries(PYLOXONE_DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]


def get_structure(hass: HomeAssistant, pyloxone_entry_id: str) -> dict[str, Any] | None:
    """Return PyLoxone's parsed structure file, or None if it is not available."""
    coordinator = hass.data.get(PYLOXONE_DOMAIN, {}).get(pyloxone_entry_id)
    miniserver = getattr(coordinator, "miniserver", None)
    lox_config = getattr(miniserver, "lox_config", None)
    structure = getattr(lox_config, "json", None)
    return structure if isinstance(structure, dict) else None


def miniserver_serial(structure: dict[str, Any]) -> str | None:
    """Return the Miniserver serial number from the structure file."""
    return structure.get("msInfo", {}).get("serialNr")


def named_items(structure: dict[str, Any], key: str) -> list[dict[str, str]]:
    """Return rooms or categories (key 'rooms' or 'cats') as a sorted name/uuid list."""
    items = structure.get(key) or {}
    result = [
        {"name": item.get("name", ""), "uuid": item.get("uuid", uuid)}
        for uuid, item in items.items()
    ]
    return sorted(result, key=lambda item: item["name"].casefold())


def controls_of_type(structure: dict[str, Any], control_type: str) -> list[dict[str, Any]]:
    """Return the controls (blocks) of one type, for example 'Wallbox2'."""
    controls = structure.get("controls") or {}
    return [
        {"name": c.get("name", ""), "uuid": uuid, "room": c.get("room"), "cat": c.get("cat")}
        for uuid, c in controls.items()
        if c.get("type") == control_type
    ]
