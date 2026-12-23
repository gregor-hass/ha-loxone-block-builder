"""Setup dialog and Add Loxone block dialog."""

from __future__ import annotations

from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

import asyncio
from unittest.mock import patch

from custom_components.loxone_block_builder.const import DOMAIN
from custom_components.loxone_block_builder.program import check_archive

from .test_generator_real_shape import PATTERNS
from .test_program import _archive
from .test_link import FULL


def _fake_program(xml=None):
    raw = _archive(xml or PATTERNS)
    result, xml = check_archive("sps_1.zip", raw)

    async def fake(hass, data):
        await asyncio.sleep(0)  # like a real download: the progress page is shown
        return "sps_1.zip", raw, result, xml

    return patch("custom_components.loxone_block_builder.block_flow.async_check_program", fake)

from .conftest import LOGIN

BLOCK = "aaaaaaaa-0000-0040-ffffffffffffffff"


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, title="Test Miniserver", unique_id="TEST0000SERIAL", data=LOGIN
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _ha_entities(hass: HomeAssistant) -> None:
    hass.states.async_set("binary_sensor.car", "on")
    hass.states.async_set("sensor.power", "0", {"unit_of_measurement": "W", "device_class": "power"})
    hass.states.async_set("sensor.energy", "10425205", {"unit_of_measurement": "Wh", "device_class": "energy"})
    hass.states.async_set("sensor.temp", "20", {"unit_of_measurement": "°C"})


async def _loxone_charging(hass: HomeAssistant, result, modes=None):
    """Charging page: Loxone control, mode names (none = keep), sensor name."""
    assert result["step_id"] == "charging"
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"control": "loxone"})
    assert result["step_id"] == "charging_loxone"
    answer = {"sensor_name": "Wallbox mode", **{f"mode_{i}": n for i, n in enumerate(modes or [], 1)}}
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], answer)
    return await _skip_outputs(hass, result)


async def _skip_outputs(hass: HomeAssistant, result, wiring=None):
    """The optional outputs page: wire nothing (or the given wiring)."""
    if result.get("step_id") != "outputs":
        return result
    return await hass.config_entries.subentries.async_configure(result["flow_id"], wiring or {})


async def _generate(hass: HomeAssistant, flow_id: str, backup_first: bool, program=None):
    """Submit the backup page, wait on the progress page, land on the result."""
    with program or _fake_program():
        result = await hass.config_entries.subentries.async_configure(
            flow_id, {"backup_first": backup_first}
        )
        if program is None:
            assert result["type"] is FlowResultType.SHOW_PROGRESS
        if result["type"] is FlowResultType.SHOW_PROGRESS:
            assert result["progress_action"] == "generate"
            assert result["description_placeholders"]["version"]
            await hass.async_block_till_done()
            result = await hass.config_entries.subentries.async_configure(flow_id)
    # A failed or quick run may skip the progress page; it always lands on the result
    # (a menu when the program can be uploaded).
    assert result["type"] in (FlowResultType.FORM, FlowResultType.MENU)
    assert result["step_id"] == "result"
    return result


async def test_generation_error_is_reported(hass: HomeAssistant, mock_fetch) -> None:
    """A program that is not a ZIP shows a clear error, and the draft can still be saved."""
    entry = await _setup(hass)
    _ha_entities(hass)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "block"), context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"block_uuid": BLOCK}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"vc": "binary_sensor.car", "cp": "sensor.power"}
    )
    result = await _loxone_charging(hass, result)
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    bad = b"<html>not a program</html>"
    check, xml = check_archive("sps_1_20260101000000.zip", bad)

    async def fake(hass, data):
        return "sps_1_20260101000000.zip", bad, check, xml

    result = await _generate(
        hass, result["flow_id"], backup_first=True,
        program=patch("custom_components.loxone_block_builder.block_flow.async_check_program", fake),
    )
    report = result["description_placeholders"]["report"]
    assert report.startswith("## ❌ Program not generated")
    assert "neither a ZIP archive nor a LoxCC program" in report and "3c 68 74 6d" in report
    assert "No backup and no change were made" in report
    assert "Nothing was written to the Miniserver" in report
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_setup_dialog(hass: HomeAssistant, mock_fetch) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], LOGIN)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Test Miniserver"
    assert result["result"].unique_id == "TEST0000SERIAL"


async def test_structure_sensors(hass: HomeAssistant, mock_fetch) -> None:
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    states = {s.entity_id: s for s in hass.states.async_all("sensor")}
    rooms = next(s for e, s in states.items() if e.endswith("_rooms"))
    assert rooms.state == "2"
    wallboxes = next(s for e, s in states.items() if e.endswith("_wallbox_blocks"))
    assert wallboxes.attributes["items"][0]["room_name"] == "Carport"


async def test_add_block_and_edit(hass: HomeAssistant, mock_fetch) -> None:
    entry = await _setup(hass)
    _ha_entities(hass)

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "block"), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "block"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"block_uuid": BLOCK},
    )
    assert result["step_id"] == "inputs"

    # Wrong unit is refused
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"vc": "binary_sensor.car", "cp": "sensor.temp"}
    )
    assert result["errors"] == {"cp": "wrong_unit"}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"vc": "binary_sensor.car", "cp": "sensor.power", "mr": "sensor.energy"},
    )
    result = await _loxone_charging(hass, result)
    assert result["step_id"] == "confirm"
    summary = result["description_placeholders"]["summary"]
    assert "W → kW" in summary and "Wh → kWh" in summary and "Cac (Charging active): not used" in summary

    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    assert result["step_id"] == "backup"
    result = await _generate(hass, result["flow_id"], backup_first=False)
    assert result["step_id"] == "result"
    report = result["description_placeholders"]["report"]
    assert result["description_placeholders"]["version"]
    assert report.startswith("## ✅ Changed program ready"), report
    assert "✅ Read the current program `sps_1.zip`" in report
    assert "No backup made" in report
    assert "VirtualIn (digital): Wallbox Vc" in report and "/api/loxone_block_builder/download/" in report
    assert "disconnected in the changed program" in report and "Cp (input power): was fed by Wallbox_Cp" in report
    assert "Nothing was written to the Miniserver" in report
    assert "**Finish** saves **Wallbox** in Home Assistant" in report
    assert result["type"] is FlowResultType.MENU and result["menu_options"] == ["finish", "apply"]
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "finish"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    (subentry,) = [s for s in entry.subentries.values() if s.subentry_type == "block"]
    assert subentry.title == "Wallbox"
    assert subentry.data["block_uuid"] == BLOCK
    assert subentry.data["room"] == {"uuid": "room-carport", "name": "Carport"}
    assert subentry.data["inputs"] == {"vc": "binary_sensor.car", "cp": "sensor.power", "mr": "sensor.energy"}
    assert subentry.data["status"] == "draft"

    status = next(s for s in hass.states.async_all("sensor") if s.entity_id.endswith("_status"))
    assert status.state == "draft"
    assert status.attributes["inputs"]["Cp"] == "sensor.power"
    registry = dr.async_get(hass)
    hub = registry.async_get_device(identifiers={(DOMAIN, entry.entry_id)})
    block = registry.async_get_device(identifiers={(DOMAIN, subentry.subentry_id)})
    assert block.via_device_id == hub.id and block.name == "Wallbox"

    # The same block cannot be linked twice
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "block"), context={"source": SOURCE_USER}
    )
    options = result["data_schema"].schema["block_uuid"].config["options"]
    assert options == [{"value": BLOCK, "label": "Wallbox (Carport) · linked to another entry"}]
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"block_uuid": BLOCK})
    assert result["errors"] == {"block_uuid": "block_linked"}

    # Edit: drop Mr
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "block"),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": subentry.subentry_id},
    )
    assert result["step_id"] == "edit"
    shown = {k.schema: k.description for k in result["data_schema"].schema}
    assert shown["block_uuid"]["suggested_value"] == BLOCK
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"block_uuid": BLOCK})
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"vc": "binary_sensor.car", "cp": "sensor.power"}
    )
    result = await _loxone_charging(hass, result)
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    result = await _generate(hass, result["flow_id"], backup_first=True)
    report = result["description_placeholders"]["report"]
    assert "✅ Backup saved and read back" in report
    assert "**Finish** saves **Wallbox**" in report
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "finish"}
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()

    subentry = entry.subentries[subentry.subentry_id]
    assert "mr" not in subentry.data["inputs"]


async def test_never_writes(hass: HomeAssistant, mock_fetch) -> None:
    """The only Miniserver call is the structure read."""
    await _setup(hass)
    assert mock_fetch.call_count == 1


async def test_download_link(hass: HomeAssistant, hass_client, mock_fetch) -> None:
    """A generated file can be downloaded once registered, and only while valid."""
    from custom_components.loxone_block_builder.downloads import async_add_download

    await _setup(hass)
    url = async_add_download(hass, "x.Loxone", b"data")
    client = await hass_client()
    resp = await client.get(url)
    assert resp.status == 200 and await resp.read() == b"data"
    assert 'filename="x.Loxone"' in resp.headers["Content-Disposition"]
    resp = await client.get(f"/api/{DOMAIN}/download/nope")
    assert resp.status == 404


def test_only_the_apply_step_uploads() -> None:
    """deploy (FTPS upload) is used by apply.py only, and apply.py by the dialog only."""
    import pathlib

    folder = pathlib.Path(__file__).parent.parent / "custom_components" / "loxone_block_builder"
    users = {p.name for p in folder.glob("*.py") if "upload_program" in p.read_text() and p.name != "deploy.py"}
    assert users == {"apply.py"}
    users = {p.name for p in folder.glob("*.py") if "async_apply" in p.read_text() and p.name != "apply.py"}
    assert users == {"block_flow.py"}
    restarts = {p.name for p in folder.glob("*.py") if '"/jdev/sps/restart"' in p.read_text()}
    assert restarts == {"apply.py"}


async def _to_result_menu(hass: HomeAssistant, entry):
    _ha_entities(hass)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "block"), context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"block_uuid": BLOCK}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"vc": "binary_sensor.car", "cp": "sensor.power"}
    )
    result = await _loxone_charging(hass, result)
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    result = await _generate(hass, result["flow_id"], backup_first=False)
    assert result["type"] is FlowResultType.MENU
    assert "Only that page uploads the program" in result["description_placeholders"]["report"]
    return result


async def test_apply_needs_the_box_ticked(hass: HomeAssistant, mock_fetch) -> None:
    """The upload page uploads nothing without the box; with it, exactly once."""
    from custom_components.loxone_block_builder.apply import ApplyResult

    entry = await _setup(hass)
    result = await _to_result_menu(hass, entry)
    calls = []

    async def fake_apply(hass, data, generated):
        calls.append(generated)
        await asyncio.sleep(0)
        return ApplyResult(ok=True, written=True, lines=["✅ Verified"])

    with patch("custom_components.loxone_block_builder.block_flow.async_apply", fake_apply):
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {"next_step_id": "apply"}
        )
        assert result["type"] is FlowResultType.FORM and result["step_id"] == "apply"
        assert result["description_placeholders"]["program"] == "sps_1.zip"
        assert calls == []  # opening the page uploads nothing
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {"upload_and_restart": False}
        )
        assert result["errors"] == {"base": "not_confirmed"} and calls == []
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], {"upload_and_restart": True}
        )
        if result["type"] is FlowResultType.SHOW_PROGRESS:
            assert result["progress_action"] == "apply"
            await hass.async_block_till_done()
            result = await hass.config_entries.subentries.async_configure(result["flow_id"])
    assert len(calls) == 1 and calls[0].base_name == "sps_1.zip" and calls[0].archive
    assert result["step_id"] == "applied"
    assert result["description_placeholders"]["report"].startswith("## ✅ Uploaded and running")
    assert "LoxAPP3.json" in result["description_placeholders"]["report"]
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["status"] == "applied"


async def test_preflight_button(hass: HomeAssistant, mock_fetch) -> None:
    """The readiness button only reads (GETs, FTP listing) and reports in a notification."""
    from custom_components.loxone_block_builder.preflight import OK, Check

    from .test_preflight import READ_ONLY, FakeFTP

    answers = {
        "/jdev/sps/state": b'{"LL": {"value": "5", "Code": "200"}}',
        "/jdev/cfg/version": b'{"LL": {"value": "16.1.2.3", "Code": "200"}}',
        "/dev/fslist/prog": b"-rw 123 Jan 01 12:00 sps_0001_20260101120000.zip\n",
    }
    paths: list[str] = []
    messages: list[str] = []

    async def fake_fetch(session, host, port, user, password, path, verify_ssl=True):
        paths.append(path)
        return answers[path]

    FakeFTP.calls = []
    access = "custom_components.loxone_block_builder.program_access"
    with (
        patch(f"{access}.fetch_bytes", fake_fetch),
        patch(f"{access}.address_check", lambda host: Check("Local address", OK, "local")),
        patch("custom_components.loxone_block_builder.preflight.MiniserverFTPS", lambda context=None: FakeFTP()),
        patch(
            "custom_components.loxone_block_builder.button.persistent_notification.async_create",
            lambda hass, message, **kw: messages.append(message),
        ),
    ):
        entry = await _setup(hass)
        from custom_components.loxone_block_builder.button import PreflightButton

        button = PreflightButton(entry)
        button.hass = hass
        await button.async_press()
    assert paths == list(answers)  # GETs only
    assert FakeFTP.calls and set(FakeFTP.calls) <= READ_ONLY
    (message,) = messages
    assert "Ready for an upload" in message and "16.1.2.3" in message
    assert "nothing was written" in message


async def test_reconfigure_connection(hass: HomeAssistant, mock_fetch) -> None:
    """Change the address; empty password keeps the stored one; other Miniservers refused."""
    entry = await _setup(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"host": "192.0.2.10", "port": 80, "username": "user", "verify_ssl": False},
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    assert entry.data["host"] == "192.0.2.10" and entry.data["port"] == 80
    assert entry.data["password"] == "secret"  # kept

    other = {**mock_fetch.return_value, "msInfo": {"serialNr": "OTHER", "msName": "x"}}
    with patch("custom_components.loxone_block_builder.config_flow.fetch_structure", return_value=other):
        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"host": "192.0.2.11", "port": 80, "username": "user", "verify_ssl": False},
        )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "wrong_miniserver"
    assert entry.data["host"] == "192.0.2.10"


async def test_preflight_skips_ftp_for_cloud_dns(hass: HomeAssistant, mock_fetch) -> None:
    from custom_components.loxone_block_builder.program_access import async_preflight

    from .test_preflight import FakeFTP

    async def fake_fetch(session, host, port, user, password, path, verify_ssl=True):
        return {
            "/jdev/sps/state": b'{"LL": {"value": "5", "Code": "200"}}',
            "/jdev/cfg/version": b'{"LL": {"value": "17.0", "Code": "200"}}',
            "/dev/fslist/prog": b"sps_0001_20260101120000.zip\n",
        }[path]

    FakeFTP.calls = []
    with (
        patch("custom_components.loxone_block_builder.program_access.fetch_bytes", fake_fetch),
        patch("custom_components.loxone_block_builder.preflight.MiniserverFTPS", lambda context=None: FakeFTP()),
    ):
        result = await async_preflight(hass, {**LOGIN, "host": "https://dns.loxonecloud.com/TEST0000"})
    assert FakeFTP.calls == []  # never tried FTP against the cloud
    assert result.checks[0].status == "fail" and result.checks[-1].label == "FTP"
    assert "Reconfigure" in result.checks[-1].detail and not result.ready


async def _to_charging(hass: HomeAssistant, entry, name="Wallbox HA"):
    _ha_entities(hass)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "block"), context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"block_uuid": BLOCK}
    )
    return await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"vc": "binary_sensor.car", "cp": "sensor.power"}
    )


async def test_charging_home_assistant_control(hass: HomeAssistant, mock_fetch) -> None:
    """One mode "Home Assistant" set by logic; the limit is the device's own number (11 kW)."""
    entry = await _setup(hass)
    result = await _to_charging(hass, entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"control": "home_assistant"}
    )
    assert result["step_id"] == "charging_ha"
    assert result["description_placeholders"]["limit"] == "11"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"sensor_name": "Car charging mode"}
    )
    result = await _skip_outputs(hass, result)
    assert result["step_id"] == "confirm"
    summary = result["description_placeholders"]["summary"]
    assert "Home Assistant control" in summary and "Charging limit" in summary and "11 kW" in summary
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    result = await _generate(hass, result["flow_id"], backup_first=False, program=_fake_program(FULL))
    report = result["description_placeholders"]["report"]
    assert "Charging modes set: 1: Home Assistant" in report, report
    assert "Wallbox Limit" in report and "Wallbox HA mode" in report
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "finish"}
    )
    assert result["data"]["charging"] == {"control": "home_assistant", "sensor_name": "Car charging mode"}
    await hass.async_block_till_done()

    # The block's device gets the Charging limit number, 11 kW until changed.
    limit = next(s for s in hass.states.async_all("number") if s.entity_id.endswith("_charging_limit"))
    assert float(limit.state) == 11.0 and limit.attributes["unit_of_measurement"] == "kW"
    await hass.services.async_call(
        "number", "set_value", {"entity_id": limit.entity_id, "value": 7.4}, blocking=True
    )
    assert float(hass.states.get(limit.entity_id).state) == 7.4


async def test_charging_loxone_modes(hass: HomeAssistant, mock_fetch) -> None:
    entry = await _setup(hass)
    result = await _to_charging(hass, entry)
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"control": "loxone"})
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"mode_1": "Fast", "mode_3": "Solar", "sensor_name": "M"}
    )
    result = await _skip_outputs(hass, result)
    assert result["errors"] == {"base": "mode_gap"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"mode_1": "Fast", "mode_2": "fast", "sensor_name": "M"}
    )
    result = await _skip_outputs(hass, result)
    assert result["errors"] == {"base": "mode_duplicate"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"mode_1": "Fast", "mode_2": "Solar", "sensor_name": "Car mode"}
    )
    result = await _skip_outputs(hass, result)
    assert result["step_id"] == "confirm"
    assert "1: Fast, 2: Solar" in result["description_placeholders"]["summary"]
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    result = await _generate(hass, result["flow_id"], backup_first=False, program=_fake_program(FULL))
    assert "Charging modes set: 1: Fast, 2: Solar" in result["description_placeholders"]["report"]


async def test_preflight_reports_an_unreachable_miniserver(hass: HomeAssistant, mock_fetch) -> None:
    from custom_components.loxone_block_builder.miniserver import CannotConnect
    from custom_components.loxone_block_builder.program_access import async_preflight

    async def down(*args, **kwargs):
        raise CannotConnect("timeout")

    with patch("custom_components.loxone_block_builder.program_access.fetch_bytes", down):
        result = await async_preflight(hass, {**LOGIN, "host": "https://dns.loxonecloud.com/X"})
    assert not result.ready
    assert ("Miniserver reachable", "fail") in [(c.label, c.status) for c in result.checks]


async def test_charging_home_assistant_control_with_own_entity(hass: HomeAssistant, mock_fetch) -> None:
    """A chosen limit entity is used instead; then no Charging limit number is made."""
    entry = await _setup(hass)
    hass.states.async_set("input_number.limit", "7400", {"unit_of_measurement": "W"})
    result = await _to_charging(hass, entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"control": "home_assistant"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"limit": "sensor.temp", "sensor_name": "Mode"}
    )
    result = await _skip_outputs(hass, result)
    assert result["errors"] == {"limit": "wrong_unit"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"limit": "input_number.limit", "sensor_name": "Mode"}
    )
    result = await _skip_outputs(hass, result)
    assert "`input_number.limit`" in result["description_placeholders"]["summary"]
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    result = await _generate(hass, result["flow_id"], backup_first=False, program=_fake_program(FULL))
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "finish"}
    )
    assert result["data"]["charging"]["limit"] == "input_number.limit"
    await hass.async_block_till_done()
    assert hass.states.async_all("number") == []


async def test_status_follows_the_miniserver(hass: HomeAssistant, mock_fetch) -> None:
    """Linking again with nothing to change marks the block applied, not draft."""
    from custom_components.loxone_block_builder.generator import ValueInput, link

    linked = link(_archive(PATTERNS), block_uuid=BLOCK, program_type="Wallbox",
                  value_inputs=[ValueInput("connected", "Vc", False), ValueInput("power", "Cp", True)])
    entry = await _setup(hass)
    _ha_entities(hass)
    result = await _to_charging(hass, entry)
    result = await _loxone_charging(hass, result)
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    check, xml = check_archive("sps_2.zip", linked.archive)

    async def fake(hass, data):
        return "sps_2.zip", linked.archive, check, xml

    result = await _generate(
        hass, result["flow_id"], backup_first=False,
        program=patch("custom_components.loxone_block_builder.block_flow.async_check_program", fake),
    )
    assert "Nothing to change" in result["description_placeholders"]["report"]
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY and result["data"]["status"] == "applied"


async def test_outputs_page_wires_optionally(hass: HomeAssistant, mock_fetch) -> None:
    """Outputs stay own entities unless wired; a setpoint target needs W or kW."""
    entry = await _setup(hass)
    hass.states.async_set("switch.charger", "off")
    hass.states.async_set("input_number.amps", "6", {"unit_of_measurement": "A"})
    hass.states.async_set("input_number.watts", "0", {"unit_of_measurement": "W"})
    result = await _to_charging(hass, entry)
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"control": "loxone"})
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"sensor_name": "Mode"})
    assert result["step_id"] == "outputs"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"charging_allowed": "switch.charger", "power_setpoint": "input_number.amps"}
    )
    assert result["errors"] == {"power_setpoint": "wrong_unit"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"charging_allowed": "switch.charger", "power_setpoint": "input_number.watts"}
    )
    summary = result["description_placeholders"]["summary"]
    assert "Charging allowed: → `switch.charger`" in summary
    assert "Load shedding: own entity only" in summary
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    result = await _generate(hass, result["flow_id"], backup_first=False, program=_fake_program(FULL))
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "finish"}
    )
    assert result["data"]["outputs"] == {
        "charging_allowed": "switch.charger", "power_setpoint": "input_number.watts",
    }
