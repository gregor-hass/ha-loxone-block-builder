"""Value sync: conversion, lookup, and the switch (made-up program and hosts)."""

from __future__ import annotations

import copy

from unittest.mock import patch

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant, State
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.loxone_block_builder.blocks import WALLBOX
from custom_components.loxone_block_builder.const import DOMAIN
from custom_components.loxone_block_builder.program import check_archive
from custom_components.loxone_block_builder.sync import (
    BlockSync,
    convert,
    find_virtual_inputs,
    format_value,
)

from .conftest import LOGIN
from .test_generator_real_shape import PATTERNS, VALUES, u
from .test_program import _archive


def _program() -> bytes:
    """A program whose Wallbox is linked: virtual inputs "Wallbox Vc" and "Wallbox Cp"."""
    from custom_components.loxone_block_builder.generator import link

    result = link(_archive(PATTERNS), block_uuid=u(0x40), program_type="Wallbox", value_inputs=VALUES)
    _, xml = check_archive("sps_new.zip", result.archive)
    return xml


def test_convert() -> None:
    assert convert("binary", State("binary_sensor.car", "on")) == 1.0
    assert convert("binary", State("binary_sensor.car", "off")) == 0.0
    assert convert("binary", State("binary_sensor.car", "unavailable")) is None
    w = State("sensor.p", "3700", {"unit_of_measurement": "W"})
    assert convert("power", w) == 3.7
    assert convert("power", State("sensor.p", "1.5", {"unit_of_measurement": "kW"})) == 1.5
    assert convert("power", State("sensor.p", "1.5", {"unit_of_measurement": "PS"})) is None
    assert convert("energy", State("sensor.e", "unknown", {"unit_of_measurement": "kWh"})) is None
    assert convert("power", None) is None


def test_format_value() -> None:
    assert format_value(1.0) == "1"
    assert format_value(3.7) == "3.7"
    assert format_value(12345678.123456) == "12345678.1235"
    assert format_value(-0.00001) == "0"


def test_find_virtual_inputs() -> None:
    found = find_virtual_inputs(_program(), ["Wallbox Vc", "Wallbox Cp", "Wallbox Mr"])
    assert found["Wallbox Vc"] and found["Wallbox Cp"]
    assert found["Wallbox Vc"] != found["Wallbox Cp"]
    assert found["Wallbox Mr"] is None


def test_block_sync_resolve() -> None:
    sync = BlockSync.from_data(
        "Wallbox", WALLBOX, {"inputs": {"vc": "binary_sensor.car", "cp": "sensor.p", "mr": "sensor.e"}}
    )
    problems = sync.resolve(_program())
    assert [i.title for i in sync.inputs] == ["Wallbox Vc", "Wallbox Cp", "Wallbox Mr"]
    assert len(problems) == 1 and "Wallbox Mr" in problems[0]


async def test_switch(hass: HomeAssistant, mock_fetch) -> None:
    """Off by default; when on, sends only to the generated inputs and follows changes."""
    xml = _program()
    uuids = find_virtual_inputs(xml, ["Wallbox Vc", "Wallbox Cp"])
    sent: list[tuple[str, str]] = []

    async def fake_check(hass, data):
        return "sps_1.zip", b"", None, xml

    async def fake_send(live, target, value):
        sent.append((target, value))

    hass.states.async_set("binary_sensor.car", "on")
    hass.states.async_set("sensor.p", "3700", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, title="Test Miniserver", unique_id="TEST0000SERIAL", data=LOGIN,
        subentries_data=[ConfigSubentryData(
            subentry_type="block", title="Wallbox", unique_id=None,
            data={"block_type": "wallbox", "name": "Wallbox", "status": "draft",
                  "inputs": {"vc": "binary_sensor.car", "cp": "sensor.p"}},
        )],
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.loxone_block_builder.switch.async_check_program", fake_check),
        patch("custom_components.loxone_block_builder.switch.send_value", fake_send),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entry.runtime_data.live.client.status = "connected"
        (switch_id,) = [s.entity_id for s in hass.states.async_all("switch")]
        assert hass.states.get(switch_id).state == "off"
        assert sent == []  # nothing is sent while off

        await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id}, blocking=True)
        await hass.async_block_till_done()
        assert sent == [(uuids["Wallbox Vc"], "1"), (uuids["Wallbox Cp"], "3.7")]

        hass.states.async_set("sensor.p", "11000", {"unit_of_measurement": "W"})
        hass.states.async_set("sensor.p", "11000", {"unit_of_measurement": "W", "x": 1})  # same value
        await hass.async_block_till_done()
        assert sent[-1] == (uuids["Wallbox Cp"], "11") and len(sent) == 3
        attrs = hass.states.get(switch_id).attributes
        assert attrs["cp"]["last_sent"] == 11.0 and attrs["cp"]["error"] is None

        # The live connection drops and comes back: everything is sent again.
        live = entry.runtime_data.live
        live.client.status = "disconnected"
        live._status("disconnected", None)
        live.client.status = "connected"
        live._status("connected", None)
        await hass.async_block_till_done()
        assert len(sent) == 5 and sent[-2:] == [(uuids["Wallbox Vc"], "1"), (uuids["Wallbox Cp"], "11")]

        await hass.services.async_call("switch", "turn_off", {"entity_id": switch_id}, blocking=True)
        hass.states.async_set("binary_sensor.car", "off")
        await hass.async_block_till_done()
        assert len(sent) == 5  # nothing after turning off
    await hass.config_entries.async_unload(entry.entry_id)


def test_a_chosen_limit_entity_wins() -> None:
    data = {"charging": {"control": "home_assistant", "limit": "input_number.l"}}
    sync = BlockSync.from_data("Wallbox", WALLBOX, data, "number.own")
    assert [i.entity_id for i in sync.inputs] == ["input_number.l", ""]


def test_home_assistant_charging_feeds_limit_and_mode() -> None:
    data = {
        "inputs": {"vc": "binary_sensor.car"},
        "charging": {"control": "home_assistant"},
    }
    sync = BlockSync.from_data("Wallbox", WALLBOX, data, "number.limit")
    assert [(i.title, i.entity_id, i.kind) for i in sync.inputs] == [
        ("Wallbox Vc", "binary_sensor.car", "binary"),
        ("Wallbox Limit", "number.limit", "power_limit"),
        ("Wallbox HA mode", "", "constant"),
    ]
    assert convert("constant", None) == 1.0


async def test_switch_sends_the_charging_limit_number(hass: HomeAssistant, mock_fetch) -> None:
    """Home Assistant control: the device's Charging limit (11 kW default) and HA mode = 1."""
    from custom_components.loxone_block_builder.blocks import HA_LIMIT, HA_SELECT
    from custom_components.loxone_block_builder.generator import ValueInput, link

    from .test_link import BLOCK, FULL

    values = [ValueInput("connected", "Vc", False), ValueInput(HA_LIMIT.connector, HA_LIMIT.loxone, True),
              ValueInput(HA_SELECT.connector, HA_SELECT.loxone, False)]
    _, xml = check_archive("x.zip", link(_archive(FULL), block_uuid=BLOCK, program_type="Wallbox",
                                         value_inputs=values).archive)
    uuids = find_virtual_inputs(xml, ["Wallbox Vc", "Wallbox Limit", "Wallbox HA mode"])
    sent: list[tuple[str, str]] = []

    async def fake_check(hass, data):
        return "sps_1.zip", b"", None, xml

    async def fake_send(live, target, value):
        sent.append((target, value))

    hass.states.async_set("binary_sensor.car", "off")
    structure = copy.deepcopy(mock_fetch.return_value)
    structure["controls"][BLOCK] = {"name": "Wallbox", "type": "Wallbox2",
                                    "details": {"min": 4.16, "max": 11}}
    mock_fetch.return_value = structure
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, title="Test Miniserver", unique_id="TEST0000SERIAL", data=LOGIN,
        subentries_data=[ConfigSubentryData(
            subentry_type="block", title="Wallbox", unique_id=None,
            data={"block_type": "wallbox", "name": "Wallbox", "status": "applied",
                  "block_uuid": BLOCK, "inputs": {"vc": "binary_sensor.car"},
                  "charging": {"control": "home_assistant", "sensor_name": "Mode"}},
        )],
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.loxone_block_builder.switch.async_check_program", fake_check),
        patch("custom_components.loxone_block_builder.switch.send_value", fake_send),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entry.runtime_data.live.client.status = "connected"
        state = hass.states.get("number.wallbox_charging_limit")
        assert state.state == "11.0"
        assert (state.attributes["min"], state.attributes["max"]) == (4.16, 11.0)  # the block's range
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": "switch.wallbox_sync_values_to_loxone"}, blocking=True
        )
        await hass.async_block_till_done()
        assert sorted(sent) == sorted([
            (uuids["Wallbox Vc"], "0"), (uuids["Wallbox Limit"], "11"), (uuids["Wallbox HA mode"], "1"),
        ])
        await hass.services.async_call(
            "number", "set_value", {"entity_id": "number.wallbox_charging_limit", "value": 7.4}, blocking=True
        )
        await hass.async_block_till_done()
        assert sent[-1] == (uuids["Wallbox Limit"], "7.4")
        state_obj = hass.states.get("number.wallbox_charging_limit")
        hass.states.async_set("number.wallbox_charging_limit", "20", state_obj.attributes)
        await hass.async_block_till_done()
        assert sent[-1] == (uuids["Wallbox Limit"], "11")  # kept inside the block's range


def test_limit_range_comes_from_the_block() -> None:
    from custom_components.loxone_block_builder.blocks import clamp, limit_range

    structure = {"controls": {"b1": {"type": "Wallbox2", "name": "Wallbox",
                                     "details": {"min": 4.16, "max": 11}}}}
    assert limit_range(structure, {"block_uuid": "b1"}) == (4.16, 11.0)
    assert limit_range(structure, {"name": "Wallbox"}) == (4.16, 11.0)  # older entries
    assert limit_range(structure, {"block_uuid": "other", "name": "Other"}) is None
    assert limit_range({"controls": {"b1": {"details": {}}}}, {"block_uuid": "b1"}) is None
    assert clamp(22, (4.16, 11.0)) == 11.0 and clamp(1, (4.16, 11.0)) == 4.16
    assert clamp(22, None) == 22


async def test_values_wait_quietly_while_connecting(hass: HomeAssistant, mock_fetch, caplog) -> None:
    """Before the live connection is up nothing is sent and nothing is logged."""
    xml = _program()
    sent: list = []

    async def fake_check(hass, data):
        return "sps_1.zip", b"", None, xml

    async def fake_send(live, target, value):
        sent.append((target, value))

    hass.states.async_set("binary_sensor.car", "on")
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, title="Test Miniserver", unique_id="TEST0000SERIAL", data=LOGIN,
        subentries_data=[ConfigSubentryData(
            subentry_type="block", title="Wallbox", unique_id=None,
            data={"block_type": "wallbox", "name": "Wallbox", "status": "applied",
                  "inputs": {"vc": "binary_sensor.car"}},
        )],
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.loxone_block_builder.switch.async_check_program", fake_check),
        patch("custom_components.loxone_block_builder.switch.send_value", fake_send),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entry.runtime_data.live.client.status = "connected"
        live = entry.runtime_data.live
        live.client.status = "connecting"
        (switch_id,) = [s.entity_id for s in hass.states.async_all("switch")]
        await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id}, blocking=True)
        await hass.async_block_till_done()
        assert sent == [] and "failed" not in caplog.text
        live.client.status = "connected"
        live._status("connected", None)
        await hass.async_block_till_done()
        assert len(sent) == 1
    await hass.config_entries.async_unload(entry.entry_id)
