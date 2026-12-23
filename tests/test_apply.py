"""The apply step: refuses before writing when a check fails; full run in order."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from homeassistant.core import HomeAssistant

from custom_components.loxone_block_builder import apply
from custom_components.loxone_block_builder.apply import Generated, async_apply
from custom_components.loxone_block_builder.preflight import FAIL, OK, Check, Preflight
from custom_components.loxone_block_builder.program import check_archive, sha256

from .conftest import LOGIN
from .test_generator_real_shape import PATTERNS
from .test_program import _archive

BASE = _archive(PATTERNS)
NEW = _archive(PATTERNS.replace(b"Wallbox", b"Wallbox ", 1))


class Fake:
    """Records every Miniserver action in order."""

    def __init__(self, newest="sps_1_20260101120000.zip", ready=True, upload_error=None):
        self.actions: list[str] = []
        self.newest = newest
        self.ready = ready
        self.upload_error = upload_error
        self.restarted = False

    async def preflight(self, hass, data):
        self.actions.append("preflight")
        return Preflight([Check("FTP login", OK if self.ready else FAIL, "x")])

    async def check_program(self, hass, data):
        self.actions.append("read")
        if self.restarted:
            raw = NEW
            name = "sps_2_20260101130000.zip"
        else:
            raw, name = BASE, self.newest
        result, xml = check_archive(name, raw)
        return name, raw, result, xml

    def upload(self, host, user, password, archive, verify_ssl=True):
        self.actions.append(f"UPLOAD {host} {len(archive)}")
        if self.upload_error:
            raise RuntimeError(self.upload_error)

    async def get(self, hass, data, path):
        if path == "/jdev/sps/restart":
            self.actions.append("RESTART")
            self.restarted = True
            return b'{"LL": {"value": "1", "Code": "200"}}'
        if path == "/jdev/sps/state":
            return b'{"LL": {"value": "5", "Code": "200"}}'
        if path == "/dev/fslist/prog":
            return b"sps_2_20260101130000.zip\n" if self.restarted else b"sps_1_20260101120000.zip\n"
        raise AssertionError(path)


async def _run(hass: HomeAssistant, fake: Fake, tmp_path):
    generated = Generated("sps_1_20260101120000.zip", sha256(BASE), NEW)
    with (
        patch.object(apply, "async_preflight", fake.preflight),
        patch.object(apply, "async_check_program", fake.check_program),
        patch.object(apply.deploy, "upload_program", fake.upload),
        patch.object(apply, "_get", fake.get),
        patch.object(apply, "backup_folder", lambda hass: tmp_path),
        patch.object(apply, "POLL_SECONDS", 0),
    ):
        return await async_apply(hass, {**LOGIN, "host": "https://192.0.2.10"}, generated)


async def test_full_apply_in_order(hass: HomeAssistant, tmp_path) -> None:
    fake = Fake()
    result = await _run(hass, fake, tmp_path)
    assert result.ok and result.written, result.lines
    assert fake.actions == ["preflight", "read", f"UPLOAD 192.0.2.10 {len(NEW)}", "RESTART", "read"]
    assert result.backup and (tmp_path / result.backup.rsplit("/", 1)[-1]).exists()
    assert "Verified" in result.lines[-1]


@pytest.mark.parametrize(
    ("fake", "expected"),
    [
        (Fake(ready=False), "Readiness check failed"),
        (Fake(newest="sps_9_20260101125900.zip"), "changed since the change was generated"),
    ],
)
async def test_refuses_before_writing(hass: HomeAssistant, tmp_path, fake, expected) -> None:
    result = await _run(hass, fake, tmp_path)
    assert not result.ok and not result.written
    assert not any(a.startswith(("UPLOAD", "RESTART")) for a in fake.actions)
    assert expected in result.lines[0] or expected in " ".join(result.lines)


async def test_failed_upload_does_not_restart(hass: HomeAssistant, tmp_path) -> None:
    fake = Fake(upload_error="read-back mismatch")
    result = await _run(hass, fake, tmp_path)
    assert not result.ok and result.written
    assert "RESTART" not in fake.actions
    assert "was not restarted" in result.lines[-1]
