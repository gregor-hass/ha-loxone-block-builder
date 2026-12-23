"""Generator on a program shaped like a real Loxone Config 17 program.

Made-up IDs; the layout follows a real program: the block's inputs read the outputs
of virtual inputs through <Co><In Input=.../></Co>, rooms and categories live in
PlaceCaption/CategoryCaption lists, blocks carry SpStates and page positions.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from custom_components.loxone_block_builder.generator import ValueInput, generate, identities
from custom_components.loxone_block_builder.program import check_archive

from .test_program import _archive


def u(n: int) -> str:
    return f"aaaaaaaa-0000-{n:04x}-ffffffffffffffff"


ROOM_CARPORT, ROOM_GARAGE, CAT_ENERGY = u(0x10), u(0x11), u(0x20)
XML = f"""<?xml version="1.0" encoding="utf-8"?>
<C Type="LoxLIVE" V="179" Title="Test">
 <C Type="Document" V="17040000" Date="2026-01-01 00:00:00" DateS="1" NumO="9" U="{u(1)}">
  <C Type="CategoryCaption" V="179" U="{u(2)}" Title="Kategorien">
   <C Type="Category" V="179" U="{CAT_ENERGY}" Title="Energie" RGR="{u(0x21)}"/>
  </C>
  <C Type="PlaceCaption" V="179" U="{u(3)}" Title="Räume">
   <nd u="{u(0x30)}" t="1" ctrlUuid="{ROOM_CARPORT}"/>
   <C Type="Place" V="179" U="{ROOM_CARPORT}" Title="Carport" RGR="{u(0x12)}"/>
   <C Type="Place" V="179" U="{ROOM_GARAGE}" Title="Garage" RGR="{u(0x13)}"/>
  </C>
  <C Type="Page" V="179" U="{u(4)}" Title="Carport">
   <C Type="Wallbox" V="179" U="{u(0x40)}" Title="Wallbox" Px="9504" Py="3552" Px2="12192" Py2="5592" SpStates="{u(0x41)},{u(0x42)}">
    <Co K="allow" Inv="true" U="{u(0x43)}"/>
    <Co K="connected" Nc="1" U="{u(0x44)}"><In Input="{u(0x52)}"/></Co>
    <Co K="power" Nc="1" U="{u(0x45)}"><In Input="{u(0x62)}"/></Co>
    <Co K="energy" U="{u(0x47)}"/>
    <Co K="active" U="{u(0x48)}"/>
    <Co K="stateOfCharge" U="{u(0x49)}"/>
    <Co K="outPower" U="{u(0x46)}"/>
    <IoData Visu="true" Cr="{CAT_ENERGY}" Pr="{ROOM_CARPORT}" UseInFav="true"/>
   </C>
   <C Type="PushButton" V="179" U="{u(0x50)}" Title="Wallbox_Vc" Px="4416" Py="4896" Px2="7104" Py2="6168" SpStates="{u(0x51)}">
    <Co K="InputTrigger" U="{u(0x53)}"/>
    <Co K="Q" U="{u(0x52)}"/>
    <IoData Visu="true" Cr="{CAT_ENERGY}" Pr="{ROOM_CARPORT}"/>
   </C>
   <C Type="PushDimmer" V="179" U="{u(0x60)}" Title="Wallbox_Cp" Px="4512" Py="8352" Px2="7200" Py2="9432" SpStates="{u(0x61)}">
    <Co K="Max" Def="11" U="{u(0x63)}"/>
    <Co K="AQ" U="{u(0x62)}"/>
    <IoData Visu="true" Cr="{CAT_ENERGY}" Pr="{ROOM_CARPORT}"/>
   </C>
  </C>
 </C>
</C>""".encode()


def _run():
    return generate(
        _archive(XML), control_type="Wallbox", template_uuid=u(0x40),
        template_room=ROOM_CARPORT, template_cat=CAT_ENERGY, name="Wallbox HA",
        room_uuid=ROOM_GARAGE, cat_uuid=CAT_ENERGY,
    )


def test_copies_block_and_its_inputs_only() -> None:
    result = _run()
    assert result.ok, result.problems
    assert result.added == [
        "Wallbox: Wallbox HA", "PushButton: Wallbox HA_Vc", "PushDimmer: Wallbox HA_Cp",
    ]


def test_copy_is_wired_has_own_ids_and_sits_below() -> None:
    result = _run()
    _, xml = check_archive("sps_new.zip", result.archive)
    root = ET.fromstring(xml)
    assert max(identities(root).values()) == 1  # also status IDs (SpStates)
    by_title = {c.get("Title"): c for c in root.iter("C")}
    block, vc, cp = by_title["Wallbox HA"], by_title["Wallbox HA_Vc"], by_title["Wallbox HA_Cp"]
    # Inputs read the copied virtual inputs, not the originals.
    assert block.find("Co[@K='connected']/In").get("Input") == vc.find("Co[@K='Q']").get("U")
    assert block.find("Co[@K='power']/In").get("Input") == cp.find("Co[@K='AQ']").get("U")
    assert block.get("SpStates") != by_title["Wallbox"].get("SpStates")
    # New room, same category; the original keeps its room.
    assert block.find("IoData").get("Pr") == ROOM_GARAGE
    assert block.find("IoData").get("Cr") == CAT_ENERGY
    assert by_title["Wallbox"].find("IoData").get("Pr") == ROOM_CARPORT
    # Placed below the originals (which span 3552..9432), same horizontal position.
    assert int(block.get("Py")) > 9432 and block.get("Px") == "9504"
    # Room and category lists are untouched: still one of each.
    assert sum(1 for c in root.iter("C") if c.get("Type") == "PlaceCaption") == 1
    assert sum(1 for c in root.iter("C") if c.get("Type") == "CategoryCaption") == 1


# Vc as Loxone Config 17 writes a virtual input: the input lives in the Periphery
# tree (VirtualInCaption); on the page an InputRef points to it (Ref) and reads its
# outputs; the Wallbox reads the InputRef's output.
VI_XML = XML.replace(
    f'<C Type="Page" V="179" U="{u(4)}" Title="Carport">'.encode(),
    f'''<C Type="VirtualInCaption" V="179" U="{u(5)}" Title="Virtuelle Eingänge">
   <C Type="VirtualIn" V="179" U="{u(0x70)}" Title="Wallbox_Vc">
    <Co K="Q" U="{u(0x71)}"/>
    <Co K="Qm" U="{u(0x72)}"/>
   </C>
  </C>
  <C Type="Page" V="179" U="{u(4)}" Title="Carport">
   <C Type="InputRef" V="179" U="{u(0x80)}" Title="Wallbox_Vc" Px="6432" Py="4224" Px2="8544" Py2="4416" Ref="{u(0x70)}" LinkRefType="71">
    <Co K="AI" Nc="1" U="{u(0x81)}"><In Input="{u(0x71)}"/></Co>
    <Co K="I" Nc="1" U="{u(0x82)}"><In Input="{u(0x72)}"/></Co>
    <Co K="AQ" U="{u(0x83)}"/>
    <Co K="Q" U="{u(0x84)}"/>
   </C>'''.encode(),
).replace(f'<In Input="{u(0x52)}"/>'.encode(), f'<In Input="{u(0x83)}"/>'.encode())


def test_virtual_input_gets_its_own_copy() -> None:
    result = generate(
        _archive(VI_XML), control_type="Wallbox", template_uuid=u(0x40),
        template_room=ROOM_CARPORT, template_cat=CAT_ENERGY, name="Wallbox HA",
        room_uuid=ROOM_GARAGE, cat_uuid=CAT_ENERGY,
    )
    assert result.ok, result.problems
    assert "InputRef: Wallbox HA_Vc" in result.added and "VirtualIn: Wallbox HA_Vc" in result.added
    _, xml = check_archive("sps_new.zip", result.archive)
    root = ET.fromstring(xml)
    assert max(identities(root).values()) == 1
    by_type_title = {(c.get("Type"), c.get("Title")): c for c in root.iter("C")}
    vi = by_type_title[("VirtualIn", "Wallbox HA_Vc")]
    ref = by_type_title[("InputRef", "Wallbox HA_Vc")]
    block = by_type_title[("Wallbox", "Wallbox HA")]
    # The copied VI sits in the virtual inputs list, next to the original.
    caption = next(c for c in root.iter("C") if c.get("Type") == "VirtualInCaption")
    assert vi in list(caption)
    # Chain: new VI -> new InputRef -> new Wallbox.
    assert ref.get("Ref") == vi.get("U")
    assert ref.find("Co[@K='I']/In").get("Input") == vi.find("Co[@K='Qm']").get("U")
    assert block.find("Co[@K='connected']/In").get("Input") == ref.find("Co[@K='AQ']").get("U")


def test_diagnostics_template_shows_the_virtual_input() -> None:
    from custom_components.loxone_block_builder.program import extract_template

    template = extract_template(VI_XML, "Wallbox")
    (ref,) = template["referenced_objects"]
    assert 'Type="VirtualIn"' in ref["object"] and ref["parent_type"] == "VirtualInCaption"


# Patterns for new virtual inputs, as Loxone Config 17 writes them (made-up IDs).
PATTERNS = VI_XML.replace(
    f'<C Type="VirtualIn" V="179" U="{u(0x70)}" Title="Wallbox_Vc">'.encode(),
    f'''<C Type="VirtualIn" IName="VI2" V="179" U="{u(0x90)}" Title="vi analog" Cl="238,238,238" Nio="2" WF="16400" Analog="true" MaxVal="100">
    <Co K="Q" U="{u(0x91)}"/>
    <Co K="Qm" U="{u(0x92)}"/>
    <IoData Visu="true" Cr="{CAT_ENERGY}" Pr="{ROOM_CARPORT}" St="2"/>
   </C>
   <C Type="VirtualIn" IName="VI1" V="179" U="{u(0x70)}" Title="Wallbox_Vc" Analog="false">'''.encode(),
)
VALUES = [ValueInput("connected", "Vc", analog=False), ValueInput("power", "Cp", analog=True)]


def _run_values(values=VALUES, xml=PATTERNS):
    return generate(
        _archive(xml), control_type="Wallbox", template_uuid=u(0x40),
        template_room=ROOM_CARPORT, template_cat=CAT_ENERGY, name="Wallbox HA",
        room_uuid=ROOM_GARAGE, cat_uuid=CAT_ENERGY, value_inputs=values,
    )


def test_values_mode_adds_block_and_virtual_inputs_only() -> None:
    result = _run_values()
    assert result.ok, result.problems
    assert result.added == [
        "VirtualIn (digital): Wallbox HA Vc", "InputRef: Wallbox HA Vc",
        "VirtualIn (analog): Wallbox HA Cp", "InputRef: Wallbox HA Cp",
        "Wallbox: Wallbox HA",
    ]


def test_values_mode_wiring() -> None:
    result = _run_values()
    _, xml = check_archive("sps_new.zip", result.archive)
    root = ET.fromstring(xml)
    assert max(identities(root).values()) == 1
    objs = {(c.get("Type"), c.get("Title")): c for c in root.iter("C")}
    block = objs[("Wallbox", "Wallbox HA")]
    caption = next(c for c in root.iter("C") if c.get("Type") == "VirtualInCaption")
    for suffix, connector, analog in (("Vc", "connected", "false"), ("Cp", "power", "true")):
        vi = objs[("VirtualIn", f"Wallbox HA {suffix}")]
        ref = objs[("InputRef", f"Wallbox HA {suffix}")]
        assert vi in list(caption) and vi.get("Analog") == analog
        assert vi.find("IoData").get("Visu") == "false"
        assert vi.find("IoData").get("Pr") == ROOM_GARAGE
        assert ref.get("Ref") == vi.get("U")
        assert ref.find("Co[@K='AI']/In").get("Input") == vi.find("Co[@K='Q']").get("U")
        assert ref.find("Co[@K='I']/In").get("Input") == vi.find("Co[@K='Qm']").get("U")
        links = block.findall(f"Co[@K='{connector}']/In")
        assert [link.get("Input") for link in links] == [ref.find("Co[@K='AQ']").get("U")]
        assert int(ref.get("Px2")) < int(block.get("Px"))
    # Short names are new and unique; analog range is wide enough for meter readings.
    inames = [c.get("IName") for c in root.iter("C") if c.get("IName")]
    assert len(inames) == len(set(inames)) == 4
    assert objs[("VirtualIn", "Wallbox HA Cp")].get("MaxVal") == "1000000000"
    # Inputs without a value are not connected (the template's other wires are dropped).
    assert block.find("Co[@K='energy']/In") is None
    # The original keeps its wiring.
    assert objs[("Wallbox", "Wallbox")].find("Co[@K='connected']/In") is not None


def old_format(xml: bytes) -> bytes:
    """The same program in object format 178, which has no built-in blueprint."""
    return xml.replace(b'V="179"', b'V="178"')


def test_values_mode_needs_a_pattern() -> None:
    # Copy fallback (no blueprint for format 178): only a digital virtual input here.
    result = _run_values(xml=old_format(VI_XML))
    assert not result.ok
    assert "No analog virtual input" in result.problems[0]


def test_values_mode_prefers_a_switch_for_digital_values() -> None:
    # A "vi" push button comes first, but the switch-type input is the better pattern.
    xml = PATTERNS.replace(
        f'<C Type="VirtualIn" IName="VI1" V="179" U="{u(0x70)}" Title="Wallbox_Vc" Analog="false">'.encode(),
        f'''<C Type="VirtualIn" IName="VI3" V="179" U="{u(0xA0)}" Title="vi taster" Analog="false">
    <Co K="Q" U="{u(0xA1)}"/>
    <Co K="Qm" U="{u(0xA2)}"/>
    <Display Unit="x"/>
   </C>
   <C Type="VirtualIn" IName="VI1" V="179" U="{u(0x70)}" Title="Wallbox_Vc" Analog="false">
    <Display Type="1" Unit="x"/>'''.encode(),
    )
    result = _run_values(xml=xml)
    assert result.ok, result.problems
    _, out = check_archive("sps_new.zip", result.archive)
    new = next(c for c in ET.fromstring(out).iter("C") if c.get("Title") == "Wallbox HA Vc")
    assert new.find("Display").get("Type") == "1"


def test_values_mode_places_references_in_input_order() -> None:
    # Given out of order (as the dialog lists them): power before connected.
    result = _run_values(values=list(reversed(VALUES)))
    _, xml = check_archive("sps_new.zip", result.archive)
    objs = {(c.get("Type"), c.get("Title")): c for c in ET.fromstring(xml).iter("C")}
    block = objs[("Wallbox", "Wallbox HA")]
    vc, cp = (objs[("InputRef", f"Wallbox HA {s}")] for s in ("Vc", "Cp"))
    order = [co.get("K") for co in block.findall("Co")]
    assert order.index("connected") < order.index("power")
    # One row apart, in input order, level with the first input, with space to the block.
    assert int(cp.get("Py")) - int(vc.get("Py")) == 192
    assert int(vc.get("Py")) == int(block.get("Py")) + 288 + 192 * order.index("connected")
    for ref in (vc, cp):
        assert int(ref.get("Py2")) - int(ref.get("Py")) == 192
        assert int(block.get("Px")) - int(ref.get("Px2")) == 960


def test_new_objects_go_below_everything_on_the_page() -> None:
    result = _run_values()
    _, xml = check_archive("sps_new.zip", result.archive)
    root = ET.fromstring(xml)
    page = next(p for p in root.iter("C") if any(c.get("Title") == "Wallbox HA" for c in p))
    new = [c for c in page if (c.get("Title") or "").startswith("Wallbox HA")]
    old = [c for c in page if c not in new and c.get("Py2")]
    assert new and old
    lowest = max(int(c.get("Py2")) for c in old)
    assert all(int(c.get("Py")) > lowest for c in new)


def test_copy_fallback_for_other_formats() -> None:
    result = _run_values(xml=old_format(PATTERNS))
    assert result.ok, result.problems
    assert "Wallbox: Wallbox HA" in result.added
    assert any("template's page" in w for w in result.warnings)
    assert not any("blueprint" in w for w in result.warnings)


# A program without any Wallbox: the blueprint needs no hand-built block.
NO_WALLBOX = re.sub(rb'<C Type="Wallbox".*?</C>', b"", VI_XML, count=1, flags=re.S)


def test_blueprint_without_any_wallbox() -> None:
    assert b'Type="Wallbox"' not in NO_WALLBOX
    result = generate(
        _archive(NO_WALLBOX), control_type="Wallbox", template_uuid=None,
        template_room=None, template_cat=None, name="Wallbox HA",
        room_uuid=ROOM_CARPORT, cat_uuid=CAT_ENERGY, value_inputs=VALUES,
    )
    assert result.ok, result.problems
    assert any("built-in Wallbox blueprint" in w and "'Carport'" in w for w in result.warnings)
    _, xml = check_archive("sps_new.zip", result.archive)
    root = ET.fromstring(xml)
    assert max(identities(root).values()) == 1  # every ID new and unique
    assert b"0b1e0000-" not in xml  # no blueprint placeholder left
    (block,) = [c for c in root.iter("C") if c.get("Type") == "Wallbox"]
    assert block.get("Title") == "Wallbox HA" and len(block.findall("Co")) == 62
    assert len(block.get("SpStates").split(",")) == 15
    io = block.find("IoData")
    assert io.get("Pr") == ROOM_CARPORT and io.get("Cr") == CAT_ENERGY and io.get("UseInFav") is None
    page = next(c for c in root.iter("C") if c.get("Type") == "Page")
    assert block in list(page)
    others = [c for c in page if c is not block and c.get("Py2") and c.get("Type") != "InputRef"]
    assert all(int(block.get("Py")) > int(c.get("Py2")) for c in others)
    caption = next(c for c in root.iter("C") if c.get("Type") == "VirtualInCaption")
    vc = next(c for c in caption if c.get("Title") == "Wallbox HA Vc")
    cp = next(c for c in caption if c.get("Title") == "Wallbox HA Cp")
    assert vc.find("Display").get("Type") == "1" and vc.get("Analog") == "false"
    assert cp.get("Analog") == "true" and cp.get("MaxVal") == "1000000000"
    refs = {c.get("Title"): c for c in page if c.get("Type") == "InputRef"}
    link = block.find("Co[@K='connected']/In").get("Input")
    assert link == refs["Wallbox HA Vc"].find("Co[@K='AQ']").get("U")
    assert int(refs["Wallbox HA Vc"].get("Px2")) < int(block.get("Px")) and int(refs["Wallbox HA Vc"].get("Px")) >= 0


def test_blueprint_picks_the_page_named_like_the_room() -> None:
    # A second page "Garage" (with one object) before the Carport page.
    xml = VI_XML.replace(
        f'<C Type="Page" V="179" U="{u(4)}" Title="Carport">'.encode(),
        f'<C Type="Page" V="179" U="{u(6)}" Title="Garage">\n   <C Type="Memory" V="179" U="{u(7)}" Title="x" Px="0" Py="0" Px2="96" Py2="96"/>\n  </C>\n  '
        f'<C Type="Page" V="179" U="{u(4)}" Title="Carport">'.encode(),
    )
    result = _run_values(xml=xml)  # room: Garage
    assert result.ok, result.problems
    _, out = check_archive("sps_new.zip", result.archive)
    garage = next(c for c in ET.fromstring(out).iter("C") if c.get("Title") == "Garage" and c.get("Type") == "Page")
    assert any(c.get("Title") == "Wallbox HA" for c in garage)


def test_set_modes_names_slots_and_keeps_manual_mode() -> None:
    from custom_components.loxone_block_builder import blueprints
    from custom_components.loxone_block_builder.generator import GenerateResult, set_modes

    block = blueprints.block("Wallbox")
    result = GenerateResult()
    set_modes(block, ["Home Assistant"], result)
    modes = block.find("Modes").findall("Mode")
    assert [m.get("N") for m in modes] == ["Home Assistant", "", "", "", "", "Fixer Sollwert"]
    assert modes[-1].get("Ix") == "99"
