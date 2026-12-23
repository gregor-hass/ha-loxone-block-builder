"""Value sync: conversion, lookup, and the switch (made-up program and hosts)."""

from __future__ import annotations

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
from .test_generator_real_shape import _run_values


def _program() -> bytes:
    """A program with the virtual inputs "Wallbox HA Vc" and "Wallbox HA Cp"."""
    _, xml = check_archive("sps_new.zip", _run_values().archive)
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
    found = find_virtual_inputs(_program(), ["Wallbox HA Vc", "Wallbox HA Cp", "Wallbox HA Mr"])
    assert found["Wallbox HA Vc"] and found["Wallbox HA Cp"]
    assert found["Wallbox HA Vc"] != found["Wallbox HA Cp"]
    assert found["Wallbox HA Mr"] is None


def test_block_sync_resolve() -> None:
    sync = BlockSync.from_data(
        "Wallbox HA", WALLBOX, {"inputs": {"vc": "binary_sensor.car", "cp": "sensor.p", "mr": "sensor.e"}}
    )
    problems = sync.resolve(_program())
    assert [i.title for i in sync.inputs] == ["Wallbox HA Vc", "Wallbox HA Cp", "Wallbox HA Mr"]
    assert len(problems) == 1 and "Wallbox HA Mr" in problems[0]


async def test_switch(hass: HomeAssistant, mock_fetch) -> None:
    """Off by default; when on, sends only to the generated inputs and follows changes."""
    xml = _program()
    uuids = find_virtual_inputs(xml, ["Wallbox HA Vc", "Wallbox HA Cp"])
    sent: list[tuple[str, str]] = []

    async def fake_check(hass, data):
        return "sps_1.zip", b"", None, xml

    async def fake_send(session, host, port, user, password, target, value, verify_ssl=True):
        sent.append((target, value))

    hass.states.async_set("binary_sensor.car", "on")
    hass.states.async_set("sensor.p", "3700", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, title="Test Miniserver", unique_id="TEST0000SERIAL", data=LOGIN,
        subentries_data=[ConfigSubentryData(
            subentry_type="block", title="Wallbox HA", unique_id=None,
            data={"block_type": "wallbox", "name": "Wallbox HA", "status": "draft",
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
        (switch_id,) = [s.entity_id for s in hass.states.async_all("switch")]
        assert hass.states.get(switch_id).state == "off"
        assert sent == []  # nothing is sent while off

        await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id}, blocking=True)
        await hass.async_block_till_done()
        assert sent == [(uuids["Wallbox HA Vc"], "1"), (uuids["Wallbox HA Cp"], "3.7")]

        hass.states.async_set("sensor.p", "11000", {"unit_of_measurement": "W"})
        hass.states.async_set("sensor.p", "11000", {"unit_of_measurement": "W", "x": 1})  # same value
        await hass.async_block_till_done()
        assert sent[-1] == (uuids["Wallbox HA Cp"], "11") and len(sent) == 3
        attrs = hass.states.get(switch_id).attributes
        assert attrs["cp"]["last_sent"] == 11.0 and attrs["cp"]["error"] is None

        await hass.services.async_call("switch", "turn_off", {"entity_id": switch_id}, blocking=True)
        hass.states.async_set("binary_sensor.car", "off")
        await hass.async_block_till_done()
        assert len(sent) == 3  # nothing after turning off
    await hass.config_entries.async_unload(entry.entry_id)


def test_home_assistant_charging_feeds_limit_and_mode() -> None:
    data = {
        "inputs": {"vc": "binary_sensor.car"},
        "charging": {"control": "home_assistant", "limit": "number.limit"},
    }
    sync = BlockSync.from_data("Wallbox HA", WALLBOX, data)
    assert [(i.title, i.entity_id, i.kind) for i in sync.inputs] == [
        ("Wallbox HA Vc", "binary_sensor.car", "binary"),
        ("Wallbox HA Limit", "number.limit", "power_limit"),
        ("Wallbox HA HA mode", "", "constant"),
    ]
    assert convert("constant", None) == 1.0
