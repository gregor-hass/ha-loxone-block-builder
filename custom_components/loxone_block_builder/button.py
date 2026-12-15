"""Buttons: back up the program, check upload readiness. Read-only; never write to the Miniserver."""

from __future__ import annotations

from homeassistant.components import persistent_notification
from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import LoxoneBlockBuilderConfigEntry
from .const import DOMAIN
from .miniserver import CannotConnect, InvalidAuth
from .program import ProgramError
from .preflight import report
from .program_access import async_backup_program, async_preflight


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LoxoneBlockBuilderConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the backup button."""
    async_add_entities([BackupProgramButton(entry), PreflightButton(entry)])


class BackupProgramButton(ButtonEntity):
    """Download the Miniserver program, check it and save it in /config."""

    _attr_has_entity_name = True
    _attr_translation_key = "backup_program"
    _attr_icon = "mdi:content-save-check"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: LoxoneBlockBuilderConfigEntry) -> None:
        """Initialize."""
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_backup_program"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    async def async_press(self) -> None:
        """Back up the program and report the result as a notification."""
        try:
            result, files = await async_backup_program(self.hass, dict(self._entry.data))
        except (CannotConnect, InvalidAuth, ProgramError) as err:
            raise HomeAssistantError(f"Program backup failed: {err}") from err
        checks = "\n".join(
            f"- {'✅' if ok else '❌'} {label}" for label, ok in result.checks.items()
        )
        if files is None:
            message = f"**No backup saved: a check failed.**\n\n{checks}\n\n" + "\n".join(
                f"- {p}" for p in result.problems
            )
        else:
            message = (
                f"Saved `{result.archive}` ({result.size:,} bytes, format {result.format}, "
                f"{result.objects:,} objects).\n\n"
                f"- Archive: `{files['zip']}`\n- Project for Loxone Config: `{files['project']}`\n"
                f"- SHA-256: `{files['sha256'][:16]}…`\n\n{checks}\n\n"
                + ("\n".join(f"- ⚠️ {p}" for p in result.problems) if result.problems else "")
                + "\n\nThese files contain Loxone credentials. Keep them private."
            )
        persistent_notification.async_create(
            self.hass, message, title="Loxone program backup", notification_id=f"{DOMAIN}_backup"
        )


class PreflightButton(ButtonEntity):
    """Check whether an upload could work, without writing anything."""

    _attr_has_entity_name = True
    _attr_translation_key = "preflight"
    _attr_icon = "mdi:clipboard-check-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: LoxoneBlockBuilderConfigEntry) -> None:
        """Initialize."""
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_preflight"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    async def async_press(self) -> None:
        """Run the read-only checks and report them as a notification."""
        result = await async_preflight(self.hass, dict(self._entry.data))
        persistent_notification.async_create(
            self.hass, report(result), title="Loxone upload readiness",
            notification_id=f"{DOMAIN}_preflight",
        )
