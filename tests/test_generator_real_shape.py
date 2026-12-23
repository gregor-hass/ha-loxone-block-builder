"""Generator on a program shaped like a real Loxone Config 17 program.

Made-up IDs; the layout follows a real program: the block's inputs read the outputs
of virtual inputs through <Co><In Input=.../></Co>, rooms and categories live in
PlaceCaption/CategoryCaption lists, blocks carry SpStates and page positions.
"""

from __future__ import annotations


from custom_components.loxone_block_builder.generator import ValueInput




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


# A program without any Wallbox: the blueprint needs no hand-built block.


def test_set_modes_names_slots_and_keeps_manual_mode() -> None:
    from custom_components.loxone_block_builder import blueprints
    from custom_components.loxone_block_builder.generator import GenerateResult, set_modes

    block = blueprints.block("Wallbox")
    result = GenerateResult()
    set_modes(block, ["Home Assistant"], result)
    modes = block.find("Modes").findall("Mode")
    assert [m.get("N") for m in modes] == ["Home Assistant", "", "", "", "", "Fixer Sollwert"]
    assert modes[-1].get("Ix") == "99"
