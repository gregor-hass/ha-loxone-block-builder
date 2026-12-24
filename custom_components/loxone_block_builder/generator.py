"""Change a program offline: feed an existing block from Home Assistant.

The block is built in Loxone Config. link() feeds its chosen inputs from virtual inputs
("<block> <suffix>", one per input, with an input reference on the block's page),
disconnecting whatever fed those inputs before, and can name its charging modes.
Nothing else in the program changes; the Document is re-stamped. Nothing here talks to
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

from . import blueprints
from .program import (
    ProgramError,
    check_archive,
    decode_loxcc,
    encode_loxcc,
    is_loxcc,
)

UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{16}$")


@dataclass(frozen=True)
class ValueInput:
    """A block input fed by a new virtual input (a value from Home Assistant)."""

    connector: str  # the block's input connector (Co K), e.g. "power"
    suffix: str  # name suffix of the virtual input, e.g. "Cp"
    analog: bool  # analog value (kW, kWh, %) or digital (on/off)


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
    disconnected: list[str] = field(default_factory=list)  # inputs whose old wiring was removed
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


def _page_of(root: ET.Element, obj: ET.Element) -> ET.Element | None:
    """The element that holds obj (its page in Loxone Config), if any."""
    return next((parent for parent in root.iter() if obj in list(parent)), None)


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


# Page layout in Loxone Config units, as measured on hand-placed blocks (grid = 96).
ROW_HEIGHT = 192  # one connector row; an input reference is one row high
HEADER_HEIGHT = 288  # from a block's top edge to its first input row
REF_GAP = 960  # free space between an input reference and the block it feeds


def _vi_pattern(root: ET.Element, analog: bool) -> ET.Element | None:
    """A virtual input of the right kind to model new ones on.

    Digital values are on/off states, so a switch (Display Type 1) is preferred over
    push buttons and left/right or up/down inputs; then "vi ..." names; then program order.
    """
    found = [c for c in root.iter("C") if c.get("Type") == "VirtualIn"
             and (c.get("Analog") == "true") == analog]

    def rank(c: ET.Element) -> tuple[bool, bool]:
        display = c.find("Display")
        switch = display is not None and display.get("Type") == "1"
        named = (c.get("Title") or "").lower().startswith("vi ")
        return (not analog and not switch, not named)

    found.sort(key=rank)
    return found[0] if found else None


def object_format(root: ET.Element) -> str | None:
    """The program's object format: the most common V of its objects (not the Document)."""
    versions = Counter(c.get("V") for c in root.iter("C") if c.get("Type") != "Document" and c.get("V"))
    return versions.most_common(1)[0][0] if versions else None


def _inner_end(xml: bytes, object_uuid: str) -> int:
    """Text position just before an object's closing tag (to add a last child)."""
    start, end = _span(xml, object_uuid)
    if not xml[start:end].endswith(b"</C>"):
        raise ProgramError(f"Object {object_uuid} has no children to add to")
    return end - len(b"</C>")


def set_modes(block: ET.Element, names: list[str], result: GenerateResult) -> None:
    """Name the block's modes 1 to 5 (the Mode elements in order); the rest get no name.

    Mode 99 (the block's manual mode, marked Ix="99") is left as it is.
    """
    container = block.find("Modes")
    slots = [m for m in container.iter("Mode") if m.get("Ix") != "99"] if container is not None else []
    if len(slots) < len(names):
        raise ProgramError(f"The block has {len(slots)} modes; {len(names)} names were given")
    for slot, name in zip(slots, [*names, *[""] * (len(slots) - len(names))]):
        slot.set("N", name)
    shown = ", ".join(f"{i}: {n}" for i, n in enumerate(names, 1))
    result.warnings.append(f"Charging modes set: {shown}.")


def verify_xml(
    original: bytes, changed: bytes, result: GenerateResult, require_added: bool = True
) -> None:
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
    if require_added:
        check("objects_added", new_c > old_c, "No objects were added")
    missing = set(before) - set(after)
    check("nothing_removed", not missing, f"{len(missing)} objects of the program are missing")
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


def _package(raw: bytes, original_check, new_xml: bytes, result: GenerateResult) -> GenerateResult:
    """Repack the changed program like the original and check it reads back identically."""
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


# ---- link an existing block (built in Loxone Config) -------------------------


def _create_vi(
    root: ET.Element, xml: bytes, caption_end: int | None, analog: bool, title: str,
    number: int, room: str | None = None, cat: str | None = None,
) -> tuple[ET.Element, int]:
    """A new virtual input and the text position to insert it at.

    With caption_end (a known object format) it is made from the blueprint and goes to
    the end of the Virtual Inputs list; else it is copied from an existing virtual input
    of the same kind and placed after it. Never on a page.
    """
    kind = "analog" if analog else "digital"
    if caption_end is not None:
        pattern, position = blueprints.virtual_input(analog), caption_end
    else:
        pattern = _vi_pattern(root, analog)
        if pattern is None:
            raise ProgramError(
                f"No {kind} virtual input in the program to use as a pattern. Create "
                "one in Loxone Config, save the project to the Miniserver, then try again."
            )
        _, position = _span(xml, pattern.get("U"))
    vi = copy.deepcopy(pattern)
    for el in vi.iter():
        if el.get("U"):
            el.set("U", new_uuid())
    vi.set("Title", title)
    vi.set("IName", f"VI{number}")
    if analog:
        vi.set("MinVal", "-1000000000")
        vi.set("MaxVal", "1000000000")
    vio = vi.find("IoData")
    if vio is None:
        vio = ET.SubElement(vi, "IoData")
    vio.set("Visu", "false")
    for attr, value_id in (("Pr", room), ("Cr", cat)):
        if value_id:
            vio.set(attr, value_id)
        elif attr in vio.attrib:
            del vio.attrib[attr]  # not the pattern's room or category
    vi.tail = None
    return vi, position


def _vi_numbers(root: ET.Element) -> int:
    return max((int(m.group(1)) for c in root.iter("C")
                if (m := re.fullmatch(r"VI(\d+)", c.get("IName") or ""))), default=0)


def find_blocks(xml: bytes, program_type: str) -> list[dict[str, str]]:
    """Blocks of a type in the program: [{uuid, name}] (for the dialog)."""
    root = ET.fromstring(xml)
    return [
        {"uuid": c.get("U"), "name": c.get("Title") or c.get("U")}
        for c in root.iter("C") if c.get("Type") == program_type and c.get("U")
    ]


def link_block(
    xml: bytes,
    *,
    block_uuid: str,
    program_type: str,
    value_inputs: list[ValueInput],
    modes: list[str] | None = None,
) -> tuple[bytes, GenerateResult]:
    """Feed chosen inputs of an existing block from virtual inputs; nothing else changes.

    Only the chosen inputs are touched. One already fed by something else is
    disconnected first (listed in result.disconnected). The block's own virtual inputs
    ("<block> <suffix>") are reused when they exist, so linking again only adds what
    is missing.
    """
    result = GenerateResult()
    root = ET.fromstring(xml)
    block = next((c for c in root.iter("C") if c.get("U") == block_uuid), None)
    if block is None or block.get("Type") != program_type:
        raise ProgramError(
            "The block is not in the program on the Miniserver. Build it in Loxone Config "
            "and save the project to the Miniserver, then try again."
        )
    name = block.get("Title") or ""
    if not name:
        raise ProgramError("The block has no name; give it one in Loxone Config")
    page = _page_of(root, block)
    if page is None:
        raise ProgramError("The block is not on a page")
    owner = {co.get("U"): c for c in root.iter("C") for co in c.findall("Co") if co.get("U")}
    vis = {c.get("Title"): c for c in root.iter("C") if c.get("Type") == "VirtualIn"}
    refs = {c.get("Ref"): c for c in root.iter("C") if c.get("Type") == "InputRef"}
    io = block.find("IoData")
    room = io.get("Pr") if io is not None else None
    cat = io.get("Cr") if io is not None else None
    next_number = _vi_numbers(root)

    caption = next((c for c in root.iter("C") if c.get("Type") == "VirtualInCaption"), None)
    use_blueprints = object_format(root) in blueprints.FORMATS and caption is not None
    caption_end = _inner_end(xml, caption.get("U")) if use_blueprints else None
    page_end = _inner_end(xml, page.get("U"))
    block_x, block_y = int(block.get("Px", "0")), int(block.get("Py", "0"))
    order = [co.get("K") for co in block.findall("Co")]
    insertions: list[tuple[int, bytes]] = []
    changed = False

    for value in value_inputs:
        connector = block.find(f"Co[@K='{value.connector}']")
        if connector is None:
            raise ProgramError(f"The block has no input {value.connector!r}")
        title = f"{name} {value.suffix}"
        kind = "analog" if value.analog else "digital"
        vi = vis.get(title)
        ref = refs.get(vi.get("U")) if vi is not None else None
        ref_out = ref.find("Co[@K='AQ']") if ref is not None else None
        feeding = [link.get("Input") for link in connector.findall("In")]
        if ref_out is not None and feeding == [ref_out.get("U")]:
            result.warnings.append(f"{value.suffix} is already linked to {title}; kept.")
            continue
        if feeding:
            sources = []
            for source in feeding:
                obj = owner.get(source)
                sources.append((obj.get("Title") or obj.get("Type")) if obj is not None else source)
            result.disconnected.append(f"{value.suffix} (input {value.connector}): was fed by {', '.join(sources)}")
            for link in connector.findall("In"):
                connector.remove(link)
        changed = True

        if vi is None:
            next_number += 1
            vi, vi_pos = _create_vi(root, xml, caption_end if use_blueprints else None,
                                    value.analog, title, next_number, room, cat)
            insertions.append((vi_pos, b"\n" + ET.tostring(vi, encoding="utf-8")))
            result.added.append(f"VirtualIn ({kind}): {title}")
            vis[title] = vi

        if ref is None:
            outputs = {co.get("K"): co.get("U") for co in vi.findall("Co")}
            if not {"Q", "Qm"} <= set(outputs):
                raise ProgramError(f"The virtual input {title} has no Q/Qm outputs")
            ref = ET.Element("C", {"Type": "InputRef", "V": block.get("V", ""), "U": new_uuid()})
            for k, source in (("AI", "Q"), ("I", "Qm")):
                co = ET.SubElement(ref, "Co", K=k, Nc="1", U=new_uuid())
                ET.SubElement(co, "In", Input=outputs[source])
            for k in ("AQ", "Q"):
                ET.SubElement(ref, "Co", K=k, U=new_uuid())
            row = order.index(value.connector)
            x2, y = block_x - REF_GAP, block_y + HEADER_HEIGHT + row * ROW_HEIGHT
            for attr, val in (("Title", title), ("Ref", vi.get("U")), ("Cl", "0,0,0"),
                              ("Nio", "4"), ("WF", "147456"), ("LinkRefType", "71"),
                              ("Px", str(x2 - 2112)), ("Py", str(y)), ("Px2", str(x2)),
                              ("Py2", str(y + ROW_HEIGHT))):
                ref.set(attr, val)
            insertions.append((page_end, b"\n" + ET.tostring(ref, encoding="utf-8")))
            result.added.append(f"InputRef: {title}")
            ref_out = ref.find("Co[@K='AQ']")
            refs[vi.get("U")] = ref
        ET.SubElement(connector, "In", Input=ref_out.get("U"))
        connector.set("Nc", "1")

    if modes is not None:
        before = [m.get("N") for m in block.iter("Mode")]
        set_modes(block, modes, result)
        changed = changed or before != [m.get("N") for m in block.iter("Mode")]
    if result.added:
        result.warnings.append(
            "New input references are placed left of the block, level with the inputs they "
            "feed; move them in Loxone Config if they overlap other objects."
        )
    if not changed:
        return xml, result
    start, end = _span(xml, block_uuid)
    block.tail = None
    edits = [(start, end, ET.tostring(block, encoding="utf-8"))]
    edits += [(pos, pos, text) for pos, text in insertions]
    if any(start < pos < end for pos, _ in insertions):
        raise ProgramError("Internal error: an insertion falls inside the block")
    new_xml = xml
    for a, b, text in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        new_xml = new_xml[:a] + text + new_xml[b:]
    return _stamp(new_xml), result


def link(
    raw: bytes,
    *,
    block_uuid: str,
    program_type: str,
    value_inputs: list[ValueInput],
    modes: list[str] | None = None,
) -> GenerateResult:
    """Full offline run for linking: check original, link, verify, repack, re-check."""
    original_check, xml = check_archive("original", raw)
    if xml is None or not original_check.ok:
        return GenerateResult(problems=["Original program: " + p for p in original_check.problems])
    try:
        new_xml, result = link_block(
            xml, block_uuid=block_uuid, program_type=program_type,
            value_inputs=value_inputs, modes=modes,
        )
    except ProgramError as err:
        return GenerateResult(problems=[str(err)])
    result.warnings = original_check.warnings + result.warnings
    if new_xml == xml:
        result.checks["nothing_to_change"] = True
        result.project = b"\xef\xbb\xbf" + xml
        return result  # no archive: there is nothing to upload
    verify_xml(xml, new_xml, result, require_added=False)
    return _package(raw, original_check, new_xml, result)


# ---- virtual inputs for tagged entities (on no page) -------------------------


@dataclass(frozen=True)
class TaggedInput:
    """A virtual input for one tagged Home Assistant entity."""

    key: str  # the entity's registry ID (stays the same when the entity is renamed)
    title: str  # the virtual input's name in Loxone
    analog: bool
    uuid: str | None = None  # the virtual input made earlier, if any


def tag_virtual_inputs(
    xml: bytes, items: list[TaggedInput]
) -> tuple[bytes, GenerateResult, dict[str, str]]:
    """Create (or rename) one virtual input per item, in the Virtual Inputs list only.

    A virtual input made earlier is found by its ID, so a rename in Loxone Config does
    not break it; a new name from the dialog renames it. Nothing is placed on a page,
    connected or removed. Returns the new XML, the result and key -> virtual input ID.
    """
    result = GenerateResult()
    root = ET.fromstring(xml)
    vis = [c for c in root.iter("C") if c.get("Type") == "VirtualIn" and c.get("U")]
    by_uuid = {c.get("U"): c for c in vis}
    caption = next((c for c in root.iter("C") if c.get("Type") == "VirtualInCaption"), None)
    use_blueprints = object_format(root) in blueprints.FORMATS and caption is not None
    caption_end = _inner_end(xml, caption.get("U")) if use_blueprints else None
    next_number = _vi_numbers(root)
    mine = {i.uuid for i in items if i.uuid and i.uuid in by_uuid}
    taken = {(c.get("Title") or "").casefold() for c in vis if c.get("U") not in mine}
    edits: list[tuple[int, int, bytes]] = []
    uuids: dict[str, str] = {}

    for item in items:
        vi = by_uuid.get(item.uuid or "")
        if vi is not None:
            if (vi.get("Analog") == "true") != item.analog:
                raise ProgramError(
                    f"The virtual input {vi.get('Title')!r} is "
                    f"{'analog' if vi.get('Analog') == 'true' else 'digital'}, but the entity "
                    "now needs the other kind. Delete it in Loxone Config, then try again."
                )
            uuids[item.key] = item.uuid
            if vi.get("Title") != item.title:
                if item.title.casefold() in taken:
                    raise ProgramError(f"A virtual input named {item.title!r} already exists")
                old = vi.get("Title")
                start, end = _span(xml, item.uuid)
                vi.set("Title", item.title)
                vi.tail = None
                edits.append((start, end, ET.tostring(vi, encoding="utf-8")))
                result.added.append(f"Renamed VirtualIn: {old} → {item.title}")
            continue
        if item.title.casefold() in taken:
            raise ProgramError(
                f"A virtual input named {item.title!r} already exists; choose another Loxone name"
            )
        next_number += 1
        new, position = _create_vi(root, xml, caption_end, item.analog, item.title, next_number)
        edits.append((position, position, b"\n" + ET.tostring(new, encoding="utf-8")))
        taken.add(item.title.casefold())
        uuids[item.key] = new.get("U")
        result.added.append(f"VirtualIn ({'analog' if item.analog else 'digital'}): {item.title}")
    if not edits:
        return xml, result, uuids
    new_xml = xml
    for a, b, text in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        new_xml = new_xml[:a] + text + new_xml[b:]
    return _stamp(new_xml), result, uuids


def tag(raw: bytes, items: list[TaggedInput]) -> tuple[GenerateResult, dict[str, str]]:
    """Full offline run for tagged entities: check, create, verify, repack, re-check."""
    original_check, xml = check_archive("original", raw)
    if xml is None or not original_check.ok:
        return GenerateResult(problems=["Original program: " + p for p in original_check.problems]), {}
    try:
        new_xml, result, uuids = tag_virtual_inputs(xml, items)
    except ProgramError as err:
        return GenerateResult(problems=[str(err)]), {}
    result.warnings = original_check.warnings + result.warnings
    if new_xml == xml:
        result.checks["nothing_to_change"] = True
        result.project = b"\xef\xbb\xbf" + xml
        return result, uuids
    verify_xml(xml, new_xml, result, require_added=False)
    return _package(raw, original_check, new_xml, result), uuids
