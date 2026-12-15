"""Offline program generation. The program is made up and mimics the structure."""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile

from custom_components.loxone_block_builder.generator import generate
from custom_components.loxone_block_builder.program import check_archive, decode_loxcc, encode_loxcc

from .test_program import XML, _archive

ROOM_OLD = "aaaaaaaa-0000-0001-ffffffffffffffff"
ROOM_NEW = "bbbbbbbb-0000-0001-ffffffffffffffff"
PROGRAM = XML.replace(
    b'<C Type="Wallbox" V="179" Title="Wallbox" U="00000000-0000-0005-ffffffffffffffff">',
    b'<C Type="Wallbox" V="179" Title="Wallbox" U="00000000-0000-0005-ffffffffffffffff">\n'
    b'        <IoData Pr="' + ROOM_OLD.encode() + b'"/>',
).replace(
    b'<C Type="User" V="179"',
    b'<C Type="Room" Title="Carport" U="' + ROOM_OLD.encode() + b'"/>\n'
    b'    <C Type="Room" Title="Garage" U="' + ROOM_NEW.encode() + b'"/>\n    <C Type="User" V="179"',
)


def _run(**kw):
    args = dict(control_type="Wallbox", template_room=ROOM_OLD, template_cat=None,
                name="Wallbox testing", room_uuid=ROOM_NEW, cat_uuid=None)
    args.update(kw)
    return generate(_archive(PROGRAM), **args)


def test_generate_adds_copies() -> None:
    result = _run()
    assert result.ok, result.problems
    assert result.added == ["Wallbox: Wallbox testing", "VirtualIn: Wallbox testing_Cp"]
    check, xml = check_archive("sps_new.zip", result.archive)
    assert check.ok, check.problems
    root = ET.fromstring(xml)
    new_block = next(c for c in root.iter("C") if c.get("Title") == "Wallbox testing")
    new_vi = next(c for c in root.iter("C") if c.get("Title") == "Wallbox testing_Cp")
    # The copy's input is wired to the copied virtual input, not the original one.
    vi_out = new_vi.find("Co").get("U")
    assert new_block.find("Co/In").get("Input") == vi_out
    assert vi_out != "00000000-0000-0004-ffffffffffffffff"
    # Room swapped on the copy only.
    assert new_block.find("IoData").get("Pr") == ROOM_NEW
    old_block = next(c for c in root.iter("C") if c.get("Title") == "Wallbox")
    assert old_block.find("IoData").get("Pr") == ROOM_OLD
    assert result.checks["no_duplicate_ids"] and result.checks["references_resolve"]


def test_original_text_kept() -> None:
    result = _run()
    xml = decode_loxcc(zipfile.ZipFile(io.BytesIO(result.archive)).read("sps0.LoxCC"))
    # Everything of the original except the Document's stamp is still there verbatim.
    for line in PROGRAM.splitlines():
        if b'Type="Document"' not in line:
            assert line in xml
    assert b'NumO="10"' in xml


def test_unknown_room_is_caught() -> None:
    result = _run(room_uuid="cccccccc-0000-0001-ffffffffffffffff")
    assert not result.ok and result.checks["references_resolve"] is False


def test_refuses_without_template() -> None:
    result = _run(control_type="Nope")
    assert not result.ok and "Build one by hand" in result.problems[0]


def test_refuses_existing_name() -> None:
    result = _run(name="Wallbox_Cp")
    assert not result.ok and "already exists" in result.problems[0]


def test_generate_from_plain_loxcc() -> None:
    """A plain LoxCC program gives the .Loxone file, no package, and says so."""
    result = generate(
        encode_loxcc(PROGRAM), control_type="Wallbox", template_room=ROOM_OLD,
        template_cat=None, name="Wallbox testing", room_uuid=ROOM_NEW, cat_uuid=None,
    )
    assert result.ok, result.problems
    assert result.archive is None and result.project
    assert any("plain LoxCC" in w for w in result.warnings)


def test_template_found_by_id() -> None:
    """The ID from the Loxone app picks the template, even with another type name."""
    program = PROGRAM.replace(b'Type="Wallbox" V="179"', b'Type="WallboxX" V="179"')
    result = generate(
        _archive(program), control_type="Wallbox",
        template_uuid="00000000-0000-0005-ffffffffffffffff", template_room=ROOM_OLD,
        template_cat=None, name="Wallbox testing", room_uuid=ROOM_NEW, cat_uuid=None,
    )
    assert result.ok, result.problems
    assert any("WallboxX" in w for w in result.warnings)
