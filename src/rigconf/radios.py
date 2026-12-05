"""Per-model knowledge: how to identify the radio and where its menus live.

The menu catalog in menus.py (from Yaesu's CAT manuals) supplies labels, but
`rigconf discover` still walks the EX address space described by `menu_levels`
(the documented ranges plus some headroom) and records whatever the radio
actually answers, so items added by newer firmware are picked up too.
"""

from dataclasses import dataclass, field

from .menus import MENUS


@dataclass(frozen=True)
class Core:
    key: str
    label: str
    vfo: bool = False  # frequency/mode-ish; left out of profiles unless asked


# Order matters on restore: mode before width, etc.
NEWCAT_CORE = [
    Core("MD0", "Mode", vfo=True),
    Core("FA", "VFO-A frequency", vfo=True),
    Core("SH0", "IF width", vfo=True),
    Core("NA0", "Narrow", vfo=True),
    Core("PC", "RF power"),
    Core("AC", "Antenna tuner"),
    Core("PA0", "Preamp / IPO"),
    Core("RA0", "Attenuator"),
    Core("GT0", "AGC"),
    Core("RG0", "RF gain"),
    Core("NB0", "Noise blanker"),
    Core("NR0", "Noise reduction"),
    Core("BC0", "Auto notch"),
    Core("PR0", "Speech processor"),
    Core("MG", "Mic gain"),
    Core("VX", "VOX"),
]


@dataclass(frozen=True)
class Level:
    digits: int
    max: int
    gap: int  # stop after this many consecutive empty slots


@dataclass(frozen=True)
class Radio:
    name: str
    ids: frozenset
    menu_levels: tuple
    protected: frozenset = frozenset()  # EX items rigconf must never write
    menus: dict = field(default_factory=dict, compare=False)  # EX key -> (label, digits)
    core: tuple = tuple(NEWCAT_CORE)

    def labels(self):
        return {k: label for k, (label, _) in self.menus.items()}

    def menu_key(self, parts):
        return "EX" + "".join(f"{p:0{lv.digits}d}" for p, lv in zip(parts, self.menu_levels))


# Never written, and left out of items.toml by discover:
#   CAT RATE / CAT TOT / CAT RTS -- changing them mid-session cuts the CAT link
#   REF FREQ ADJ                 -- reference oscillator calibration
#   RESET, *VERSION, RADIO ID    -- a reset command / read-only values
RADIOS = {
    # EX P1 P2 P3 -- 2 digits each; manual: P1 01-05 (table stops at 04), P2 01-07,
    # P3 01-23. Firmware seen in the field also answers EX0601xx, so scan past it.
    "ftdx10": Radio(
        "FTDX10", frozenset({"0761"}),
        (Level(2, 9, 2), Level(2, 9, 2), Level(2, 30, 3)),
        protected=frozenset({"EX030108", "EX030109", "EX030110", "EX030119"}),
        menus=MENUS["ftdx10"],
    ),
    # EX P1 -- 3 digits; manual: 001-153 (087 RADIO ID has no value)
    "ft991a": Radio(
        "FT-991A", frozenset({"0670", "0570"}),
        (Level(3, 170, 5),),
        protected=frozenset({"EX031", "EX032", "EX033", "EX039", "EX087"}),
        menus=MENUS["ft991a"],
    ),
    # EX P1 P2 -- 2 digits each; manual: 0101-1803
    "ft891": Radio(
        "FT-891", frozenset({"0650"}),
        (Level(2, 20, 2), Level(2, 30, 3)),
        protected=frozenset({"EX0506", "EX0507", "EX0508", "EX0517", "EX1701", "EX1801", "EX1802", "EX1803"}),
        menus=MENUS["ft891"],
    ),
}


def normalize(key, value):
    """Map a value as read to the value that would be written to get it back.

    Some newcat answers don't round-trip:
      GT0 reads 4/5/6 (AUTO-FAST/MID/SLOW) but only 4 (AUTO) can be set.
      AC reads xx2 while a tuning cycle runs; writing that starts a tune
      (i.e. transmits), so it's recorded as tuner ON.
    """
    if key == "GT0" and value in ("5", "6"):
        return "4"
    if key == "AC" and value.endswith("2"):
        return value[:-1] + "1"
    return value


def get(name):
    try:
        return RADIOS[name]
    except KeyError:
        raise SystemExit(f"unknown radio {name!r}; known: {', '.join(RADIOS)}")
