"""Per-model knowledge: how to identify the radio and where its menus live.

Menu numbers are deliberately *not* hard-coded. `rigconf discover` walks the
EX address space described by `menu_levels` and records whatever the radio
actually answers, so firmware differences don't matter.
"""

from dataclasses import dataclass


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
    core: tuple = tuple(NEWCAT_CORE)

    def menu_key(self, parts):
        return "EX" + "".join(f"{p:0{lv.digits}d}" for p, lv in zip(parts, self.menu_levels))


RADIOS = {
    # EX P1 P2 P3 -- group / sub-group / item, two digits each
    "ftdx10": Radio("FTDX10", frozenset({"0761"}), (Level(2, 20, 3), Level(2, 20, 3), Level(2, 60, 4))),
    # EX P1 -- flat menu number, three digits
    "ft991a": Radio("FT-991A", frozenset({"0670", "0570"}), (Level(3, 200, 5),)),
    # EX P1 P2 -- group / item, two digits each
    "ft891": Radio("FT-891", frozenset({"0650"}), (Level(2, 30, 3), Level(2, 60, 4))),
}


def get(name):
    try:
        return RADIOS[name]
    except KeyError:
        raise SystemExit(f"unknown radio {name!r}; known: {', '.join(RADIOS)}")
