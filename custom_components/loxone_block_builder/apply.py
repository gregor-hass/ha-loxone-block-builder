"""Upload a generated program to the Miniserver and restart it: the apply step.

Runs ONLY from the block dialog's "Upload and restart the Miniserver now" page, after
the owner ticked its confirmation box. Nothing else calls it.

Order (each step stops the apply when it fails):
1. read-only: readiness checks (local address, running, FTPS, nothing pending)
2. read-only: drift check, the newest program must be the one the change was made from
3. read-only on the Miniserver: mandatory backup of that program, read back
4. WRITES: FTPS upload under a temporary name, read back, renamed to sps_new.zip
5. WRITES: GET /jdev/sps/restart, the Miniserver loads sps_new.zip
6. read-only: wait until the program runs again from a new file
7. read-only: download the running program and compare it with what was uploaded
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import time
from typing import Any

from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import deploy
from .miniserver import CannotConnect, InvalidAuth, fetch_bytes
from .preflight import host_name, jdev_value
from .program import ProgramError, check_archive, newest_archive, sha256
from .program import backup as save_backup
from .program_access import async_check_program, async_preflight, backup_folder

RESTART_TIMEOUT = 300  # seconds until the program must run again
POLL_SECONDS = 3


@dataclass
class Generated:
    """What the change was made from and the package to upload."""

    base_name: str
    base_sha256: str
    archive: bytes


@dataclass
class ApplyResult:
    ok: bool = False
    lines: list[str] = field(default_factory=list)
    written: bool = False  # True once anything was written to the Miniserver
    backup: str | None = None


async def _get(hass: HomeAssistant, data: dict[str, Any], path: str) -> bytes:
    return await fetch_bytes(
        async_get_clientsession(hass),
        data[CONF_HOST], data[CONF_PORT], data[CONF_USERNAME], data[CONF_PASSWORD],
        path, verify_ssl=data.get(CONF_VERIFY_SSL, True),
    )


async def _wait_loaded(hass: HomeAssistant, data: dict[str, Any], before: str, timeout: float) -> str:
    """Wait until state is 5 and the newest program file is no longer `before`."""
    deadline = time.monotonic() + timeout
    last = "no answer"
    while time.monotonic() < deadline:
        await asyncio.sleep(POLL_SECONDS)
        try:
            state = jdev_value(await _get(hass, data, "/jdev/sps/state"))
            last = f"state {state}"
            if str(state) != str(deploy.STATE_RUNNING):
                continue
            name = newest_archive((await _get(hass, data, "/dev/fslist/prog")).decode("utf-8", "replace"))
            if name != before:
                return name
            last = f"running, but still on {before}"
        except (CannotConnect, InvalidAuth, ProgramError, OSError, asyncio.TimeoutError, ValueError):
            last = "restarting (not reachable)"
    raise TimeoutError(f"Not running from a new program after {int(timeout)} s ({last})")


async def async_apply(hass: HomeAssistant, data: dict[str, Any], generated: Generated) -> ApplyResult:
    """Run steps 1 to 7. Never raises; the result says what happened."""
    result = ApplyResult()
    say = result.lines.append

    # 1. Readiness (read-only).
    preflight = await async_preflight(hass, data)
    if not preflight.ready:
        say("❌ Readiness check failed, so nothing was uploaded:")
        result.lines += [f"- {c.label}: {c.detail}" for c in preflight.checks if c.status != "ok"]
        return result
    say("✅ Readiness: local address, Miniserver running, FTPS login works, nothing pending.")

    # 2. Drift check (read-only).
    try:
        name, raw, check, xml = await async_check_program(hass, data)
    except (CannotConnect, InvalidAuth, ProgramError) as err:
        say(f"❌ Reading the current program failed, so nothing was uploaded: {err}")
        return result
    if name != generated.base_name or sha256(raw) != generated.base_sha256:
        say(f"❌ The program on the Miniserver changed since the change was generated "
            f"(was `{generated.base_name}`, now `{name}`). Nothing was uploaded: edit the "
            "block and generate again, so changes made in Loxone Config or the app are kept.")
        return result
    if not check.ok or xml is None:
        say("❌ The current program failed a check, so nothing was uploaded: " + "; ".join(check.problems))
        return result
    say(f"✅ Drift check: the Miniserver still runs `{name}`, the program the change was made from.")

    # 3. Mandatory backup (writes only to Home Assistant).
    try:
        files = await hass.async_add_executor_job(save_backup, backup_folder(hass), name, raw, xml)
    except (OSError, ProgramError) as err:
        say(f"❌ Backup failed, so nothing was uploaded: {err}")
        return result
    result.backup = files["zip"]
    say(f"✅ Backup saved and read back: `{files['zip']}` and `{files['project']}`.")

    upload_check, new_xml = await hass.async_add_executor_job(check_archive, "sps_new.zip", generated.archive)
    if not upload_check.ok or new_xml is None:
        say("❌ The package to upload failed a check, so nothing was uploaded: " + "; ".join(upload_check.problems))
        return result

    # 4. Upload (WRITES to the Miniserver).
    try:
        await hass.async_add_executor_job(
            lambda: deploy.upload_program(
                host_name(data[CONF_HOST]), data[CONF_USERNAME], data[CONF_PASSWORD],
                generated.archive, verify_ssl=data.get(CONF_VERIFY_SSL, True),
            )
        )
    except Exception as err:  # noqa: BLE001 - reported, never raised
        say(f"❌ Upload failed: {err}. The Miniserver was not restarted and keeps running "
            f"`{name}`. If a file `sps_new.zip` is left in /prog, it would load at the next "
            "restart: check with **Check upload readiness**.")
        result.written = True
        return result
    result.written = True
    say(f"✅ Uploaded over FTPS ({len(generated.archive):,} bytes), read back identical, "
        "saved as `/prog/sps_new.zip`.")

    # 5. Restart (WRITES: the Miniserver loads sps_new.zip).
    try:
        answer = await _get(hass, data, "/jdev/sps/restart")
        say(f"✅ Restart requested (answer {jdev_value(answer) or 'ok'}).")
    except (CannotConnect, InvalidAuth, OSError, asyncio.TimeoutError, ValueError) as err:
        # It may already be restarting and not answer; the wait below decides.
        say(f"⚠️ The restart request got no clean answer ({err}); waiting to see whether it restarts.")

    # 6. Wait until it runs again from a new file (read-only).
    try:
        loaded = await _wait_loaded(hass, data, name, RESTART_TIMEOUT)
    except TimeoutError as err:
        say(f"❌ {err}. `sps_new.zip` may still be waiting in /prog and load at the next restart. "
            "Check the Miniserver in Loxone Config. To go back, load the backup "
            f"`{result.backup}` with Loxone Config.")
        return result
    say(f"✅ The Miniserver runs again, from `{loaded}`.")

    # 7. Verify (read-only).
    try:
        name_now, raw_now, check_now, xml_now = await async_check_program(hass, data)
    except (CannotConnect, InvalidAuth, ProgramError) as err:
        say(f"⚠️ Could not read the program back to verify it: {err}")
        return result
    if xml_now != new_xml:
        say(f"❌ The running program `{name_now}` is not the uploaded one. Check it in Loxone "
            f"Config; the backup is `{result.backup}`.")
        return result
    say(f"✅ Verified: the running program `{name_now}` is exactly the uploaded program.")
    result.ok = True
    return result
