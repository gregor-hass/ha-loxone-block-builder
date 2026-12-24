"""Value sync: Home Assistant entity states -> the block's virtual inputs in Loxone.

This WRITES values to the Miniserver (GET /dev/sps/io/<uuid>/<value>), but only:

- to virtual inputs this tool generated for the block ("<block name> <suffix>"),
  found by title in the program actually running on the Miniserver (read first),
- while the block's "Sync values to Loxone" switch is on (off by default),
- values only: the program is never changed and the Miniserver never restarted.

Values are sent on every change and all again every few minutes, because virtual
inputs start at 0 after a Miniserver restart.
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from homeassistant.const import STATE_ON
from homeassistant.core import State

from .tagged import ANALOG, DIGITAL, current_entity_id, value_of
from .blocks import KINDS, BlockDefinition, feeds

_LOGGER = logging.getLogger(__name__)

RESEND_MINUTES = 5


def vi_title(block_name: str, suffix: str) -> str:
    """The title the generator gives a block's virtual input."""
    return f"{block_name} {suffix}"


def convert(kind: str, state: State | None) -> float | None:
    """The value Loxone expects, or None when the state has no usable value."""
    if kind == "constant":
        return 1.0
    if kind in (DIGITAL, ANALOG):  # tagged entities
        return value_of(kind, state)
    if state is None:
        return None
    if kind == "binary":
        if state.state in ("on", "off"):
            return 1.0 if state.state == STATE_ON else 0.0
        return None
    try:
        number = float(state.state)
    except ValueError:
        return None  # unknown, unavailable, text
    factors = KINDS[kind]["units"] or {}
    unit = state.attributes.get("unit_of_measurement")
    if unit not in factors:
        return None
    return number * factors[unit]


def format_value(value: float) -> str:
    """Plain number for the URL: no exponent, no trailing zeros."""
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def find_virtual_inputs(xml: bytes, titles: list[str]) -> dict[str, str | None]:
    """UUID of the VirtualIn with each title; None if missing or not unique."""
    root = ET.fromstring(xml)
    found: dict[str, list[str]] = {t: [] for t in titles}
    for c in root.iter("C"):
        if c.get("Type") == "VirtualIn" and c.get("Title") in found and c.get("U"):
            found[c.get("Title")].append(c.get("U"))
    return {t: (u[0] if len(u) == 1 else None) for t, u in found.items()}


@dataclass
class InputSync:
    """One mapped input: where its value comes from and where it goes."""

    key: str
    entity_id: str
    kind: str
    title: str
    uuid: str | None = None
    last_sent: float | None = None
    last_error: str | None = None
    last_ok: datetime | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "entity": self.entity_id,
            "virtual_input": self.title,
            "found": self.uuid is not None,
            "last_sent": self.last_sent,
            "last_ok": self.last_ok.isoformat() if self.last_ok else None,
            "error": self.last_error,
        }


@dataclass
class BlockSync:
    """All inputs of one block."""

    block_name: str
    inputs: list[InputSync] = field(default_factory=list)

    @classmethod
    def from_data(
        cls, block_name: str, definition: BlockDefinition, data: dict, limit_entity: str = ""
    ) -> BlockSync:
        """From the block's stored data (inputs and charging settings)."""
        sync = cls(block_name)
        for block_input, entity_id in feeds(definition, data, limit_entity):
            sync.inputs.append(InputSync(
                block_input.key, entity_id, block_input.kind,
                vi_title(block_name, block_input.loxone),
            ))
        return sync

    def resolve(self, xml: bytes) -> list[str]:
        """Look the virtual inputs up in the running program. Returns problems."""
        uuids = find_virtual_inputs(xml, [i.title for i in self.inputs])
        problems = []
        for item in self.inputs:
            item.uuid = uuids[item.title]
            if item.uuid is None:
                item.last_error = "Virtual input not found (or not unique) in the running program"
                problems.append(f"{item.title}: {item.last_error}")
            else:
                item.last_error = None
        return problems


@dataclass
class TaggedSync:
    """The tagged entities' virtual inputs, by their IDs (survive renames on both sides)."""

    block_name: str
    inputs: list[InputSync] = field(default_factory=list)
    targets: dict[str, str | None] = field(default_factory=dict)  # registry ID -> VI ID

    @classmethod
    def from_items(cls, hass, items: dict) -> TaggedSync:
        sync = cls("Loxone sync")
        for registry_id, item in items.items():
            sync.targets[registry_id] = item.get("uuid")
            sync.inputs.append(InputSync(
                registry_id, current_entity_id(hass, registry_id, item.get("entity_id", "")),
                item["kind"], item["name"],
            ))
        return sync

    def resolve(self, xml: bytes) -> list[str]:
        """Check each virtual input is in the running program. Returns problems."""
        root = ET.fromstring(xml)
        present = {c.get("U") for c in root.iter("C") if c.get("Type") == "VirtualIn"}
        problems = []
        for item in self.inputs:
            target = self.targets.get(item.key)
            if target and target in present:
                item.uuid, item.last_error = target, None
                continue
            item.uuid = None
            item.last_error = "Virtual input not in the running program (upload it first)"
            problems.append(f"{item.title}: {item.last_error}")
        return problems
