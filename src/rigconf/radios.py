"""Per-model knowledge: how to identify the radio and where its menus live.

The menu catalog in menus.py (from Yaesu's CAT manuals) supplies labels, but
`rigconf discover` still walks the EX address space described by `menu_levels`
(the documented ranges plus some headroom) and records whatever the radio
actually answers, so items added by newer firmware are picked up too.
"""

import fnmatch
import re
from dataclasses import dataclass, field

from .menus import MENUS


@dataclass(frozen=True)
class Core:
    key: str
    label: str
    vfo: bool = False  # frequency/mode-ish; left out of profiles unless asked
    optional: bool = False  # not on every model; discover drops it quietly


# Order matters on restore, and apply keeps it for the @vfo keys: mode
# before frequency, then narrow, then width (mode and narrow reset the width).
NEWCAT_CORE = [
    Core("MD0", "Mode", vfo=True),
    Core("FA", "VFO-A frequency", vfo=True),
    Core("NA0", "Narrow", vfo=True),
    Core("SH0", "IF width", vfo=True),
    Core("MD1", "VFO-B mode", vfo=True, optional=True),
    Core("FB", "VFO-B frequency", vfo=True),
    Core("NA1", "VFO-B narrow", vfo=True, optional=True),
    Core("SH1", "VFO-B IF width", vfo=True, optional=True),
    Core("ST", "Split", vfo=True, optional=True),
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
class Group:
    """A block of menu items, as the radio's own menu tree groups them."""

    section: str  # built-in section name, used as @name on the command line
    title: str  # heading written into TOML files
    patterns: tuple  # key globs


def channels(n, pms=True):
    """Memory channel numbers as MT wants them: 001..N, then P1L..P9U (PMS)."""
    out = tuple(f"{i:03d}" for i in range(1, n + 1))
    if pms:
        out += tuple(f"P{i}{e}" for i in range(1, 10) for e in "LU")
    return out


MEMORY = "MT"  # memory channel read/write (with tag); one key per channel: MT001


def is_memory(key):
    return key.startswith(MEMORY) and len(key) == 5


def keys(lo, hi):
    """Exact keys for a flat 3-digit menu range (the FT-991A has no menu tree)."""
    return tuple(f"EX{n:03d}" for n in range(lo, hi + 1))


# Sections that mean the same thing on every radio. Mode/menu sections come
# from each radio's Group list; these cut across the menu tree.
SECTION_HELP = {
    "ssb": "SSB mode menu",
    "am": "AM mode menu",
    "fm": "FM mode menu",
    "data": "DATA/PSK mode menu",
    "rtty": "RTTY mode menu",
    "cw": "CW mode menu",
    "keyer": "CW keyer and memories",
    "agc": "AGC mode and per-mode AGC delays",
    "dvs": "voice memory (DVS) levels",
    "general": "general operation menu",
    "rx-dsp": "RX DSP menu (contour, APF, notch width)",
    "tx-audio": "TX audio / parametric EQ",
    "tx": "TX general menu + RF power, mic gain, processor, VOX",
    "tuning": "dial and channel steps",
    "display": "display and scope",
    "rx": "RX front panel: preamp, attenuator, RF gain, AGC, NB, NR, notch",
    "tuner": "antenna tuner on/off and TUNER SELECT",
    "power": "RF power and per-band max power",
    "vfo": "VFO A and B frequency, mode, width, split (only captured with --with-vfo)",
    "memories": "memory channels (only captured with --with-memories)",
}

CORE_SECTIONS = {
    "vfo": ("MD0", "FA", "NA0", "SH0", "MD1", "FB", "NA1", "SH1", "ST"),
    "rx": ("PA0", "RA0", "RG0", "GT0", "NB0", "NR0", "BC0"),
    "tx": ("PC", "MG", "PR0", "VX"),
    "agc": ("GT0",),
    "tuner": ("AC",),
    "power": ("PC",),
}

# Cross-cutting sections picked out of the menu by label, so they stay right
# on every radio without hand-maintained addresses.
LABEL_SECTIONS = {
    "agc": r"\bAGC\b",
    "tuner": r"^TUNER SELECT$",
    "power": r"\bPWR$|MAX POWER",
}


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
    groups: tuple = ()  # Group, in menu order
    core: tuple = tuple(NEWCAT_CORE)
    memories: tuple = ()  # memory channel numbers, see channels()
    holdoff: float = 0.0  # seconds the radio stays deaf after answering "?;"

    def labels(self):
        return {k: label for k, (label, _) in self.menus.items()}

    def memory_keys(self):
        return [MEMORY + ch for ch in self.memories]

    def memory_label(self, key):
        ch = key[len(MEMORY):]
        if ch.startswith("P"):
            return f"PMS {ch}"
        n = int(ch)
        if n > 99:  # FT-991A: 100-117 are the PMS pairs
            return f"Memory {ch} (PMS P-{(n - 100) // 2 + 1}{'LU'[n % 2]})"
        return f"Memory {ch}"

    def group(self, key):
        return next((g for g in self.groups if any(fnmatch.fnmatchcase(key, p) for p in g.patterns)), None)

    def heading(self, key):
        """Heading for KEY's block in a TOML file."""
        core = {c.key: c for c in self.core}
        if is_memory(key):
            return "Memory channels  (@memories)"
        if key in core:
            if core[key].vfo:
                return "VFO A / B: frequency, mode, width, split  (@vfo)"
            return "Front panel  (@rx, @tx, @tuner, @power)"
        if g := self.group(key):
            return f"{g.title}  (@{g.section})"
        return "Menu items not in the CAT manual"

    def sections(self):
        """Built-in sections: name -> (description, key patterns)."""
        out = {}
        for g in self.groups:
            out.setdefault(g.section, []).extend(g.patterns)
        for name, core_keys in CORE_SECTIONS.items():
            out.setdefault(name, []).extend(core_keys)
        if self.memories:
            out["memories"] = self.memory_keys()
        for name, rx in LABEL_SECTIONS.items():
            hits = [k for k, (label, _) in self.menus.items() if re.search(rx, label)]
            out.setdefault(name, []).extend(k for k in hits if k not in out[name])
        return {name: (SECTION_HELP.get(name, ""), tuple(pats)) for name, pats in out.items()}

    def tuner_select_keys(self):
        """The TUNER SELECT menu item(s). Changing one makes the radio turn the
        tuner (AC) off, and AC writes are refused while it switches over."""
        return {k for k, (label, _) in self.menus.items() if label == "TUNER SELECT"}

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
        memories=channels(99),
        # Same tree as the radio's MENU screen: EX P1 P2 = menu > sub-menu.
        groups=(
            Group("ssb", "RADIO SETTING > MODE SSB", ("EX0101*",)),
            Group("am", "RADIO SETTING > MODE AM", ("EX0102*",)),
            Group("fm", "RADIO SETTING > MODE FM", ("EX0103*",)),
            Group("data", "RADIO SETTING > MODE PSK/DATA", ("EX0104*",)),
            Group("rtty", "RADIO SETTING > MODE RTTY", ("EX0105*",)),
            Group("data", "RADIO SETTING > ENC/DEC PSK", ("EX0106*",)),
            Group("rtty", "RADIO SETTING > ENC/DEC RTTY", ("EX0107*",)),
            Group("cw", "CW SETTING > MODE CW", ("EX0201*",)),
            Group("keyer", "CW SETTING > KEYER", ("EX0202*",)),
            Group("cw", "CW SETTING > DECODE CW", ("EX0203*",)),
            Group("general", "OPERATION SETTING > GENERAL", ("EX0301*",)),
            Group("rx-dsp", "OPERATION SETTING > RX-DSP", ("EX0302*",)),
            Group("tx-audio", "OPERATION SETTING > TX AUDIO", ("EX0303*",)),
            Group("tx", "OPERATION SETTING > TX GENERAL", ("EX0304*",)),
            Group("tuning", "OPERATION SETTING > TUNING", ("EX0305*",)),
            Group("display", "DISPLAY SETTING > DISPLAY", ("EX0401*",)),
            Group("display", "DISPLAY SETTING > SCOPE", ("EX0402*",)),
            Group("display", "DISPLAY SETTING > EXT-MONITOR", ("EX0403*",)),
        ),
    ),
    # EX P1 -- 3 digits; manual: 001-153 (087 RADIO ID has no value)
    "ft991a": Radio(
        "FT-991A", frozenset({"0670", "0570"}),
        (Level(3, 170, 5),),
        protected=frozenset({"EX031", "EX032", "EX033", "EX039", "EX087"}),
        menus=MENUS["ft991a"],
        memories=channels(117, pms=False),  # 100-117 are the PMS pairs
        # The FT-991A menu is one flat list; these blocks (and their titles) are
        # rigconf's, following the order the items come in.
        groups=(
            Group("agc", "AGC", keys(1, 3)),
            Group("display", "DISPLAY", keys(4, 9)),
            Group("dvs", "DVS", keys(10, 11)),
            Group("keyer", "KEYER", keys(12, 22)),
            Group("general", "GENERAL", keys(23, 40)),
            Group("am", "MODE AM", keys(41, 49)),
            Group("cw", "MODE CW", keys(50, 61)),
            Group("data", "MODE DATA", keys(62, 73)),
            Group("fm", "MODE FM / C4FM", keys(74, 91)),
            Group("rtty", "MODE RTTY", keys(92, 101)),
            Group("ssb", "MODE SSB", keys(102, 110)),
            Group("rx-dsp", "RX DSP", keys(111, 114)),
            Group("display", "SCOPE", keys(115, 118)),
            Group("tx-audio", "TX AUDIO", keys(119, 136)),
            Group("tx", "TX GENERAL", keys(137, 149)),
            Group("general", "WIRES-X", keys(150, 153)),
        ),
    ),
    # EX P1 P2 -- 2 digits each; manual: 0101-1803
    "ft891": Radio(
        "FT-891", frozenset({"0650"}),
        (Level(2, 20, 2), Level(2, 30, 3)),
        protected=frozenset({"EX0506", "EX0507", "EX0508", "EX0517", "EX1701", "EX1801", "EX1802", "EX1803"}),
        menus=MENUS["ft891"],
        memories=channels(99),
        holdoff=1.2,  # measured: deaf at 500 ms after "?;", listening again by 1000 ms
        # EX P1 = the radio's menu group.
        groups=(
            Group("agc", "AGC", ("EX01*",)),
            Group("display", "DISPLAY", ("EX02*",)),
            Group("dvs", "DVS", ("EX03*",)),
            Group("keyer", "KEYER", ("EX04*",)),
            Group("general", "GENERAL", ("EX05*",)),
            Group("am", "MODE AM", ("EX06*",)),
            Group("cw", "MODE CW", ("EX07*",)),
            Group("data", "MODE DAT", ("EX08*",)),
            Group("fm", "MODE FM", ("EX09*",)),
            Group("rtty", "MODE RTTY", ("EX10*",)),
            Group("ssb", "MODE SSB", ("EX11*",)),
            Group("rx-dsp", "RX DSP", ("EX12*",)),
            Group("display", "SCOPE", ("EX13*",)),
            Group("tuning", "TUNING", ("EX14*",)),
            Group("tx-audio", "TX AUDIO", ("EX15*",)),
            Group("tx", "TX GNRL", ("EX16*",)),
        ),
    ),
}


def normalize(key, value):
    """Map a value as read to the value that would be written to get it back.

    Some newcat answers don't round-trip:
      GT0 reads 4/5/6 (AUTO-FAST/MID/SLOW) but only 4 (AUTO) can be set.
      AC reads xx2 while a tuning cycle runs; writing that starts a tune
      (i.e. transmits), so it's recorded as tuner ON.
      MT (memory channel) reads 0/1 for VFO/memory where a write needs 0,
      and its 12-character tag arrives without its trailing spaces.
    """
    if is_memory(key) and len(value) >= MEM_TAG:
        return value[:MEM_P7] + "0" + value[MEM_P7 + 1:MEM_TAG] + value[MEM_TAG:].ljust(12)[:12]
    if key == "GT0" and value in ("5", "6"):
        return "4"
    if key == "AC" and value.endswith("2"):
        return value[:-1] + "1"
    return value


# Offsets in an MT value (after the channel number): frequency 0-8,
# clarifier 9-13, RX/TX clar 14-15, mode 16, VFO/memory 17, tone 18,
# fixed 19-20, shift 21, tag on/off 22, tag 23-34.
MEM_P7 = 17
MEM_TAG = 23


def tuner_off(value):
    """AC value with the tuner off, e.g. 001 -> 000."""
    return value[:-1] + "0"


def get(name):
    try:
        return RADIOS[name]
    except KeyError:
        raise SystemExit(f"unknown radio {name!r}; known: {', '.join(RADIOS)}")
