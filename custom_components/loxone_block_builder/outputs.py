"""The Wallbox block's outputs: what it reports, live from the Miniserver.

Each output is its own read-only entity on the block's device. Optionally the block
dialog wires an output to an existing entity (for example the charger's switch); the
block's "Forward outputs" switch then copies the value there (off by default). Nothing
here is charger specific, and nothing is written to the Miniserver.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

CONF_OUTPUTS = "outputs"  # output key -> the entity it is wired to


@dataclass(frozen=True)
class BlockOutput:
    """One state of the block, reported as an entity."""

    key: str  # entity key, translation key and key in CONF_OUTPUTS
    state: str  # the state's name in the structure file
    label: str
    binary: bool
    unit: str | None = None  # of the value (kW for the setpoint)
    icon: str = "mdi:ev-station"

    @property
    def targets(self) -> list[str]:
        """Domains an output can be wired to."""
        return ["switch", "input_boolean"] if self.binary else ["number", "input_number"]


WALLBOX_OUTPUTS: tuple[BlockOutput, ...] = (
    BlockOutput("charging_allowed", "enabled", "Charging allowed", True, icon="mdi:ev-plug-type2"),
    BlockOutput("power_setpoint", "limit", "Power setpoint", False, unit="kW", icon="mdi:flash"),
    BlockOutput("phase_switching", "phaseSwitching", "Phase switching", True,
                icon="mdi:sine-wave"),
    BlockOutput("load_shedding", "loadshed", "Load shedding", True, icon="mdi:transmission-tower-off"),
    BlockOutput("temporary_limitation", "temporaryLimitation", "Temporary limitation", True,
                icon="mdi:speedometer-slow"),
    BlockOutput("priority", "priority", "Priority", False, icon="mdi:priority-high"),
)

# Units a power setpoint target may have, and the factor from kW.
SETPOINT_UNITS = {"kW": 1.0, "W": 1000.0}


def block_control(structure: dict | None, data: dict) -> dict | None:
    """The block's entry in the structure file: by UUID, else by name (older entries)."""
    controls = (structure or {}).get("controls") or {}
    control = controls.get(data.get("block_uuid") or "")
    if control is None:
        named = [c for c in controls.values()
                 if c.get("type") == "Wallbox2" and c.get("name") == data.get("name")]
        control = named[0] if len(named) == 1 else None
    return control


def output_value(output: BlockOutput, raw: Any) -> bool | float | None:
    """The entity's value from the live state (None when unknown)."""
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return None
    return number != 0 if output.binary else number


def wiring_problem(output: BlockOutput, target_state) -> str | None:
    """Why an entity cannot take this output (an error key), else None."""
    if target_state is None:
        return "entity_not_found"
    if output.unit == "kW" and target_state.attributes.get("unit_of_measurement") not in SETPOINT_UNITS:
        return "wrong_unit"
    return None


def forward_call(output: BlockOutput, value: bool | float, target: str, target_state) -> tuple[str, str, dict]:
    """The service call that sets target to value: (domain, service, data)."""
    domain = target.split(".", 1)[0]
    if output.binary:
        return domain, "turn_on" if value else "turn_off", {"entity_id": target}
    if output.unit == "kW":
        unit = (target_state.attributes.get("unit_of_measurement") if target_state else None) or "kW"
        value = round(value * SETPOINT_UNITS.get(unit, 1.0), 3)
    return domain, "set_value", {"entity_id": target, "value": value}
