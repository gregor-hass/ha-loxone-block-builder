"""Program archive checks, LoxCC round trip, backup and template extraction.

The program below is made up; it only mimics the structure.
"""

from __future__ import annotations

import io
import zipfile

import pytest

from custom_components.loxone_block_builder.program import (
    backup,
    check_archive,
    decode_loxcc,
    encode_loxcc,
    extract_template,
    newest_archive,
    ProgramError,
)

XML = b"""<?xml version="1.0" encoding="utf-8"?>
<C Type="LoxLIVE" V="179" Title="Test">
  <C Type="Document" V="17030000" Date="2026-01-01 00:00:00" DateS="1" NumO="5" U="00000000-0000-0001-ffffffffffffffff">
    <C Type="Page" V="179" Title="Carport" U="00000000-0000-0002-ffffffffffffffff">
      <C Type="VirtualIn" V="179" Title="Wallbox_Cp" U="00000000-0000-0003-ffffffffffffffff">
        <Co K="AQ" U="00000000-0000-0004-ffffffffffffffff"/>
      </C>
      <C Type="Wallbox2" V="179" Title="Wallbox" U="00000000-0000-0005-ffffffffffffffff">
        <Co K="Cp" U="00000000-0000-0006-ffffffffffffffff">
          <In Input="00000000-0000-0004-ffffffffffffffff"/>
        </Co>
      </C>
    </C>
    <C Type="User" V="179" Title="admin" Password="hunter2" U="00000000-0000-0007-ffffffffffffffff"/>
  </C>
</C>"""


def _archive(xml: bytes = XML, members: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("sps0.LoxCC", encode_loxcc(xml))
        for name in ("permissions.bin", "Emergency.LoxCC"):
            zf.writestr(name, b"x")
        zf.writestr("Music.json", b"{}")
        zf.writestr("LoxAPP3.json", b'{"lastModified": "2026-01-01 00:00:00"}')
        for name, data in (members or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_loxcc_round_trip() -> None:
    assert decode_loxcc(encode_loxcc(XML)) == XML


def test_newest_archive() -> None:
    listing = "- 100 Jan 01 sps_101_20260101120000.zip\n- 100 Jan 02 sps_102_20260102120000.zip\n"
    assert newest_archive(listing) == "sps_102_20260102120000.zip"


def test_newest_archive_prefers_zip_of_newest() -> None:
    both = "sps_9_20260102120000.LoxCC\nsps_9_20260102120000.zip\nsps_8_20260101120000.zip\n"
    assert newest_archive(both) == "sps_9_20260102120000.zip"
    # Newest only as LoxCC: take it rather than an older program.
    only = "sps_8_20260101120000.zip\nsps_9_20260102120000.LoxCC\n"
    assert newest_archive(only) == "sps_9_20260102120000.LoxCC"
    with pytest.raises(ProgramError):
        newest_archive("sps_new.zip\n")


def test_plain_loxcc_is_checked() -> None:
    result, xml = check_archive("sps_1.LoxCC", encode_loxcc(XML))
    assert result.ok, result.problems
    assert xml == XML and "zip_valid" not in result.checks


def test_not_a_program_says_what_it_got() -> None:
    result, xml = check_archive("sps_1.zip", b"<html>")
    assert xml is None and "neither a ZIP archive nor a LoxCC program" in result.problems[0]


def test_check_passes() -> None:
    result, xml = check_archive("sps_1.zip", _archive())
    assert result.ok, result.problems
    assert result.format == "179" and result.objects == 6 and xml == XML


def test_check_finds_problems() -> None:
    bad = bytearray(encode_loxcc(XML))
    bad[-5] ^= 0xFF  # flip a byte: CRC must fail
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("sps0.LoxCC", bytes(bad))
    result, xml = check_archive("sps_1.zip", buf.getvalue())
    assert not result.ok and xml is None
    assert result.checks["required_files"] is False and result.checks["loxcc_crc"] is False

    result, _ = check_archive("sps_1.zip", _archive(XML.replace(b'V="179"', b'V="1"')))
    assert result.checks["format_known"] is False

    result, _ = check_archive("x.zip", b"not a zip")
    assert result.checks == {"zip_valid": False}


def test_backup(tmp_path) -> None:
    raw = _archive()
    files = backup(tmp_path, "sps_1.zip", raw, XML)
    assert (tmp_path / files["zip"]).read_bytes() == raw
    assert (tmp_path / files["project"]).read_bytes().startswith(b"\xef\xbb\xbf<?xml")


def test_template_has_no_secrets() -> None:
    template = extract_template(XML, "Wallbox2")
    assert template["found"]
    assert 'Title="Wallbox"' in template["block"]
    assert len(template["wired_objects"]) == 1 and "Wallbox_Cp" in template["wired_objects"][0]
    assert "hunter2" not in str(template)


def test_cut_zip_is_called_incomplete() -> None:
    result, _ = check_archive("sps_1.zip", _archive()[:100])
    assert "damaged or incomplete ZIP" in result.problems[0]


def test_unknown_format_is_a_warning() -> None:
    result, xml = check_archive("sps_1.LoxCC", encode_loxcc(XML.replace(b'V="179"', b'V="999"')))
    assert result.ok and xml is not None
    assert result.format == "999" and result.config_version == "17030000"
    assert "999 has not been tested" in result.warnings[0]
