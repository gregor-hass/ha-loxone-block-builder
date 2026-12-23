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
    # A power limit you set: a sensor, number or input_number in W or kW.
    "power_limit": {
        "domains": ["sensor", "number", "input_number"],
        "device_class": None,
        "units": {"W": 0.001, "kW": 1.0},
        "target_unit": "kW",
    },
    # Not an entity: the sync always sends 1 (e.g. keeps a mode selected by logic).
    "constant": {
        "domains": [],
        "device_class": None,
        "units": None,
        "target_unit": None,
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

# ---- charging modes (Wallbox) ---------------------------------------------
CONF_CHARGING = "charging"
CONTROL_LOXONE = "loxone"
CONTROL_HA = "home_assistant"
HA_MODE_NAME = "Home Assistant"
MAX_MODES = 5  # the Wallbox block has modes 1 to 5 (99 is its manual mode)
DEFAULT_LIMIT_KW = 11.0  # the Charging limit number until it is changed

# Home Assistant control: mode 1 is selected by logic (setmode1 is kept on) and its
# power limit (valmode1, kW) comes from the block device's own "Charging limit" number.
HA_LIMIT = BlockInput("limit", "Limit", "Power limit (Home Assistant mode)", "power_limit", connector="valmode1")
HA_SELECT = BlockInput("ha_mode", "HA mode", "Home Assistant mode on", "constant", connector="setmode1")


def charging_of(data: dict) -> dict:
    """The block's charging settings ({} when none were chosen)."""
    return data.get(CONF_CHARGING) or {}


def feeds(
    definition: BlockDefinition, data: dict, limit_entity: str = ""
) -> list[tuple[BlockInput, str]]:
    """Every block input fed from Home Assistant: (input, entity id).

    The entity id is "" for a constant. The limit is the chosen entity, else the block's
    own Charging limit number (limit_entity, looked up by the sync; "" until known).
    """
    mapped = data.get("inputs") or {}
    result = [(i, mapped[i.key]) for i in definition.inputs if mapped.get(i.key)]
    charging = charging_of(data)
    if charging.get("control") == CONTROL_HA:
        result += [(HA_LIMIT, charging.get("limit") or limit_entity), (HA_SELECT, "")]
    return result


def own_limit(data: dict) -> bool:
    """True if the block gets its own Charging limit number (no entity was chosen)."""
    charging = charging_of(data)
    return charging.get("control") == CONTROL_HA and not charging.get("limit")


def mode_names(data: dict) -> list[str] | None:
    """Names for modes 1-5, or None to leave the block's modes as they are."""
    charging = charging_of(data)
    if charging.get("control") == CONTROL_HA:
        return [HA_MODE_NAME]
    if charging.get("control") == CONTROL_LOXONE and charging.get("modes"):
        return list(charging["modes"])[:MAX_MODES]
    return None


def limit_range(structure: dict | None, data: dict) -> tuple[float, float] | None:
    """The Wallbox block's power limit range in kW (details min/max), if it reports one.

    The block is found by its UUID, else by its name (older entries have no UUID).
    """
    controls = (structure or {}).get("controls") or {}
    control = controls.get(data.get("block_uuid") or "")
    if control is None:
        named = [c for c in controls.values()
                 if c.get("type") == "Wallbox2" and c.get("name") == data.get("name")]
        control = named[0] if len(named) == 1 else None
    details = (control or {}).get("details") or {}
    low, high = details.get("min"), details.get("max")
    if not isinstance(low, (int, float)) or not isinstance(high, (int, float)) or low > high:
        return None
    return float(low), float(high)


def clamp(value: float, bounds: tuple[float, float] | None) -> float:
    """value kept inside bounds (unchanged without bounds)."""
    return value if bounds is None else min(max(value, bounds[0]), bounds[1])
