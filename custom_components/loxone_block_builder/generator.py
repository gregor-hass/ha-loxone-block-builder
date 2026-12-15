"""Generate a changed program: add a block by copying a hand-built one. Offline.

Approach: the program already contains a block of the same type that was built in
Loxone Config (the template). We copy that block and the objects wired to it
(its virtual inputs), give every copied object a new UUID, rename them, move them
to the draft's room and category, and re-stamp the Document. Nothing here talks to
the Miniserver.
"""

from __future__ import annotations

from collections import Counter
import copy
import datetime as dt
import io
import json
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field

from .program import (
    ProgramError,
    check_archive,
    decode_loxcc,
    encode_loxcc,
    is_loxcc,
    referenced_objects,
    wired_objects,
)

UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{16}$")


def new_uuid() -> str:
    """A UUID in Loxone's 8-4-4-16 format."""
    h = uuid.uuid4().hex
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:32]}"


@dataclass
class GenerateResult:
    """What the generator did and what its checks found."""

    added: list[str] = field(default_factory=list)  # titles of added objects
    checks: dict[str, bool] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    archive: bytes | None = None  # the changed program archive (sps_new.zip)
    project: bytes | None = None  # the changed project for Loxone Config (.Loxone)

    @property
    def ok(self) -> bool:
        """True if every check passed."""
        return not self.problems and self.project is not None


def identities(root: ET.Element) -> Counter:
    """How often each ID occurs: objects and connectors (U) and status values (SpStates)."""
    ids = Counter()
    for el in root.iter():
        if (u := el.get("U")) and UUID_RE.match(u):
            ids[u.lower()] += 1
        for state in (el.get("SpStates") or "").split(","):
            if UUID_RE.match(state):
                ids[state.lower()] += 1
    return ids


def _wired(root: ET.Element, block: ET.Element) -> list[ET.Element]:
    return wired_objects(root, block)


def _below(objects: list[ET.Element]) -> int:
    """How far to move copies down so they sit just below the originals' area."""
    tops, bottoms = [], []
    for obj in objects:
        try:
            tops.append(int(obj.get("Py", "")))
            bottoms.append(int(obj.get("Py2", "")))
        except ValueError:
            continue
    if not tops:
        return 0
    return max(bottoms) - min(tops) + 480  # 480 = some space between the groups


_TAG = re.compile(rb"<(/?)C\b[^>]*?(/?)>", re.S)


def _span(text: bytes, object_uuid: str) -> tuple[int, int]:
    """Byte range of the <C ...>...</C> element with this U, found in the raw text."""
    marker = re.search(rb'<C\b[^>]*\bU="' + re.escape(object_uuid.encode()) + rb'"[^>]*>', text)
    if marker is None:
        raise ProgramError(f"Object {object_uuid} not found in program text")
    if marker.group().endswith(b"/>"):
        return marker.start(), marker.end()
    depth = 0
    for tag in _TAG.finditer(text, marker.start()):
        closing, self_closing = tag.group(1), tag.group(2)
        if closing:
            depth -= 1
        elif not self_closing:
            depth += 1
        if depth == 0:
            return marker.start(), tag.end()
    raise ProgramError(f"Object {object_uuid} is not closed in program text")


def _stamp(text: bytes) -> bytes:
    """Refresh Date, DateS and NumO on the Document's start tag only."""
    match = re.search(rb'<C\b[^>]*\bType="Document"[^>]*>', text)
    if match is None:
        raise ProgramError("Program has no Document object")
    tag = match.group()
    now = dt.datetime.now().replace(microsecond=0)
    seconds = int((dt.datetime.now(dt.timezone.utc) - dt.datetime(2009, 1, 1, tzinfo=dt.timezone.utc)).total_seconds())
    objects = len(re.findall(rb"<C\b", text))
    for key, value in ((b"Date", now.strftime("%Y-%m-%d %H:%M:%S")), (b"DateS", str(seconds)), (b"NumO", str(objects))):
        tag = re.sub(rb"\b" + key + rb'="[^"]*"', key + b'="' + value.encode() + b'"', tag, count=1)
    return text[: match.start()] + tag + text[match.end() :]


def add_block(
    xml: bytes,
    *,
    control_type: str,
    template_uuid: str | None = None,
    template_room: str | None,
    template_cat: str | None,
    name: str,
    room_uuid: str | None,
    cat_uuid: str | None,
) -> tuple[bytes, GenerateResult]:
    """Return new program XML with a copy of the template block added."""
    result = GenerateResult()
    root = ET.fromstring(xml)
    # The block the Loxone app shows has the same ID in the program; use it if present.
    by_id = [c for c in root.iter("C") if template_uuid and c.get("U") == template_uuid]
    templates = by_id or [c for c in root.iter("C") if c.get("Type") == control_type]
    if not templates:
        raise ProgramError(
            f"No {control_type} block in the program to copy. Build one by hand in Loxone "
            "Config first; it is used as the template."
        )
    template = templates[0]
    if by_id and template.get("Type") != control_type:
        result.warnings.append(
            f"The template found by its ID is of type {template.get('Type')}, "
            f"expected {control_type}."
        )
    if any(c.get("Title") == name for c in root.iter("C")):
        raise ProgramError(f"An object named {name!r} already exists in the program")
    template_title = template.get("Title") or ""
    wired = _wired(root, template)
    # An input reference on the page points to a virtual input in the Periphery tree;
    # the copy gets its own virtual input, so the two blocks do not share a value.
    originals = [template, *wired, *referenced_objects(root, wired)]

    # One new UUID per UUID owned by a copied object; the same mapping is applied to
    # every reference inside the copies, so the copies are wired to each other.
    mapping: dict[str, str] = {}
    for original in originals:
        for el in original.iter():
            u = el.get("U")
            if u and UUID_RE.match(u):
                mapping.setdefault(u, new_uuid())
            # The IDs of a block's status values (shown in the app) belong to it too.
            for state in (el.get("SpStates") or "").split(","):
                if UUID_RE.match(state):
                    mapping.setdefault(state, new_uuid())
    offset = _below(originals)
    swap = {}
    if template_room and room_uuid:
        swap[template_room] = room_uuid
    if template_cat and cat_uuid:
        swap[template_cat] = cat_uuid

    insertions: list[tuple[int, bytes]] = []
    for original in originals:
        clone = copy.deepcopy(original)
        for el in clone.iter():
            for attr, value in list(el.attrib.items()):
                if value in mapping:
                    el.set(attr, mapping[value])
                elif value in swap:
                    el.set(attr, swap[value])
                elif "," in value:
                    parts = value.split(",")
                    if any(part in mapping for part in parts):
                        el.set(attr, ",".join(mapping.get(part, part) for part in parts))
        for attr in ("Py", "Py2"):
            if (value := clone.get(attr)) and value.lstrip("-").isdigit():
                clone.set(attr, str(int(value) + offset))
        title = clone.get("Title") or ""
        if original is template:
            clone.set("Title", name)
        elif template_title and template_title in title:
            clone.set("Title", title.replace(template_title, name, 1))
        else:
            clone.set("Title", f"{name} {title}".strip())
        clone.tail = None
        _, end_pos = _span(xml, original.get("U"))
        insertions.append((end_pos, b"\n" + ET.tostring(clone, encoding="utf-8", xml_declaration=False)))
        result.added.append(f"{clone.get('Type')}: {clone.get('Title')}")

    if offset:
        result.warnings.append(
            "The copies are placed below the original block on the same page in Loxone "
            "Config; move them where you want them."
        )
    if template_room and not room_uuid:
        result.warnings.append("The room is new; the copy keeps the template's room for now.")
    # Insert from the end so earlier positions stay valid; the rest stays byte for byte.
    new_xml = xml
    for pos, fragment in sorted(insertions, key=lambda i: i[0], reverse=True):
        new_xml = new_xml[:pos] + fragment + new_xml[pos:]
    new_xml = _stamp(new_xml)
    return new_xml, result


def verify_xml(original: bytes, changed: bytes, result: GenerateResult) -> None:
    """Checks on the changed XML that need no Loxone Config."""

    def check(label: str, passed: bool, problem: str) -> None:
        result.checks[label] = passed
        if not passed:
            result.problems.append(problem)

    try:
        new_root = ET.fromstring(changed)
        check("xml_wellformed", True, "")
    except ET.ParseError as err:
        check("xml_wellformed", False, f"Changed XML is not well-formed: {err}")
        return
    old_root = ET.fromstring(original)
    before, after = identities(old_root), identities(new_root)
    duplicated = [u for u, n in after.items() if n > max(1, before[u])]
    check("no_duplicate_ids", not duplicated, f"{len(duplicated)} IDs occur more than once")
    old_c = sum(1 for _ in old_root.iter("C"))
    new_c = sum(1 for _ in new_root.iter("C"))
    check("objects_added", new_c > old_c, "No objects were added")
    # Every UUID referenced by an attribute other than U must exist as a U somewhere,
    # unless it was already unresolved in the original (room/category ids etc. live
    # in other files).
    def unresolved(root: ET.Element) -> set[str]:
        owned = {el.get("U").lower() for el in root.iter() if el.get("U")} | set(identities(root))
        return {
            v.lower() for el in root.iter() for k, v in el.attrib.items()
            if k != "U" and UUID_RE.match(v) and v.lower() not in owned
        }
    new_dangling = unresolved(new_root) - unresolved(old_root)
    check("references_resolve", not new_dangling,
          f"{len(new_dangling)} new references point to objects that do not exist")


def build_archive(original_raw: bytes, member: str, new_xml: bytes) -> bytes:
    """Repack the archive with the changed program; stamp LoxAPP3.json lastModified."""
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(original_raw)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == member:
                data = encode_loxcc(new_xml)
            elif info.filename == "LoxAPP3.json":
                data, count = re.subn(rb'("lastModified"\s*:\s*")[^"]*"', lambda m: m.group(1) + now.encode() + b'"', data, count=1)
                json.loads(data)
            dst.writestr(info, data)
    return out.getvalue()


def generate(
    raw: bytes,
    *,
    control_type: str,
    template_uuid: str | None = None,
    template_room: str | None,
    template_cat: str | None,
    name: str,
    room_uuid: str | None,
    cat_uuid: str | None,
) -> GenerateResult:
    """Full offline run: check original, add block, verify, repack, re-check."""
    original_check, xml = check_archive("original", raw)
    if xml is None or not original_check.ok:
        result = GenerateResult(problems=["Original program: " + p for p in original_check.problems])
        return result
    try:
        new_xml, result = add_block(
            xml, control_type=control_type, template_uuid=template_uuid, template_room=template_room,
            template_cat=template_cat, name=name, room_uuid=room_uuid, cat_uuid=cat_uuid,
        )
    except ProgramError as err:
        return GenerateResult(problems=[str(err)])
    result.warnings = original_check.warnings + result.warnings
    verify_xml(xml, new_xml, result)
    if result.problems:
        return result
    if is_loxcc(raw):
        result.warnings.append(
            "The newest program on the Miniserver is a plain LoxCC file without its ZIP "
            "package, so only the .Loxone file is made (an upload will need the ZIP)."
        )
        archive = None
        final_xml = decode_loxcc(encode_loxcc(new_xml))
    else:
        archive = build_archive(raw, original_check.member, new_xml)
        final_check, final_xml = check_archive("sps_new.zip", archive)
        for label, ok in final_check.checks.items():
            result.checks[f"archive_{label}"] = ok
        result.problems += ["Changed archive: " + p for p in final_check.problems]
    if final_xml != new_xml or decode_loxcc(encode_loxcc(new_xml)) != new_xml:
        result.checks["round_trip"] = False
        result.problems.append("Changed program does not read back identically")
    else:
        result.checks["round_trip"] = True
    if not result.problems:
        result.archive = archive
        result.project = b"\xef\xbb\xbf" + new_xml
    return result
