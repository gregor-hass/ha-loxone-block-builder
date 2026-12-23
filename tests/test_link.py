"""Link an existing block (built in Loxone Config) to Home Assistant values."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from custom_components.loxone_block_builder.generator import (
    ValueInput,
    _span,
    find_blocks,
    link,
    link_block,
)
from custom_components.loxone_block_builder.program import ProgramError, check_archive

from .test_generator_real_shape import PATTERNS, VALUES, u
from .test_program import _archive

BLOCK = u(0x40)


def _full_program() -> bytes:
    """PATTERNS with a complete Wallbox block (all inputs and modes), as Config builds it."""
    import re as _re

    from custom_components.loxone_block_builder import blueprints

    block = blueprints.block("Wallbox")
    block.set("U", BLOCK)
    block.set("Title", "Wallbox")
    for attr, value in (("Px", "9504"), ("Py", "3552"), ("Px2", "12192"), ("Py2", "5592")):
        block.set(attr, value)
    for i, co in enumerate(block.findall("Co")):
        co.set("U", f"bbbbbbbb-0000-{i:04x}-ffffffffffffffff")
    block.tail = None
    return _re.sub(rb'<C Type="Wallbox".*?</C>', ET.tostring(block, encoding="utf-8"), PATTERNS,
                   count=1, flags=_re.S)


FULL = _full_program()


def _block(xml: bytes) -> ET.Element:
    return next(c for c in ET.fromstring(xml).iter("C") if c.get("U") == BLOCK)


def test_find_blocks() -> None:
    assert find_blocks(PATTERNS, "Wallbox") == [{"uuid": BLOCK, "name": "Wallbox"}]


def test_link_feeds_chosen_inputs_and_reports_disconnected() -> None:
    new_xml, result = link_block(PATTERNS, block_uuid=BLOCK, program_type="Wallbox", value_inputs=VALUES)
    assert result.added == [
        "VirtualIn (digital): Wallbox Vc", "InputRef: Wallbox Vc",
        "VirtualIn (analog): Wallbox Cp", "InputRef: Wallbox Cp",
    ]
    assert result.disconnected == [
        "Vc (input connected): was fed by Wallbox_Vc",
        "Cp (input power): was fed by Wallbox_Cp",
    ]
    root = ET.fromstring(new_xml)
    refs = {c.get("Title"): c for c in root.iter("C") if c.get("Type") == "InputRef"}
    block = _block(new_xml)
    for key, title in (("connected", "Wallbox Vc"), ("power", "Wallbox Cp")):
        feeds = [i.get("Input") for i in block.find(f"Co[@K='{key}']").findall("In")]
        assert feeds == [refs[title].find("Co[@K='AQ']").get("U")]
    # Untouched inputs and the rest of the block stay as they were.
    old = _block(PATTERNS)
    for key in ("allow", "energy", "active", "stateOfCharge", "outPower"):
        assert ET.tostring(block.find(f"Co[@K='{key}']")) == ET.tostring(old.find(f"Co[@K='{key}']"))
    assert block.attrib == old.attrib
    # Every other object (without nested objects) is still there, byte for byte.
    for obj in ET.fromstring(PATTERNS).iter("C"):
        if obj.get("U") and obj.get("U") != BLOCK and obj.find("C") is None and obj.get("Type") != "Document":
            a, b = _span(PATTERNS, obj.get("U"))
            assert PATTERNS[a:b] in new_xml, obj.get("Title")


def test_linking_again_changes_nothing() -> None:
    once, _ = link_block(PATTERNS, block_uuid=BLOCK, program_type="Wallbox", value_inputs=VALUES)
    again, result = link_block(once, block_uuid=BLOCK, program_type="Wallbox", value_inputs=VALUES)
    assert again == once and not result.added and not result.disconnected
    assert "already linked" in " ".join(result.warnings)
    # A new input later only adds what is missing.
    more, result = link_block(
        once, block_uuid=BLOCK, program_type="Wallbox",
        value_inputs=[*VALUES, ValueInput("energy", "Mr", analog=True)],
    )
    assert result.added == ["VirtualIn (analog): Wallbox Mr", "InputRef: Wallbox Mr"]
    assert not result.disconnected


def test_link_full_run_packages_and_checks() -> None:
    result = link(_archive(PATTERNS), block_uuid=BLOCK, program_type="Wallbox", value_inputs=VALUES)
    assert result.ok, result.problems
    assert result.checks["nothing_removed"] and result.checks["round_trip"]
    check, xml = check_archive("sps_new.zip", result.archive)
    assert check.ok and b"Wallbox Cp" in xml
    # Nothing to change: no package to upload.
    again = link(result.archive, block_uuid=BLOCK, program_type="Wallbox", value_inputs=VALUES)
    assert again.ok and again.archive is None and again.checks == {"nothing_to_change": True}


def test_missing_block_is_explained() -> None:
    with pytest.raises(ProgramError, match="Build it in Loxone Config"):
        link_block(PATTERNS, block_uuid=u(0x999), program_type="Wallbox", value_inputs=VALUES)


def test_block_text_differs_only_in_the_linked_inputs() -> None:
    import difflib

    new_xml, _ = link_block(PATTERNS, block_uuid=BLOCK, program_type="Wallbox", value_inputs=VALUES)
    a, b = _span(PATTERNS, BLOCK)
    c, d = _span(new_xml, BLOCK)
    norm = lambda t: t.decode().replace(" />", "/>").splitlines()  # noqa: E731 - both forms are XML
    old_lines, new_lines = norm(PATTERNS[a:b]), norm(new_xml[c:d])
    changed = [l for l in difflib.ndiff(old_lines, new_lines) if l[:1] in "+-"]
    assert all("connected" in l or "power" in l for l in changed), changed
    assert len(changed) == 4


def test_link_with_home_assistant_modes() -> None:
    from custom_components.loxone_block_builder.blocks import HA_LIMIT, HA_SELECT

    values = [ValueInput(HA_LIMIT.connector, HA_LIMIT.loxone, True), ValueInput(HA_SELECT.connector, HA_SELECT.loxone, False)]
    new_xml, result = link_block(FULL, block_uuid=BLOCK, program_type="Wallbox", value_inputs=values, modes=["Home Assistant"])
    assert result.added == [
        "VirtualIn (analog): Wallbox Limit", "InputRef: Wallbox Limit",
        "VirtualIn (digital): Wallbox HA mode", "InputRef: Wallbox HA mode",
    ]
    names = [m.get("N") for m in _block(new_xml).iter("Mode")]
    assert names[0] == "Home Assistant" and names[1:5] == ["", "", "", ""]


def test_plain_loxcc_gives_the_project_but_no_package() -> None:
    from custom_components.loxone_block_builder.program import encode_loxcc

    result = link(encode_loxcc(PATTERNS), block_uuid=BLOCK, program_type="Wallbox", value_inputs=VALUES)
    assert result.ok and result.archive is None and b"Wallbox Cp" in result.project
    assert any("plain LoxCC" in w for w in result.warnings)
