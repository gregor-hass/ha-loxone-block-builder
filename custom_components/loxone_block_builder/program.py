"""The Miniserver program: download, decode, check and back up. Read-only.

Format knowledge (archive layout, LoxCC header, LZ4 block) follows the
Apache-2.0 licensed smartmacherei Loxone-Integration; see NOTICE.

The program file contains Loxone users and credentials. It is only stored in
Home Assistant's config folder and never logged, exposed in entities or
diagnostics; only the objects needed as block templates are extracted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
from collections import Counter
import xml.etree.ElementTree as ET
import zipfile
import zlib

MAX_SIZE = 64 * 1024 * 1024
LOXCC_MAGIC = 0xAABBCCEE
REQUIRED_MEMBERS = {"LoxAPP3.json", "permissions.bin", "Emergency.LoxCC", "Music.json"}
# Object format (the V attribute every <C> object carries) seen with Loxone Config 17.
# An unknown one is a warning: the file is still made for review in Loxone Config.
KNOWN_FORMATS = ("174", "175", "178", "179")


class ProgramError(Exception):
    """The program archive failed a check."""


def sha256(data: bytes) -> str:
    """Hex SHA-256 of data."""
    return hashlib.sha256(data).hexdigest()


def newest_archive(listing: str) -> str:
    """Name of the newest program in a /dev/fslist/prog listing.

    The Miniserver keeps each saved program as sps_<n>_<timestamp>.zip and often also
    as a plain sps_<n>_<timestamp>.LoxCC. Take the newest timestamp; of that program
    prefer the ZIP (it is the complete package an upload needs), else the LoxCC.
    """
    files = re.findall(r"\b(sps_\d+_(\d+)\.(zip|LoxCC))\s*$", listing, re.M | re.I)
    if not files:
        raise ProgramError("No program file (sps_*.zip or sps_*.LoxCC) on the Miniserver")
    newest = max(stamp for _, stamp, _ in files)
    of_newest = [(name, ext.lower()) for name, stamp, ext in files if stamp == newest]
    return min(of_newest, key=lambda f: (f[1] != "zip", f[0]))[0]


def is_loxcc(raw: bytes) -> bool:
    """True if the bytes are a plain LoxCC file (not a ZIP)."""
    return len(raw) >= 4 and struct.unpack("<I", raw[:4])[0] == LOXCC_MAGIC


def _describe(raw: bytes) -> str:
    """Size and first bytes, to say what a file that is not a program looks like."""
    head = raw[:4].hex(" ") or "nothing"
    return f"{len(raw):,} bytes, starts with {head}"


def decode_loxcc(data: bytes) -> bytes:
    """Check the LoxCC header, LZ4 block, size and CRC; return the XML."""
    if len(data) < 16:
        raise ProgramError("LoxCC header is truncated")
    magic, size, length, crc = struct.unpack("<4I", data[:16])
    if magic != LOXCC_MAGIC or size != len(data) - 16 or not 0 < length <= MAX_SIZE:
        raise ProgramError("LoxCC header is not recognised")
    src, out, i = data[16:], bytearray(), 0
    while i < len(src):
        token = src[i]
        i += 1
        literal = token >> 4
        if literal == 15:
            while True:
                b = src[i]
                i += 1
                literal += b
                if b != 255:
                    break
        if i + literal > len(src) or len(out) + literal > length:
            raise ProgramError("LZ4 literal out of range")
        out += src[i : i + literal]
        i += literal
        if i == len(src):
            break
        offset = int.from_bytes(src[i : i + 2], "little")
        i += 2
        if not 0 < offset <= len(out):
            raise ProgramError("LZ4 offset out of range")
        count = (token & 15) + 4
        if token & 15 == 15:
            while True:
                b = src[i]
                i += 1
                count += b
                if b != 255:
                    break
        if len(out) + count > length:
            raise ProgramError("LZ4 match out of range")
        for _ in range(count):
            out.append(out[-offset])
    if len(out) != length or zlib.crc32(out) & 0xFFFFFFFF != crc:
        raise ProgramError("LoxCC checksum mismatch")
    return bytes(out)


def encode_loxcc(xml: bytes) -> bytes:
    """Wrap XML as a LoxCC file (one LZ4 literal block; the ZIP compresses)."""
    n = len(xml)
    block = bytearray([min(n, 15) << 4])
    if n >= 15:
        rest = n - 15
        while rest >= 255:
            block.append(255)
            rest -= 255
        block.append(rest)
    block += xml
    return struct.pack("<4I", LOXCC_MAGIC, len(block), n, zlib.crc32(xml) & 0xFFFFFFFF) + block


@dataclass
class ProgramCheck:
    """Result of checking a program archive."""

    archive: str
    sha256: str
    size: int
    member: str = ""
    format: str = ""
    config_version: str = ""
    objects: int = 0
    checks: dict[str, bool] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True if every check passed."""
        return not self.problems


def check_archive(name: str, raw: bytes) -> tuple[ProgramCheck, bytes | None]:
    """Run every check we can without Loxone Config. Return (result, xml)."""
    result = ProgramCheck(archive=name, sha256=sha256(raw), size=len(raw))

    def check(label: str, passed: bool, problem: str) -> bool:
        result.checks[label] = passed
        if not passed:
            result.problems.append(problem)
        return passed

    if is_loxcc(raw):
        # A plain program file: no package around it, so only the program checks run.
        result.member = ""
        try:
            xml = decode_loxcc(raw)
            check("loxcc_crc", True, "")
        except ProgramError as err:
            check("loxcc_crc", False, str(err))
            return result, None
        return _check_xml(result, xml, check)
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        if raw.startswith(b"PK"):
            problem = f"{name} is a damaged or incomplete ZIP archive ({_describe(raw)})"
        else:
            problem = f"{name} is neither a ZIP archive nor a LoxCC program ({_describe(raw)})"
        check("zip_valid", False, problem)
        return result, None
    with archive:
        names = archive.namelist()
        members = [n for n in names if re.fullmatch(r"sps\d*\.LoxCC", n, re.I)]
        check("zip_valid", True, "")
        check("zip_crc", archive.testzip() is None, "A file in the archive is damaged")
        check("no_duplicates", len(names) == len(set(names)), "Archive has duplicate entries")
        check("required_files", REQUIRED_MEMBERS <= set(names),
              "Archive is incomplete; save the project with Loxone Config first")
        if not check("one_program", len(members) == 1,
                     f"Expected one program file, found {len(members)}"):
            return result, None
        result.member = members[0]
        try:
            xml = decode_loxcc(archive.read(members[0]))
            check("loxcc_crc", True, "")
        except ProgramError as err:
            check("loxcc_crc", False, str(err))
            return result, None
        try:
            json.loads(archive.read("LoxAPP3.json"))
            check("structure_json", True, "")
        except (KeyError, ValueError):
            check("structure_json", False, "LoxAPP3.json in the archive is not valid JSON")
    return _check_xml(result, xml, check)


def _check_xml(result: ProgramCheck, xml: bytes, check) -> tuple[ProgramCheck, bytes | None]:
    """Checks on the program XML itself."""
    try:
        root = ET.fromstring(xml)
        check("xml_wellformed", True, "")
    except ET.ParseError as err:
        check("xml_wellformed", False, f"Program XML is not well-formed: {err}")
        return result, xml
    document = next((c for c in root.iter("C") if c.get("Type") == "Document"), None)
    check("document", document is not None, "Program has no Document object")
    if document is not None:
        result.config_version = document.get("V", "")
    # Every object carries the format as V; the Document carries the Config version.
    formats = Counter(
        c.get("V") for c in root.iter("C") if c.get("V") and c.get("Type") != "Document"
    )
    result.format = formats.most_common(1)[0][0] if formats else ""
    result.checks["format_known"] = result.format in KNOWN_FORMATS
    if result.format not in KNOWN_FORMATS:
        result.warnings.append(
            f"Program format {result.format or '?'} has not been tested with this tool yet. "
            "Check the generated file carefully in Loxone Config."
        )
    result.objects = sum(1 for _ in root.iter("C"))
    return result, xml


def backup(folder: Path, name: str, raw: bytes, xml: bytes) -> dict[str, str]:
    """Save the archive and an openable .Loxone project, then read both back."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = folder / f"{stamp}_{Path(name).stem}"
    original = base.with_suffix(".LoxCC" if is_loxcc(raw) else ".zip")
    files = {
        original: raw,
        base.with_suffix(".Loxone"): b"\xef\xbb\xbf" + xml.removeprefix(b"\xef\xbb\xbf"),
    }
    meta = {
        "source": name,
        "sha256": sha256(raw),
        "bytes": len(raw),
        "created": dt.datetime.now(dt.timezone.utc).isoformat(),
        "note": "Contains Loxone credentials. Do not share. Restore: open the .Loxone "
        "file in Loxone Config and use Save in Miniserver.",
    }
    files[base.with_suffix(".json")] = json.dumps(meta, indent=2).encode()
    for path, data in files.items():
        with path.open("xb") as handle:
            os.chmod(path, 0o600)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if path.read_bytes() != data:
            raise ProgramError(f"Backup read-back failed for {path.name}")
    return {"zip": str(original), "project": str(base.with_suffix(".Loxone")),
            "sha256": meta["sha256"]}


def _links(obj: ET.Element) -> tuple[set[str], set[str]]:
    """(output connector IDs, IDs its inputs read from) of one object's own connectors."""
    outs, ins = set(), set()
    for co in obj.findall("Co"):
        if co.get("U"):
            outs.add(co.get("U"))
        ins.update(i.get("Input") for i in co.findall("In") if i.get("Input"))
    return outs, ins


def wired_objects(root: ET.Element, block: ET.Element) -> list[ET.Element]:
    """Objects joined to the block by a connector link, in either direction.

    A wire is an <In Input="..."> inside one object's <Co> that names another object's
    <Co>. A reference to a room, category or page (an object attribute, or an object
    inside a list such as the room list) is not a wire.
    """
    block_outs, block_ins = _links(block)
    wired = []
    for c in root.iter("C"):
        if c is block:
            continue
        outs, ins = _links(c)
        if outs & block_ins or ins & block_outs:
            wired.append(c)
    return wired


def referenced_objects(root: ET.Element, objects: list[ET.Element]) -> list[ET.Element]:
    """Objects that input references among `objects` point to (their Ref attribute)."""
    by_id = {c.get("U"): c for c in root.iter("C") if c.get("U")}
    found = []
    for obj in objects:
        target = by_id.get(obj.get("Ref") or "")
        if target is not None and target not in found and target not in objects:
            found.append(target)
    return found


# Attribute names that may hold secrets; dropped from any extracted template.
_SECRET_ATTRS = re.compile(r"(pass|pwd|secret|token|key|auth|user|login|cred)", re.I)


def _clean(element: ET.Element) -> ET.Element:
    copy = ET.fromstring(ET.tostring(element))
    for el in copy.iter():
        for attr in list(el.attrib):
            if _SECRET_ATTRS.search(attr):
                el.attrib[attr] = "<removed>"
    return copy


def extract_template(xml: bytes, control_type: str, title: str | None = None) -> dict:
    """Extract one block of a type and the objects wired to it, without secrets.

    Used to learn how Loxone Config stores a hand-built block.
    """
    root = ET.fromstring(xml)
    parents = {child: parent for parent in root.iter() for child in parent}
    blocks = [c for c in root.iter("C") if c.get("Type") == control_type
              and (title is None or c.get("Title") == title)]
    if not blocks:
        # Fall back to any object whose type or title mentions the block.
        blocks = [c for c in root.iter("C") if control_type.lower() in (c.get("Type") or "").lower()]
    if not blocks:
        return {"found": False, "types_seen": sorted({c.get("Type") for c in root.iter("C")})[:300]}
    block = blocks[0]
    wired = wired_objects(root, block)
    page = parents.get(block)
    return {
        "found": True,
        "count_of_type": len(blocks),
        "block": ET.tostring(_clean(block), encoding="unicode"),
        "parent_tag": page.tag if page is not None else None,
        "parent_attrs": dict(_clean(page).attrib) if page is not None else None,
        "wired_objects": [ET.tostring(_clean(c), encoding="unicode") for c in wired[:20]],
        # What input references point to (a virtual input in the Periphery tree), with
        # the list it lives in (its parent's type and attributes, no children).
        "referenced_objects": [
            {
                "object": ET.tostring(_clean(r), encoding="unicode"),
                "parent_type": (parents.get(r).get("Type") if parents.get(r) is not None else None),
                "parent_attrs": (dict(_clean(parents.get(r)).attrib)
                                 if parents.get(r) is not None else None),
            }
            for r in referenced_objects(root, wired)[:20]
        ],
        # Every virtual input, as patterns for new ones (no secrets in them, but cleaned).
        "virtual_inputs": [
            ET.tostring(_clean(c), encoding="unicode")
            for c in root.iter("C") if c.get("Type") == "VirtualIn"
        ][:30],
    }
