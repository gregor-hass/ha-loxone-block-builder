"""Loxone Block Builder: create Loxone function blocks from Home Assistant.

Current version reads the Miniserver structure through PyLoxone. It never
writes to or restarts the Miniserver.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .const import CONF_PYLOXONE_ENTRY_ID
from .pyloxone import get_structure, loaded_pyloxone_entries

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate the hello world entry (version 1) to version 2.

    Version 1 had no settings. Version 2 links to a PyLoxone entry; if exactly
    one exists, it is picked automatically.
    """
    if entry.version == 1:
        candidates = hass.config_entries.async_entries("loxone")
        if len(candidates) != 1:
            _LOGGER.error(
                "Found %s PyLoxone entries, expected 1. Delete Loxone Block Builder "
                "and add it again to choose one",
                len(candidates),
            )
            return False
        hass.config_entries.async_update_entry(
            entry,
            data={CONF_PYLOXONE_ENTRY_ID: candidates[0].entry_id},
            unique_id=candidates[0].entry_id,
            version=2,
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Loxone Block Builder from a config entry."""
    pyloxone_entry_id = entry.data[CONF_PYLOXONE_ENTRY_ID]
    if get_structure(hass, pyloxone_entry_id) is None:
        loaded = [e.entry_id for e in loaded_pyloxone_entries(hass)]
        reason = "not loaded yet" if pyloxone_entry_id not in loaded else "has no structure yet"
        raise ConfigEntryNotReady(f"PyLoxone entry {pyloxone_entry_id} {reason}")

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
