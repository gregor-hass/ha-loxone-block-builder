"""Loxone Block Builder: create Loxone function blocks from Home Assistant.

Reads the Miniserver (structure, program, live states over the websocket). The only writes are input values for
the generated virtual inputs, while a block's "Sync values to Loxone" switch is on.
It never uploads a program or restarts the Miniserver.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import StructureCoordinator
from .downloads import async_register as async_register_downloads
from .live import LiveStates

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.NUMBER, Platform.SENSOR, Platform.SWITCH]

type LoxoneBlockBuilderConfigEntry = ConfigEntry[StructureCoordinator]


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Entries from 0.1.0 and 0.2.0 have no login. Ask the user to add it again."""
    return entry.version >= 3


async def async_setup_entry(hass: HomeAssistant, entry: LoxoneBlockBuilderConfigEntry) -> bool:
    """Set up Loxone Block Builder from a config entry."""
    async_register_downloads(hass)
    coordinator = StructureCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    # Live states over the websocket (read-only); reconnects by itself.
    coordinator.live = LiveStates(hass, dict(entry.data))
    entry.async_create_background_task(
        hass, coordinator.live.client.run(), name=f"loxone_block_builder live {entry.title}"
    )
    from .sensor import async_register_devices  # noqa: PLC0415 - platform module
    from .tagged import async_ensure_label  # noqa: PLC0415

    async_register_devices(entry, hass)
    await async_ensure_label(hass)  # the "Loxone sync" label, to tag entities with
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: LoxoneBlockBuilderConfigEntry) -> None:
    """Reload so added, edited or removed blocks show up."""
    hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: LoxoneBlockBuilderConfigEntry) -> bool:
    """Unload a config entry: log out of the live connection, remove the entities."""
    live = getattr(entry.runtime_data, "live", None)
    if live is not None:
        await live.client.stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
