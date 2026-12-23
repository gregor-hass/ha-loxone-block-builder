"""Built-in shapes of Loxone objects as Loxone Config 17 writes them (format 179).

- Virtual inputs (digital, analog): the pattern for the virtual inputs that feed a
  linked block, used when the program's object format is one of FORMATS; otherwise a
  virtual input of the program is copied.
- WALLBOX: a Wallbox block as Config builds it, taken from a hand-built one and
  cleaned (made-up IDs, unwired, no room, category or favourite). Blocks are built in
  Loxone Config; this one serves the tests as a realistic Config-built block.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

FORMATS = ("179",)


def _b(n: int) -> str:
    """A made-up placeholder ID (replaced on use)."""
    return f"0b1e0000-0000-0000-{n:016x}"


_CONNECTORS = (
    'allow" Inv="true', "prio", "connected", "power", "energy", "active", "ocppAuth", "sessStop",
    "rebootDev", "setmode1", "setmode2", "setmode3", "setmode4", "setmode5", "valmode1",
    "valmode2", "valmode3", "valmode4", "valmode5", "pricemode1", "pricemode2", "pricemode3",
    "pricemode4", "pricemode5", "pricemode6", "user", "loadshed", "off", "resetM", "hardwareId",
    "stateOfCharge", "energyDemand", "modeUnplug", "priceHour", "offset", "outAllow",
    "outConnected", "outActive", "outPower", "outMode", "outLimit", "outLoadshed",
    "outMeterReading", "outConsCurr", "outConsLast", "outConsDay", "outConsLastDay",
    "outConsWeek", "outConsLastWeek", "outConsMonth", "outConsLastMonth", "outConsYear",
    "outConsLastYear", "outLog", "outSesE", "outSesS", "outPrice", "outUserId",
    "outStateOfCharge", "outEnergyDemand", "outVehicleId", "OutputAPI",
)

WALLBOX = (
    f'<C Type="Wallbox" V="179" U="{_b(1)}" Title="Wallbox" Px="0" Py="0" Px2="2688" Py2="2040" '
    'Cl="15,164,255" Nio="62" WF="16384" PwrN="Leistung" Un1="&lt;v.3&gt;kW" Un2="&lt;v.1&gt;kWh" '
    'Rec="" P1="4.16" P2="11" '
    'SpStates="' + ",".join(_b(0x100 + i) for i in range(15)) + '" '
    'StatsType="8" TRK_NE="100" TRK_MAX="100">'
    + "".join(f'<Co K="{k}" U="{_b(0x200 + i)}" />' for i, k in enumerate(_CONNECTORS))
    + '<IoData Visu="true" />'
    '<Modes><Mode N="Max. Ladeleistung" L="11" /><Mode N="" /><Mode N="" /><Mode N="" />'
    '<Mode N="" /><Mode N="Fixer Sollwert" I="true" Ix="99" /></Modes>'
    '<statGrp id="1" m="10" /><statGrp id="2" m="11" acc="true" />'
    "</C>"
)

VIRTUAL_IN_DIGITAL = (
    f'<C Type="VirtualIn" IName="VI1" V="179" U="{_b(0x300)}" Title="vi digital" Cl="238,238,238" '
    'Nio="2" WF="16400" ValOT="1" Analog="false" MaxVal="1" MinChange="0.5" MinTime="1000">'
    f'<Co K="Q" U="{_b(0x301)}" /><Co K="Qm" U="{_b(0x302)}" />'
    '<IoData St="2" /><Display Type="1" Unit="&lt;v.1&gt;" /><COHist TRK_NE="0" TRK_MAX="100" />'
    "</C>"
)

VIRTUAL_IN_ANALOG = (
    f'<C Type="VirtualIn" IName="VI2" V="179" U="{_b(0x310)}" Title="vi analog" Cl="238,238,238" '
    'Nio="2" WF="16400" ValOT="1" Analog="true" EnVal="true" MinVal="-1000000000" MaxVal="1000000000">'
    f'<Co K="Q" U="{_b(0x311)}" /><Co K="Qm" U="{_b(0x312)}" />'
    '<IoData St="4" /><Display Type="2" Unit="&lt;v.1&gt;" /><COHist TRK_NE="0" TRK_MAX="100" />'
    "</C>"
)

BLOCKS = {"Wallbox": WALLBOX}


def block(program_type: str) -> ET.Element | None:
    """A fresh copy of the block's blueprint, or None if there is none."""
    text = BLOCKS.get(program_type)
    return ET.fromstring(text) if text else None


def virtual_input(analog: bool) -> ET.Element:
    """A fresh copy of the virtual input blueprint of that kind."""
    return ET.fromstring(VIRTUAL_IN_ANALOG if analog else VIRTUAL_IN_DIGITAL)
