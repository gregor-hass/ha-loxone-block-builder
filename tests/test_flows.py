"""Setup dialog and Add Loxone block dialog."""

from __future__ import annotations

from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.loxone_block_builder.const import DOMAIN

from .conftest import LOGIN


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
        {"block_type": "wallbox", "name": "Wallbox HA", "room": "Carport", "category": "Energy"},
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
    assert result["step_id"] == "confirm"
    summary = result["description_placeholders"]["summary"]
    assert "W → kW" in summary and "Wh → kWh" in summary and "Cac (Charging active): not used" in summary

    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    (subentry,) = [s for s in entry.subentries.values() if s.subentry_type == "block"]
    assert subentry.title == "Wallbox HA"
    assert subentry.data["room"] == {"uuid": "room-carport", "name": "Carport"}
    assert subentry.data["inputs"] == {"vc": "binary_sensor.car", "cp": "sensor.power", "mr": "sensor.energy"}
    assert subentry.data["status"] == "draft"

    status = next(s for s in hass.states.async_all("sensor") if s.entity_id.endswith("_status"))
    assert status.state == "draft"
    assert status.attributes["inputs"]["Cp"] == "sensor.power"

    # Same name again is refused
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "block"), context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"block_type": "wallbox", "name": "wallbox ha", "room": "Garage"}
    )
    assert result["errors"] == {"name": "name_exists"}

    # Edit: new room typed by hand, drop Mr
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "block"),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": subentry.subentry_id},
    )
    assert result["step_id"] == "block"
    shown = {k.schema: k.description for k in result["data_schema"].schema}
    assert shown["room"]["suggested_value"] == "Carport"
    assert shown["category"]["suggested_value"] == "Energy"
    room_options = result["data_schema"].schema["room"].config["options"]
    assert {"value": "Carport", "label": "Carport"} in room_options
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"block_type": "wallbox", "name": "Wallbox HA", "room": "Driveway"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"vc": "binary_sensor.car", "cp": "sensor.power"}
    )
    assert "(new room)" in result["description_placeholders"]["summary"]
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()

    subentry = entry.subentries[subentry.subentry_id]
    assert subentry.data["room"] == {"uuid": None, "name": "Driveway"}
    assert "mr" not in subentry.data["inputs"]


async def test_never_writes(hass: HomeAssistant, mock_fetch) -> None:
    """The only Miniserver call is the structure read."""
    await _setup(hass)
    assert mock_fetch.call_count == 1
