"""Generate a changed program: add a block. Offline.

Two ways, the first one preferred:

- Blueprint: for a known object format (blueprints.FORMATS) the block and its virtual
  inputs are built from the built-in blueprints (blueprints.py); no hand-built block
  is needed.
- Copy (fallback): the program contains a block of the same type built in Loxone
  Config (the template). We copy it (and, without value inputs, the objects wired to
  it), give every copied object a new UUID, rename it and move it to the draft's room
  and category.

Either way the Document is re-stamped. Nothing here talks to the Miniserver.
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
    referenced_objects,
    wired_objects,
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


def _page_of(root: ET.Element, obj: ET.Element) -> ET.Element | None:
    """The element that holds obj (its page in Loxone Config), if any."""
    return next((parent for parent in root.iter() if obj in list(parent)), None)


def _below(objects: list[ET.Element], page: ET.Element | None = None) -> int:
    """How far to move copies down so they sit below everything on their page."""

    def box(items) -> tuple[list[int], list[int]]:
        tops, bottoms = [], []
        for obj in items:
            try:
                top, bottom = int(obj.get("Py", "")), int(obj.get("Py2", ""))
            except ValueError:
                continue
            tops.append(top)
            bottoms.append(bottom)
        return tops, bottoms

    tops, bottoms = box(objects)
    if not tops:
        return 0
    if page is not None:
        bottoms += box(c for c in page.iter("C") if c is not page)[1]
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
    value_inputs: list[ValueInput] | None = None,
    modes: list[str] | None = None,
) -> tuple[bytes, GenerateResult]:
    """Return new program XML with a copy of the template block added.

    With value_inputs, only the block is copied; its inputs are fed by new virtual
    inputs (modelled on ones in the program) through input references on the page.
    Without, the objects wired to the template are copied with it.
    """
    result = GenerateResult()
    root = ET.fromstring(xml)
    if value_inputs is not None and object_format(root) in blueprints.FORMATS:
        blueprint = blueprints.block(control_type)
        if blueprint is not None:
            return _add_from_blueprint(
                xml, root, blueprint, control_type=control_type, template_uuid=template_uuid,
                name=name, room_uuid=room_uuid, cat_uuid=cat_uuid, value_inputs=value_inputs,
                modes=modes,
            )
    if modes is not None:
        result.warnings.append(
            "The charging modes were not set: the block is a copy of your hand-built block "
            "and keeps its modes. Set them in Loxone Config."
        )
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
    if value_inputs is not None:
        originals = [template]
    else:
        wired = _wired(root, template)
        # An input reference on the page points to a virtual input in the Periphery
        # tree; the copy gets its own virtual input, so the blocks do not share a value.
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
    offset = _below(originals, _page_of(root, template))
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
        if original is template and value_inputs is not None:
            vi_insertions = _feed_from_virtual_inputs(
                root, xml, clone, value_inputs, name, control_type,
                room=room_uuid or template_room, cat=cat_uuid or template_cat, result=result,
            )
            insertions += vi_insertions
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
            "The new objects are placed below the lowest object on the template's page "
            "in Loxone Config; move them where you want them."
        )
    if template_room and not room_uuid:
        result.warnings.append("The room is new; the copy keeps the template's room for now.")
    # Input references go on the page next to the new block (right after the template).
    _, template_end = _span(xml, template.get("U"))
    insertions = [(template_end if pos == -1 else pos, text) for pos, text in insertions]
    # Insert from the end so earlier positions stay valid; the rest stays byte for byte.
    new_xml = xml
    for pos, fragment in sorted(insertions, key=lambda i: i[0], reverse=True):
        new_xml = new_xml[:pos] + fragment + new_xml[pos:]
    new_xml = _stamp(new_xml)
    return new_xml, result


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


def _feed_from_virtual_inputs(
    root: ET.Element,
    xml: bytes,
    block: ET.Element,
    value_inputs: list[ValueInput],
    name: str,
    control_type: str,
    *,
    room: str | None,
    cat: str | None,
    result: GenerateResult,
    patterns: dict[bool, tuple[ET.Element, int]] | None = None,
) -> list[tuple[int, bytes]]:
    """Disconnect the block's inputs and feed the chosen ones from new virtual inputs.

    The new virtual inputs are modelled on patterns: given (blueprint, where to insert)
    per kind, else a virtual input of the program. Returns the text insertions.
    """
    for co in block.findall("Co"):
        for link in co.findall("In"):
            co.remove(link)
        co.attrib.pop("Nc", None)
    titles = {c.get("Title") for c in root.iter("C")}
    numbers = [int(m.group(1)) for c in root.iter("C")
               if (m := re.fullmatch(r"VI(\d+)", c.get("IName") or ""))]
    next_number = max(numbers, default=0)
    refs_by_target = {c.get("Ref"): c for c in root.iter("C") if c.get("Type") == "InputRef"}
    block_x, block_y = int(block.get("Px", "0")), int(block.get("Py", "0"))
    # The references go in the block's input order, one row each, starting level with
    # the first input they feed (as Loxone Config draws them by hand).
    order = [co.get("K") for co in block.findall("Co")]
    value_inputs = sorted(
        value_inputs, key=lambda v: order.index(v.connector) if v.connector in order else len(order)
    )
    first = next((order.index(v.connector) for v in value_inputs if v.connector in order), 0)
    top = block_y + HEADER_HEIGHT + first * ROW_HEIGHT
    insertions: list[tuple[int, bytes]] = []
    for index, value in enumerate(value_inputs):
        connector = block.find(f"Co[@K='{value.connector}']")
        if connector is None:
            raise ProgramError(f"The {control_type} block has no input {value.connector!r}")
        if patterns is not None:
            pattern, vi_pos = patterns[value.analog]
        else:
            pattern, vi_pos = _vi_pattern(root, value.analog), None
        kind = "analog" if value.analog else "digital"
        if pattern is None:
            raise ProgramError(
                f"No {kind} virtual input in the program to use as a pattern. Create one in "
                "Loxone Config (Virtual Inputs), save the project to the Miniserver, then try again."
            )
        title = f"{name} {value.suffix}"
        if title in titles:
            raise ProgramError(f"An object named {title!r} already exists in the program")

        # The virtual input: a copy of the pattern with new IDs and its own short name.
        ids: dict[str, str] = {}
        vi = copy.deepcopy(pattern)
        for el in vi.iter():
            if el.get("U"):
                ids[el.get("U")] = new_uuid()
                el.set("U", ids[el.get("U")])
        next_number += 1
        vi.set("Title", title)
        vi.set("IName", f"VI{next_number}")
        if value.analog:  # wide enough for meter readings; the pattern may limit to 100
            vi.set("MinVal", "-1000000000")
            vi.set("MaxVal", "1000000000")
        io = vi.find("IoData")
        if io is None:
            io = ET.SubElement(vi, "IoData")
        io.set("Visu", "false")  # a value from Home Assistant, not a control in the app
        for attr, value_id in (("Pr", room), ("Cr", cat)):
            if value_id:
                io.set(attr, value_id)
        vi.tail = None

        # The input reference on the page: modelled on one that points to the pattern,
        # else as Loxone Config 17 writes it (AI <- Q, I <- Qm).
        x2, y = block_x - REF_GAP, top + index * ROW_HEIGHT
        existing = refs_by_target.get(pattern.get("U"))
        if existing is not None:
            ref = copy.deepcopy(existing)
            for el in ref.iter():
                if el.get("U"):
                    el.set("U", new_uuid())
                for link in el.findall("In"):
                    source = link.get("Input")
                    if source not in ids:
                        raise ProgramError("An input reference reads something other than its virtual input")
                    link.set("Input", ids[source])
        else:
            outputs = {co.get("K"): co.get("U") for co in vi.findall("Co")}
            if not {"Q", "Qm"} <= set(outputs):
                raise ProgramError(f"The {kind} virtual input pattern has no Q/Qm outputs")
            ref = ET.Element("C", {"Type": "InputRef", "V": block.get("V", ""), "U": new_uuid()})
            for k, source in (("AI", "Q"), ("I", "Qm")):
                co = ET.SubElement(ref, "Co", K=k, Nc="1", U=new_uuid())
                ET.SubElement(co, "In", Input=outputs[source])
            for k in ("AQ", "Q"):
                ET.SubElement(ref, "Co", K=k, U=new_uuid())
            ref.set("Cl", "0,0,0")
            ref.set("Nio", "4")
            ref.set("WF", "147456")
            ref.set("LinkRefType", "71")
        ref.set("Title", title)
        ref.set("Ref", vi.get("U"))
        width = int(ref.get("Px2", "0")) - int(ref.get("Px", "0")) if ref.get("Px") else 2112
        height = ROW_HEIGHT
        ref.set("Px", str(x2 - width))
        ref.set("Py", str(y))
        ref.set("Px2", str(x2))
        ref.set("Py2", str(y + height))
        ref.tail = None
        ref_out = ref.find("Co[@K='AQ']")
        if ref_out is None:
            raise ProgramError("The input reference has no AQ output")

        # The block input reads the reference's output (as Loxone Config wires it).
        ET.SubElement(connector, "In", Input=ref_out.get("U"))
        connector.set("Nc", "1")

        if vi_pos is None:
            _, vi_pos = _span(xml, pattern.get("U"))
        insertions.append((vi_pos, b"\n" + ET.tostring(vi, encoding="utf-8")))
        insertions.append((-1, b"\n" + ET.tostring(ref, encoding="utf-8")))
        result.added.append(f"VirtualIn ({kind}): {title}")
        result.added.append(f"InputRef: {title}")
        titles.add(title)
    return insertions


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


def _fresh_ids(element: ET.Element) -> None:
    """New IDs for an element from a blueprint (objects, connectors, status values)."""
    for el in element.iter():
        if (u := el.get("U")) and UUID_RE.match(u):
            el.set("U", new_uuid())
        if el.get("SpStates"):
            el.set("SpStates", ",".join(new_uuid() for _ in el.get("SpStates").split(",")))


def _choose_page(root: ET.Element, room_uuid: str | None, template_uuid: str | None, control_type: str):
    """The page for a new block: named like its room, else a template's page, else the first."""
    pages = [c for c in root.iter("C") if c.get("Type") == "Page"]
    if not pages:
        raise ProgramError("The program has no page to put the block on")
    room = next((c for c in root.iter("C") if room_uuid and c.get("U") == room_uuid), None)
    if room is not None:
        named = [p for p in pages if p.get("Title") == room.get("Title")]
        if named:
            return named[0], f"the page {named[0].get('Title')!r} (same name as the room)"
    templates = [c for c in root.iter("C") if (template_uuid and c.get("U") == template_uuid)
                 or c.get("Type") == control_type]
    for template in templates:
        page = _page_of(root, template)
        if page is not None and page.get("Type") == "Page":
            return page, f"the page {page.get('Title')!r} (where a {control_type} block already is)"
    return pages[0], f"the first page {pages[0].get('Title')!r}"


BLUEPRINT_X = 4032  # left edge of a new block; leaves room for its input references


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


def _add_from_blueprint(
    xml: bytes,
    root: ET.Element,
    block: ET.Element,
    *,
    control_type: str,
    template_uuid: str | None,
    name: str,
    room_uuid: str | None,
    cat_uuid: str | None,
    value_inputs: list[ValueInput],
    modes: list[str] | None = None,
) -> tuple[bytes, GenerateResult]:
    """Add a block built from its blueprint, fed by new virtual inputs."""
    result = GenerateResult()
    if any(c.get("Title") == name for c in root.iter("C")):
        raise ProgramError(f"An object named {name!r} already exists in the program")
    page, where = _choose_page(root, room_uuid, template_uuid, control_type)
    _fresh_ids(block)
    block.set("Title", name)
    if modes is not None:
        set_modes(block, modes, result)
    io = block.find("IoData")
    if io is None:
        io = ET.SubElement(block, "IoData", Visu="true")
    for attr, value in (("Pr", room_uuid), ("Cr", cat_uuid)):
        if value:
            io.set(attr, value)
    # Below everything on the page, on the 96 grid.
    bottoms = [int(c.get("Py2")) for c in page.iter("C") if c is not page and (c.get("Py2") or "").lstrip("-").isdigit()]
    top = -(-(max(bottoms) + 480) // 96) * 96 if bottoms else 480
    width = int(block.get("Px2")) - int(block.get("Px"))
    height = int(block.get("Py2")) - int(block.get("Py"))
    block.set("Px", str(BLUEPRINT_X))
    block.set("Py", str(top))
    block.set("Px2", str(BLUEPRINT_X + width))
    block.set("Py2", str(top + height))

    caption = next((c for c in root.iter("C") if c.get("Type") == "VirtualInCaption"), None)
    patterns = None
    if caption is not None and caption.get("U"):
        position = _inner_end(xml, caption.get("U"))
        patterns = {kind: (blueprints.virtual_input(kind), position) for kind in (False, True)}
    else:
        result.warnings.append(
            "The program has no virtual input folder; the new virtual inputs are modelled on "
            "ones in the program instead."
        )
    insertions = _feed_from_virtual_inputs(
        root, xml, block, value_inputs, name, control_type,
        room=room_uuid, cat=cat_uuid, result=result, patterns=patterns,
    )
    block.tail = None
    page_end = _inner_end(xml, page.get("U"))
    insertions.append((page_end, b"\n" + ET.tostring(block, encoding="utf-8")))
    insertions = [(page_end if pos == -1 else pos, text) for pos, text in insertions]
    result.added.append(f"{control_type}: {name}")
    result.warnings.append(
        f"Built from the built-in {control_type} blueprint (no hand-built block needed) and "
        f"placed on {where}, below the other objects; move it where you want it."
    )
    if not room_uuid:
        result.warnings.append("The room is new; the block has no room until you set one in Loxone Config.")
    new_xml = xml
    for pos, fragment in sorted(insertions, key=lambda i: i[0], reverse=True):
        new_xml = new_xml[:pos] + fragment + new_xml[pos:]
    return _stamp(new_xml), result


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
    value_inputs: list[ValueInput] | None = None,
    modes: list[str] | None = None,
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
            value_inputs=value_inputs, modes=modes,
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
