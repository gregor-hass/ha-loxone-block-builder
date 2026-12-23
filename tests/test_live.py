"""Charging mode sensor and live connection sensor (made-up structure and IDs)."""

from __future__ import annotations

import copy
from unittest.mock import patch

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.loxone_block_builder.const import DOMAIN

from .conftest import LOGIN, STRUCTURE

MODE, MODES, LIMIT = "mode-state-id", "modes-state-id", "limit-state-id"


async def test_charging_mode_sensor(hass: HomeAssistant, mock_fetch) -> None:
    structure = copy.deepcopy(STRUCTURE)
    structure["controls"]["wb-ha"] = {
        "name": "Wallbox HA", "type": "Wallbox2", "uuidAction": "wb-ha",
        "room": "room-carport", "cat": "cat-energy",
        "states": {"mode": MODE, "modes": MODES, "limit": LIMIT},
    }
    mock_fetch.return_value = structure
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, title="Test Miniserver", unique_id="TEST0000SERIAL", data=LOGIN,
        subentries_data=[ConfigSubentryData(
            subentry_type="block", title="Wallbox HA", unique_id=None,
            data={"block_type": "wallbox", "name": "Wallbox HA", "status": "draft", "inputs": {},
                  "charging": {"control": "loxone", "sensor_name": "Wallbox HA charging mode"}},
        )],
    )
    entry.add_to_hass(hass)
    with patch("custom_components.loxone_block_builder.coordinator.fetch_structure", return_value=structure):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    ids = {s.entity_id for s in hass.states.async_all("sensor")}
    (mode_id,) = [i for i in ids if i.endswith("charging_mode")]
    (live_id,) = [i for i in ids if i.endswith("live_connection")]
    assert hass.states.get(mode_id).state == "unavailable"  # no live connection yet

    # The block name is not repeated in the sensor's name.
    assert hass.states.get(mode_id).attributes["friendly_name"] == "Wallbox HA Charging mode"

    live = entry.runtime_data.live
    live.client.status = "connected"
    live._status("connected", None)
    await hass.async_block_till_done()
    assert hass.states.get(live_id).attributes["states"] == 0
    live._values({MODES: '[{"id":1,"name":"Solar"},{"id":2,"name":"Fast"}]', MODE: 2.0, LIMIT: 11.0})
    await hass.async_block_till_done()
    state = hass.states.get(mode_id)
    assert state.state == "Fast"
    assert state.attributes["mode_id"] == 2 and state.attributes["limit_kw"] == 11.0
    assert state.attributes["modes"] == {"1": "Solar", "2": "Fast"}
    assert hass.states.get(live_id).state == "connected"
    assert hass.states.get(live_id).attributes["states"] == 3  # updated once states arrive

    live._values({MODE: 99.0})
    await hass.async_block_till_done()
    assert hass.states.get(mode_id).state == "Manual"

    live.client.status, live.client.detail = "disconnected", "gone"
    live._status("disconnected", "gone")
    await hass.async_block_till_done()
    assert hass.states.get(mode_id).state == "unavailable"
    assert hass.states.get(live_id).attributes["detail"] == "gone"
    await hass.config_entries.async_unload(entry.entry_id)
