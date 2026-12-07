"""What a setting's raw CAT value means, e.g. EX030105 "1" -> "EXT1".

Menu items are read from the manuals' value column (values.py), which comes
in a handful of shapes:

    0: INT 1: EXT1 2: EXT2 3: EXT3                    a list
    00: OFF 01: 100 Hz ~ 19: 1000 Hz (50 Hz steps)    a list with a stepped run
    20 ~ 4000 msec (P4= 0020 ~ 4000, 20 msec/step)    a plain range with a unit
    2.5 ~ 4.5 (P4 = 25 ~ 45)                          a range sent scaled

Front-panel settings come from the command tables, written out below. When a
value can't be read with confidence the answer is None and only the menu name
is shown; a wrong meaning would be worse than none.
"""

import re
from functools import lru_cache

from .values import VALUES

OFF_ON = {"0": "OFF", "1": "ON"}

# The CAT manuals' command pages, per radio. AC is handled in describe().
CORE = {
    "ftdx10": {
        "MD0": {"1": "LSB", "2": "USB", "3": "CW-U", "4": "FM", "5": "AM", "6": "RTTY-L", "7": "CW-L",
                "8": "DATA-L", "9": "RTTY-U", "A": "DATA-FM", "B": "FM-N", "C": "DATA-U", "D": "AM-N",
                "E": "PSK", "F": "DATA-FM-N"},
        "PA0": {"0": "IPO", "1": "AMP 1", "2": "AMP 2"},
        "RA0": {"0": "OFF", "1": "6 dB", "2": "12 dB", "3": "18 dB"},
        "PR0": {"1": "OFF", "2": "ON"},
    },
    "ft991a": {
        "MD0": {"1": "LSB", "2": "USB", "3": "CW-U", "4": "FM", "5": "AM", "6": "RTTY-LSB", "7": "CW-L",
                "8": "DATA-LSB", "9": "RTTY-USB", "A": "DATA-FM", "B": "FM-N", "C": "DATA-USB", "D": "AM-N",
                "E": "C4FM"},
        "PA0": {"0": "IPO", "1": "AMP 1", "2": "AMP 2"},
        "RA0": OFF_ON,
        "PR0": {"1": "OFF", "2": "ON"},
    },
    "ft891": {
        # The manual calls 1/2 both "SSB" (and 3/7 both "CW"): the sideband
        # follows the mode's BFO menu setting.
        "MD0": {"1": "SSB", "2": "SSB", "3": "CW", "4": "FM", "5": "AM", "6": "RTTY", "7": "CW", "8": "DATA",
                "9": "RTTY", "B": "FM-N", "C": "DATA", "D": "AM-N"},
        "PA0": {"0": "IPO", "1": "AMP"},
        "RA0": OFF_ON,
        "PR0": OFF_ON,
    },
}
COMMON = {
    "GT0": {"0": "OFF", "1": "FAST", "2": "MID", "3": "SLOW", "4": "AUTO", "5": "AUTO-FAST", "6": "AUTO-MID",
            "7": "AUTO-SLOW"},
    "NB0": OFF_ON,
    "NR0": OFF_ON,
    "BC0": OFF_ON,
    "NA0": OFF_ON,
    "VX": OFF_ON,
    "NA1": OFF_ON,
    "ST": OFF_ON,
}
SAME_AS = {"MD1": "MD0", "FB": "FA"}  # VFO-B reads like VFO-A

# Modes as the memory commands (MT) list them; the FTDX10 uses its MD table.
_MEM_MODES = {"1": "LSB", "2": "USB", "3": "CW", "4": "FM", "5": "AM", "6": "RTTY-LSB", "7": "CW-R",
              "8": "DATA-LSB", "9": "RTTY-USB", "B": "FM-N", "C": "DATA-USB", "D": "AM-N"}
MEMORY_MODES = {
    "ftdx10": CORE["ftdx10"]["MD0"],
    "ft991a": {**_MEM_MODES, "A": "DATA-FM", "E": "C4FM"},
    "ft891": _MEM_MODES,
}
MEMORY_TONES = {"1": "CTCSS ENC/DEC", "2": "CTCSS ENC", "3": "DCS ENC/DEC", "4": "DCS ENC"}

# The 50 CTCSS tones, in the radios' order (00-49).
CTCSS = (
    "67.0 69.3 71.9 74.4 77.0 79.7 82.5 85.4 88.5 91.5 94.8 97.4 100.0 103.5 107.2 110.9 114.8 118.8 "
    "123.0 127.3 131.8 136.5 141.3 146.2 151.4 156.7 159.8 162.2 165.5 167.9 171.3 173.8 177.3 179.9 "
    "183.5 186.2 189.9 192.8 196.6 199.5 203.5 206.5 210.7 218.1 225.7 229.1 233.6 241.8 250.3 254.1"
).split()
assert len(CTCSS) == 50

PAIR = re.compile(r"(?:^|(?<=\s))(\d{1,4})\s?:\s+")
NUM = re.compile(r"[-+]?\d+(?:\.\d+)?")
UNIT = re.compile(r"\b(msec|ms|sec|min|kHz|Hz|dB|h)\b")
RUN_END = re.compile(r"(?<=\S)\s+[~-]$")  # "100 Hz ~": a run continues to the next code
PARAM = re.compile(r"\(P\d\s?=\s?([^)]*)\)")
STEPS = re.compile(r"\s*\([^)]*steps?\)")  # "(50 Hz steps)", "(10 Hz/steps)"


def describe(radio, key, value):
    """Meaning of VALUE for KEY on RADIO (a radios.RADIOS key), or None."""
    key = SAME_AS.get(key, key)
    if key.startswith("MT") and len(key) == 5:
        return memory(radio, value)
    if key == "AC" and value:
        return {"0": "OFF", "1": "ON", "2": "TUNING"}.get(value[-1])
    if key == "FA" and value.isdigit():
        return frequency(value)
    if key == "PC" and value.isdigit():
        return f"{int(value)} W"
    table = CORE.get(radio, {}).get(key) or COMMON.get(key)
    if table:
        return table.get(value)
    desc = VALUES.get(radio, {}).get(key)
    if desc is None:
        return None
    return _menu_meaning(desc, value)


def frequency(value):
    """'014074000' -> '14.074 MHz'."""
    mhz = f"{int(value) / 1e6:.6f}".rstrip("0")
    return mhz + "0" * (3 - len(mhz.split(".")[1])) + " MHz"


def memory(radio, value):
    """A memory channel's MT value -> '14.074 MHz DATA-U "FT8 20"'."""
    if not value:
        return "empty"
    if len(value) < 23 or not value[:9].isdigit():
        return None
    parts = [frequency(value[:9]), MEMORY_MODES.get(radio, {}).get(value[16], f"mode {value[16]}")]
    if "1" in value[14:16] and value[10:14].strip("0"):
        parts.append(f"clar {value[9]}{int(value[10:14])} Hz")
    if tone := MEMORY_TONES.get(value[18]):
        parts.append(tone)
    if shift := {"1": "+ shift", "2": "- shift"}.get(value[21]):
        parts.append(shift)
    if tag := value[23:].strip():
        parts.append(f'"{tag}"')
    return " ".join(parts)


def allowed(radio, key):
    """The manual's text for KEY's values, e.g. '0: INT 1: EXT1 2: EXT2 3: EXT3'."""
    key = SAME_AS.get(key, key)
    if key in COMMON or key in CORE.get(radio, {}):
        table = CORE.get(radio, {}).get(key) or COMMON[key]
        return " ".join(f"{k}: {v}" for k, v in table.items())
    return VALUES.get(radio, {}).get(key)


def _menu_meaning(desc, value):
    if "67.0" in desc and "254.1" in desc:
        n = _int(value)
        return f"{CTCSS[n]} Hz" if n is not None and 0 <= n < 50 else None
    table = _table(desc)
    if table:
        n = _int(value)
        return table.get(n) if n is not None else None
    return _range(desc, value)


def _int(value):
    try:
        return int(value)
    except ValueError:
        return None


@lru_cache(maxsize=None)
def _table(desc):
    """{code: meaning} for a list-shaped value column, else None."""
    text = PARAM.sub("", desc).strip()
    matches = list(PAIR.finditer(text))
    if not matches:
        return None
    pairs = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        pairs.append((int(m.group(1)), text[m.end():end].strip()))

    # A unit or "(50 Hz steps)" printed once at the end belongs to every entry.
    steps = re.search(r"\s*\(\d[^)]*steps?\)$", pairs[-1][1])
    if steps:
        pairs[-1] = (pairs[-1][0], pairs[-1][1][: steps.start()].strip())
    unit = None
    m = re.search(r"\s*\((Hz|kHz|sec|min)\)$", pairs[-1][1])
    if m:
        unit = m.group(1)
        pairs[-1] = (pairs[-1][0], pairs[-1][1][: m.start()].strip())
    else:
        m = re.fullmatch(r"([\d.]+)\s*(Hz|kHz|sec|msec|min)", pairs[-1][1])
        if m and all(re.fullmatch(r"[\d.]+(\s*[~-])?", t) for _, t in pairs[:-1] if t not in ("OFF",)):
            unit = m.group(2)
    if unit:
        pairs = [(c, f"{t} {unit}" if re.fullmatch(r"[\d.]+", t) else t) for c, t in pairs]

    table = {}
    for i, (code, text) in enumerate(pairs):
        if RUN_END.search(text) and i + 1 < len(pairs):
            start = RUN_END.sub("", text)
            stop_code, stop = pairs[i + 1]
            table[code] = start
            table.update(_run(code, start, stop_code, stop))
        else:
            table.setdefault(code, text)
    return table


def _run(a, start, b, stop):
    """Fill the codes between A ("100 Hz") and B ("1000 Hz") if the step is even."""
    na, nb = NUM.search(start), NUM.search(stop)
    if not na or not nb or b <= a + 1:
        return {}
    va, vb = float(na.group()), float(nb.group())
    step = (vb - va) / (b - a)
    if abs(step * 100 - round(step * 100)) > 1e-6:  # e.g. CTCSS tones: not a run
        return {}
    decimals = max(len(s.split(".")[1]) if "." in s else 0 for s in (na.group(), nb.group()))
    sa, sb = na.group(), nb.group()
    width = len(sb) if sb.startswith("0") or (sa.startswith("0") and len(sa) == len(sb)) else 0
    out = {}
    for code in range(a + 1, b):
        v = va + (code - a) * step
        num = f"{v:.{decimals}f}".zfill(width)
        out[code] = stop[: nb.start()] + num + stop[nb.end():]
    return out


def _range(desc, value):
    """Meaning for a plain range: the number with its unit, scaled if needed."""
    n = _int(value)
    if n is None:
        return None
    if n == 0 and "OFF" in desc:
        return "OFF"
    shown = STEPS.sub("", PARAM.sub("", desc))
    unit = UNIT.findall(shown)
    nums = NUM.findall(shown)
    param = PARAM.search(desc)
    scaled = False
    if param and len(nums) >= 2:
        pnums = NUM.findall(param.group(1).split(",")[0])  # not the ", 10 msec/step" part
        lo, hi = float(nums[0]), float(nums[-1])
        plo, phi = (float(pnums[0]), float(pnums[-1])) if len(pnums) >= 2 else (lo, hi)
        if (plo, phi) != (lo, hi) and phi != plo:
            v = lo + (n - plo) * (hi - lo) / (phi - plo)
            decimals = max(len(s.split(".")[1]) if "." in s else 0 for s in nums)
            text = f"{v:.{decimals}f}"
            scaled = True
    if not scaled:
        text = f"{n:+d}" if "+" in shown else str(n)
    if not unit and not scaled:
        return None  # the value already says it all
    return f"{text} {unit[-1]}" if unit else text
