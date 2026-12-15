"""Block definitions: which Loxone blocks can be created and what they need.

A definition is data. Adding a block type means adding an entry to BLOCK_TYPES
(and its input labels to strings.json), not writing new flow code.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# What kind of Home Assistant entity an input accepts, and how its unit converts
# to the unit the Loxone block expects.
KINDS: dict[str, dict] = {
    "binary": {
        "domains": ["binary_sensor", "switch", "input_boolean"],
        "device_class": None,
        "units": None,
        "target_unit": None,
    },
    "power": {
        "domains": ["sensor"],
        "device_class": "power",
        "units": {"W": 0.001, "kW": 1.0, "MW": 1000.0},
        "target_unit": "kW",
    },
    "energy": {
        "domains": ["sensor"],
        "device_class": "energy",
        "units": {"Wh": 0.001, "kWh": 1.0, "MWh": 1000.0},
        "target_unit": "kWh",
    },
    "percent": {
        "domains": ["sensor"],
        "device_class": "battery",
        "units": {"%": 1.0},
        "target_unit": "%",
    },
}


@dataclass(frozen=True)
class BlockInput:
    """One block input that can be fed from a Home Assistant entity."""

    key: str  # lower case, used in the dialog and stored data
    loxone: str  # the input's name on the Loxone block, e.g. "Cp"
    label: str  # English label, used in summaries
    kind: str  # key of KINDS
    required: bool = False
    connector: str = ""  # the input's connector key (Co K) on the block in the program


@dataclass(frozen=True)
class BlockDefinition:
    """A Loxone block type that the tool can create."""

    key: str
    label: str
    control_type: str  # type name in the structure file (what the Loxone app uses)
    program_type: str  # type name of the block object in the program file
    inputs: tuple[BlockInput, ...] = field(default_factory=tuple)


WALLBOX = BlockDefinition(
    key="wallbox",
    label="Wallbox",
    control_type="Wallbox2",
    program_type="Wallbox",
    inputs=(
        BlockInput("vc", "Vc", "Vehicle connected", "binary", required=True, connector="connected"),
        BlockInput("cac", "Cac", "Charging active", "binary", connector="active"),
        BlockInput("cp", "Cp", "Charging power", "power", required=True, connector="power"),
        BlockInput("mr", "Mr", "Meter reading", "energy", connector="energy"),
        BlockInput("soc", "SoC", "Vehicle state of charge", "percent", connector="stateOfCharge"),
    ),
)

BLOCK_TYPES: dict[str, BlockDefinition] = {WALLBOX.key: WALLBOX}
