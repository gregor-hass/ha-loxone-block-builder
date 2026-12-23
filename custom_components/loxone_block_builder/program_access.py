"""Home Assistant side of program access: download, check, back up, preflight. Read-only."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any

from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN
from .miniserver import CannotConnect, InvalidAuth, fetch_bytes
from .preflight import FAIL, OK, WARN, Preflight, address_check, ftp_checks, jdev_value, program_check, state_check
from .program import ProgramCheck, backup, check_archive, newest_archive


async def async_download_program(hass: HomeAssistant, data: dict[str, Any]) -> tuple[str, bytes]:
    """Download the newest program archive from the Miniserver (two GETs)."""
    session = async_get_clientsession(hass)
    args = (
        session,
        data[CONF_HOST],
        data[CONF_PORT],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
    )
    verify = data.get(CONF_VERIFY_SSL, True)
    listing = await fetch_bytes(*args, "/dev/fslist/prog", verify_ssl=verify)
    name = newest_archive(listing.decode("utf-8", "replace"))
    raw = await fetch_bytes(*args, f"/dev/fsget/prog/{name}", verify_ssl=verify)
    return name, raw


def backup_folder(hass: HomeAssistant) -> Path:
    """Where program backups are kept (inside /config, not web-accessible)."""
    return Path(hass.config.path(DOMAIN, "backups"))


async def async_check_program(
    hass: HomeAssistant, data: dict[str, Any]
) -> tuple[str, bytes, ProgramCheck, bytes | None]:
    """Download and check the program. Returns (name, raw, check, xml)."""
    name, raw = await async_download_program(hass, data)
    result, xml = await hass.async_add_executor_job(check_archive, name, raw)
    return name, raw, result, xml


async def async_backup_program(hass: HomeAssistant, data: dict[str, Any]) -> tuple[ProgramCheck, dict[str, str] | None]:
    """Download, check and save the program. No backup if a check fails."""
    name, raw, result, xml = await async_check_program(hass, data)
    if xml is None or not result.checks.get("loxcc_crc"):
        return result, None
    files = await hass.async_add_executor_job(backup, backup_folder(hass), name, raw, xml)
    return result, files


async def async_preflight(hass: HomeAssistant, data: dict[str, Any]) -> Preflight:
    """Upload readiness check. Read-only: GETs and an FTP listing, no writes."""
    result = Preflight()
    host = data[CONF_HOST]
    result.checks.append(await hass.async_add_executor_job(address_check, host))
    session = async_get_clientsession(hass)
    args = (session, host, data[CONF_PORT], data[CONF_USERNAME], data[CONF_PASSWORD])
    verify = data.get(CONF_VERIFY_SSL, True)
    try:
        result.checks.append(state_check(await fetch_bytes(*args, "/jdev/sps/state", verify_ssl=verify)))
        try:
            version = jdev_value(await fetch_bytes(*args, "/jdev/cfg/version", verify_ssl=verify))
            result.add("Firmware", OK, version)
        except (CannotConnect, ValueError) as err:
            result.add("Firmware", WARN, f"Not readable: {err}")
        check, result.program = program_check(
            await fetch_bytes(*args, "/dev/fslist/prog", verify_ssl=verify)
        )
        result.checks.append(check)
    except InvalidAuth as err:
        result.add("Miniserver login", FAIL, f"Refused ({err})")
    except CannotConnect as err:
        result.add("Miniserver reachable", FAIL, str(err))
    if result.checks[0].status == OK:
        result.checks += await hass.async_add_executor_job(
            partial(ftp_checks, host, data[CONF_USERNAME], data[CONF_PASSWORD],
                    verify_ssl=data.get(CONF_VERIFY_SSL, True))
        )
    else:
        result.add(
            "FTP", WARN,
            "Not checked: FTP needs the local address. Change it with the Miniserver entry's "
            "⋮ → Reconfigure, then check again.",
        )
    return result
