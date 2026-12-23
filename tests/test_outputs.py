"""Block outputs: own entities, and forwarding to wired entities (made-up IDs)."""

from __future__ import annotations

import copy
from unittest.mock import patch

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.loxone_block_builder.const import DOMAIN

from .conftest import LOGIN, STRUCTURE

BLOCK = "aaaaaaaa-0000-0040-ffffffffffffffff"
STATES = {"enabled": "s-enabled", "limit": "s-limit", "phaseSwitching": "s-phase",
          "loadshed": "s-shed", "temporaryLimitation": "s-temp", "priority": "s-prio",
          "mode": "s-mode", "modes": "s-modes"}


async def _setup(hass: HomeAssistant, outputs: dict | None = None):
    structure = copy.deepcopy(STRUCTURE)
    structure["controls"][BLOCK] = {"name": "Wallbox", "type": "Wallbox2", "room": "room-carport",
                                    "cat": "cat-energy", "states": STATES,
                                    "details": {"min": 4.16, "max": 11}}
    data = {"block_type": "wallbox", "name": "Wallbox", "status": "applied", "block_uuid": BLOCK,
            "inputs": {}, "charging": {"control": "loxone", "sensor_name": "Mode"}}
    if outputs:
        data["outputs"] = outputs
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, title="Test Miniserver", unique_id="TEST0000SERIAL", data=LOGIN,
        subentries_data=[ConfigSubentryData(subentry_type="block", title="Wallbox", unique_id=None,
                                            data=data)],
    )
    entry.add_to_hass(hass)
    with patch("custom_components.loxone_block_builder.coordinator.fetch_structure",
               return_value=structure):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    live = entry.runtime_data.live
    live.client.status = "connected"
    live._status("connected", None)
    return entry, live


async def test_outputs_are_own_entities(hass: HomeAssistant, mock_fetch) -> None:
    entry, live = await _setup(hass)
    assert hass.states.get("binary_sensor.wallbox_charging_allowed").state == "unavailable"
    live._values({"s-enabled": 1.0, "s-limit": 7.4, "s-phase": 0.0, "s-shed": 0.0,
                  "s-temp": 1.0, "s-prio": 2.0})
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.wallbox_charging_allowed").state == "on"
    assert hass.states.get("binary_sensor.wallbox_phase_switching").state == "off"
    assert hass.states.get("binary_sensor.wallbox_load_shedding").state == "off"
    assert hass.states.get("binary_sensor.wallbox_temporary_limitation").state == "on"
    setpoint = hass.states.get("sensor.wallbox_power_setpoint")
    assert setpoint.state == "7.4" and setpoint.attributes["unit_of_measurement"] == "kW"
    assert hass.states.get("sensor.wallbox_priority").state == "2.0"
    assert hass.states.get("switch.wallbox_forward_outputs") is None  # nothing wired
    await hass.config_entries.async_unload(entry.entry_id)


async def test_forwarding_to_wired_entities(hass: HomeAssistant, mock_fetch) -> None:
    hass.states.async_set("input_boolean.charger", "off")
    hass.states.async_set("input_number.watts", "0", {"unit_of_measurement": "W"})
    on = async_mock_service(hass, "switch", "turn_on")
    off = async_mock_service(hass, "switch", "turn_off")
    set_value = async_mock_service(hass, "input_number", "set_value")
    entry, live = await _setup(hass, {"charging_allowed": "input_boolean.charger",
                                      "power_setpoint": "input_number.watts"})
    on = async_mock_service(hass, "input_boolean", "turn_on")
    off = async_mock_service(hass, "input_boolean", "turn_off")
    set_value = async_mock_service(hass, "input_number", "set_value")
    live._values({"s-enabled": 1.0, "s-limit": 7.4})
    await hass.async_block_till_done()
    forward = "switch.wallbox_forward_outputs"
    assert hass.states.get(forward).state == "off"
    assert on == [] and set_value == []  # nothing is forwarded while off

    await hass.services.async_call("switch", "turn_on", {"entity_id": forward}, blocking=True)
    await hass.async_block_till_done()
    assert [c.data["entity_id"] for c in on] == ["input_boolean.charger"]
    assert set_value[-1].data == {"entity_id": "input_number.watts", "value": 7400.0}  # kW -> W

    live._values({"s-enabled": 0.0})
    await hass.async_block_till_done()
    assert [c.data["entity_id"] for c in off] == ["input_boolean.charger"]
    assert len(set_value) == 1  # the setpoint did not change, so it is not sent again
    attrs = hass.states.get(forward).attributes
    assert attrs["charging_allowed"] == {"to": "input_boolean.charger", "last_forwarded": False, "error": None}
    assert hass.states.get("binary_sensor.wallbox_charging_allowed").attributes["wired_to"] == "input_boolean.charger"
    await hass.config_entries.async_unload(entry.entry_id)
