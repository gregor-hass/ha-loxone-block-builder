"""Entities tagged "Loxone sync": mapping, virtual inputs on no page, dialog and sync."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigSubentryData
from homeassistant.core import HomeAssistant, State
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.loxone_block_builder.const import DOMAIN
from custom_components.loxone_block_builder.generator import TaggedInput, tag, tag_virtual_inputs
from custom_components.loxone_block_builder.program import ProgramError, check_archive
from custom_components.loxone_block_builder.tagged import classify, value_of

from .conftest import LOGIN
from .test_flows import _fake_program, _generate
from .test_generator_real_shape import PATTERNS
from .test_program import _archive


def _vis(xml: bytes) -> dict[str, ET.Element]:
    return {c.get("U"): c for c in ET.fromstring(xml).iter("C") if c.get("Type") == "VirtualIn"}


@pytest.mark.parametrize(
    ("entity_id", "state", "attrs", "kind"),
    [
        ("binary_sensor.door", "on", {}, "digital"),
        ("light.kitchen", "off", {}, "digital"),
        ("lock.front", "locked", {}, "digital"),
        ("cover.blind", "open", {}, "digital"),
        ("person.me", "not_home", {}, "digital"),
        ("sensor.power", "3700", {"unit_of_measurement": "W"}, "analog"),
        ("input_number.x", "4", {}, "analog"),
        ("counter.c", "2", {}, "analog"),
        ("sensor.mode", "eco", {}, None),
        ("sensor.last", "2026-01-01T00:00:00", {"device_class": "timestamp"}, None),
        ("select.mode", "a", {}, None),
        ("climate.living", "heat", {}, None),
        ("button.go", "unknown", {}, None),
        ("weather.home", "sunny", {}, None),
    ],
)
def test_classify(entity_id, state, attrs, kind) -> None:
    assert classify(State(entity_id, state, attrs), entity_id)[0] == kind


def test_values() -> None:
    assert value_of("digital", State("lock.front", "locked")) == 1.0
    assert value_of("digital", State("lock.front", "unlocked")) == 0.0
    assert value_of("digital", State("person.me", "work")) == 0.0
    assert value_of("digital", State("light.x", "unavailable")) is None
    assert value_of("analog", State("sensor.p", "3700")) == 3700.0  # own unit, no conversion
    assert value_of("analog", State("sensor.p", "unknown")) is None


def test_virtual_inputs_on_no_page_and_renamed_by_id() -> None:
    _, xml = check_archive("x", _archive(PATTERNS))
    pages_before = {c.get("U"): len(list(c)) for c in ET.fromstring(xml).iter("C") if c.get("Type") == "Page"}
    new_xml, result, uuids = tag_virtual_inputs(xml, [
        TaggedInput("r1", "Door kitchen", False), TaggedInput("r2", "House power", True),
    ])
    vis = _vis(new_xml)
    assert vis[uuids["r1"]].get("Title") == "Door kitchen" and vis[uuids["r1"]].get("Analog") != "true"
    assert vis[uuids["r2"]].get("Analog") == "true"
    root = ET.fromstring(new_xml)
    caption = next(c for c in root.iter("C") if c.get("Type") == "VirtualInCaption")
    assert {uuids["r1"], uuids["r2"]} <= {c.get("U") for c in caption.iter("C")}
    assert not any(c.get("Type") == "InputRef" and c.get("Ref") in uuids.values() for c in root.iter("C"))
    pages_after = {c.get("U"): len(list(c)) for c in root.iter("C") if c.get("Type") == "Page"}
    assert pages_after == pages_before  # nothing placed on a page

    # Again with the IDs: nothing to change; a new name renames the same input.
    same, _, again = tag_virtual_inputs(new_xml, [
        TaggedInput("r1", "Door kitchen", False, uuids["r1"]), TaggedInput("r2", "House power", True, uuids["r2"]),
    ])
    assert same == new_xml and again == uuids
    renamed, result, _ = tag_virtual_inputs(new_xml, [TaggedInput("r1", "Kitchen door", False, uuids["r1"])])
    assert _vis(renamed)[uuids["r1"]].get("Title") == "Kitchen door"
    assert result.added == ["Renamed VirtualIn: Door kitchen → Kitchen door"]


def test_name_clash_and_full_run() -> None:
    _, xml = check_archive("x", _archive(PATTERNS))
    existing = next(iter(_vis(xml).values())).get("Title")
    with pytest.raises(ProgramError, match="already exists"):
        tag_virtual_inputs(xml, [TaggedInput("r1", existing, False)])
    result, uuids = tag(_archive(PATTERNS), [TaggedInput("r1", "Door kitchen", False)])
    assert result.ok and result.archive is not None and "r1" in uuids
    assert all(result.checks.values()), result.checks


async def _setup(hass: HomeAssistant, subentries=None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, title="Test Miniserver", unique_id="TEST0000SERIAL", data=LOGIN,
        subentries_data=subentries or [],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _tag(hass: HomeAssistant, entity_id: str, state: str, attrs=None) -> er.RegistryEntry:
    registry = er.async_get(hass)
    domain, object_id = entity_id.split(".")
    entry = registry.async_get_or_create(domain, "test", object_id, suggested_object_id=object_id)
    label = next(l.label_id for l in lr.async_get(hass).async_list_labels() if l.name == "Loxone sync")
    entry = registry.async_update_entity(entry.entity_id, labels={label})
    hass.states.async_set(entry.entity_id, state, attrs or {})
    return entry


async def test_dialog_creates_virtual_inputs(hass: HomeAssistant, mock_fetch) -> None:
    entry = await _setup(hass)
    assert any(l.name == "Loxone sync" for l in lr.async_get(hass).async_list_labels())  # label made
    door = _tag(hass, "binary_sensor.door", "on", {"friendly_name": "Door"})
    power = _tag(hass, "sensor.power", "3700", {"unit_of_measurement": "W", "friendly_name": "Power"})
    _tag(hass, "select.mode", "a")
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "tagged"), context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "entities"
    placeholders = result["description_placeholders"]
    assert "`binary_sensor.door` → **digital**" in placeholders["mapped"]
    assert "`sensor.power` → **analog** (number (W))" in placeholders["mapped"]
    assert "`select.mode`: a choice (text)" in placeholders["skipped"]
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"binary_sensor.door": "Haustür", "sensor.power": "Haustür"}
    )
    assert result["errors"] == {"sensor.power": "duplicate_name"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"binary_sensor.door": "Haustür", "sensor.power": "Power"}
    )
    assert result["step_id"] == "confirm" and "**Haustür** (digital)" in result["description_placeholders"]["summary"]
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {})
    result = await _generate(hass, result["flow_id"], backup_first=False, program=_fake_program(PATTERNS))
    assert result["type"] is FlowResultType.MENU, result
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], {"next_step_id": "finish"})
    items = result["data"]["items"]
    assert items[door.id]["name"] == "Haustür" and items[door.id]["kind"] == "digital" and items[door.id]["uuid"]
    assert items[power.id]["kind"] == "analog"
    assert hass.states.get("binary_sensor.door").name == "Door"  # the entity keeps its name
    await hass.async_block_till_done()
    assert hass.states.get("switch.loxone_sync_sync_tagged_entities_to_loxone").state == "off"

    # Only one per Miniserver.
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "tagged"), context={"source": SOURCE_USER}
    )
    assert result["reason"] == "already_configured"


async def test_sync_sends_by_id_and_follows_renames(hass: HomeAssistant, mock_fetch) -> None:
    await _setup(hass)  # makes the label
    door = _tag(hass, "binary_sensor.door", "on")
    _, xml = check_archive("x", _archive(PATTERNS))
    new_xml, _, uuids = tag_virtual_inputs(xml, [TaggedInput(door.id, "Haustür", False)])
    for e in hass.config_entries.async_entries(DOMAIN):
        await hass.config_entries.async_remove(e.entry_id)
    sent: list = []

    async def fake_check(hass, data):
        return "sps_1.zip", b"", None, new_xml

    async def fake_send(live, target, value):
        sent.append((target, value))

    with (
        patch("custom_components.loxone_block_builder.switch.async_check_program", fake_check),
        patch("custom_components.loxone_block_builder.switch.send_value", fake_send),
    ):
        entry = await _setup(hass, [ConfigSubentryData(
            subentry_type="tagged", title="Loxone sync", unique_id=None,
            data={"name": "Loxone sync", "status": "applied", "items": {door.id: {
                "entity_id": "binary_sensor.door", "name": "Haustür", "kind": "digital",
                "uuid": uuids[door.id]}}},
        )])
        entry.runtime_data.live.client.status = "connected"
        switch = "switch.loxone_sync_sync_tagged_entities_to_loxone"
        await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
        await hass.async_block_till_done()
        assert sent == [(uuids[door.id], "1")]

        # The entity is renamed in Home Assistant: still synced, to the same input.
        er.async_get(hass).async_update_entity("binary_sensor.door", new_entity_id="binary_sensor.front_door")
        await hass.async_block_till_done()
        hass.states.async_set("binary_sensor.front_door", "off")
        await hass.async_block_till_done()
        assert sent[-1] == (uuids[door.id], "0")
        assert "binary_sensor.front_door" in hass.states.get(switch).attributes
    await hass.config_entries.async_unload(entry.entry_id)
