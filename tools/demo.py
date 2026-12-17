"""Try rigconf without a radio: pretend radios, sample profiles, then the GUI.

    python3 tools/demo.py                  # open rigconf-gui on the demo rigs
    python3 tools/demo.py -- -r ft-dx10 apply ft8   # or run a rigconf command
    python3 tools/demo.py --held ft-891    # show ft-891 as held ("in use by sleep")
    python3 tools/demo.py --fresh          # start over with the sample profiles

An FTDX10 ("ft-dx10") and an FT-891 ("ft-891") are simulated on
pseudo-terminals, using the same fake radio as the tests. Everything lives in
~/.cache/rigconf-demo (or --home DIR), never in your real ~/.config/rigconf.
Profiles, the tile layout and icons are kept between runs; the radios start
from the same settings each time.

The pretend radios only exist while this script runs, which is why the GUI
or the command runs inside it.
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from rigconf import radios, store  # noqa: E402
from tests.fake_radio import FakeRadio  # noqa: E402

CORE = {
    "MD0": "2", "FA": "014074000", "NA0": "0", "SH0": "012", "FB": "007074000", "ST": "0",
    "PC": "100", "AC": "001", "PA0": "1", "RA0": "0", "GT0": "2", "RG0": "255",
    "NB0": "0", "NR0": "0", "BC0": "0", "PR0": "1", "MG": "050", "VX": "0",
}
MEMORY = {  # an MT value: frequency, clarifier, mode, ..., 12-character tag
    "MT001": "014074000+000000C000000FT8 20      ",
    "MT002": "007074000+000000C000000FT8 40      ",
    "MT003": "003573000+000000C000000FT8 80      ",
    "MT010": "014200000+0000002000000SSB 20      ",
}
RIGS = {"ft-dx10": ("ftdx10", "0761"), "ft-891": ("ft891", "0650")}


def radio_state(model):
    """Every menu item the CAT manual lists, set to 0, plus the front panel."""
    state = {key: "0" * digits for key, (_, digits) in radios.RADIOS[model].menus.items()}
    state.update(CORE)
    if model == "ftdx10":
        state.update({"MD1": "2", "NA1": "0", "SH1": "012", "EX030105": "0"})
    return state


def start_radios():
    out = {}
    for name, (model, rid) in RIGS.items():
        r = FakeRadio(radio_state(model), rid=rid)
        r.memories.update(MEMORY)
        out[name] = r
    return out


def write_config(home, rigs):
    lines = ["# rigconf demo: pretend radios from tools/demo.py; the ports change every run.", ""]
    for name, r in rigs.items():
        lines += [f"[rigs.{name}]", f'radio = "{RIGS[name][0]}"', f'port = "{r.port}"', "timeout = 0.2", ""]
    (home / "config.toml").write_text("\n".join(lines))


def seed(home, rigs):
    """Scan the pretend radios and capture some sample profiles."""
    from rigconf import engine
    from rigconf.cli import main as cli

    def run(*args):
        cli(list(args))

    def meta(rig, name, **kw):
        engine.set_profile_meta(engine.rig_from_config(rig), name, **kw)

    dx10 = rigs["ft-dx10"].state
    run("-r", "ft-dx10", "discover")
    run("-r", "ft-891", "discover")

    run("-r", "ft-dx10", "capture", "hexbeam", "-m", "hexbeam, internal tuner, 100 W")
    meta("ft-dx10", "hexbeam", button="Hexbeam\n20m", color="#43a047", icon="emoji:📡")

    dx10.update({"EX030105": "1", "AC": "001", "PC": "050"})
    run("-r", "ft-dx10", "capture", "dipole", "--only", "@tuner,@power", "-m", "dipole via external tuner, 50 W")
    meta("ft-dx10", "dipole", color="#1e88e5", icon="emoji:📶", tooltip="Dipole: EXT1 tuner, 50 W")

    dx10.update({"MD0": "C", "FA": "014074000", "PC": "035", "PR0": "1"})
    run("-r", "ft-dx10", "capture", "ft8", "--only", "@data,@vfo,@power")
    meta("ft-dx10", "ft8", button="FT8 20m", color="#fb8c00", tooltip="DATA-U on 14.074, 35 W")

    run("-r", "ft-dx10", "capture", "chans", "--only", "@memories")
    meta("ft-dx10", "chans", button="Memory channels", icon="emoji:🗂️", icon_only=True)

    dx10.update({"MD0": "3", "FA": "014030000", "PC": "100", "EX030105": "0"})
    run("-r", "ft-dx10", "capture", "contest-cw", "--only", "@cw,@keyer,@vfo,@power")

    run("-r", "ft-891", "capture", "portable", "-m", "battery: 10 W")
    rigs["ft-891"].state["PC"] = "010"
    run("-r", "ft-891", "capture", "qrp", "--only", "@power")
    meta("ft-891", "qrp", button="QRP 10 W", color="#8e24aa", icon="emoji:🔋")

    store.save_gui({
        "last_rig": "ft-dx10",
        "defaults": {"tile": 96, "rows": 3, "cols": 4},
        "grid": {
            "ft-dx10": {"rows": 3, "cols": 4, "tiles": {
                "hexbeam": [0, 0], "dipole": [0, 1], "ft8": [0, 2], "contest-cw": [1, 0], "chans": [2, 3]}},
            "ft-891": {"rows": 2, "cols": 3, "tiles": {"portable": [0, 0], "qrp": [0, 1]}},
        },
    })

    # Back to where the radios start, so clicking a tile has something to change.
    for name, r in rigs.items():
        r.state.clear()
        r.state.update(radio_state(RIGS[name][0]), ID=RIGS[name][1], AI="0")
        r.writes.clear()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--home", type=Path, default=Path.home() / ".cache" / "rigconf-demo",
                    help="where the demo's config and profiles live (default: %(default)s)")
    ap.add_argument("--fresh", action="store_true", help="delete the demo folder and start over")
    ap.add_argument("--held", metavar="RIG", action="append", default=[],
                    help="make RIG look held by another program (as if WSJT-X had it open)")
    ap.add_argument("command", nargs=argparse.REMAINDER, help="a rigconf command to run instead of the GUI")
    args = ap.parse_args()

    home = args.home.expanduser().resolve()
    if args.fresh and home.exists():
        shutil.rmtree(home)
    home.mkdir(parents=True, exist_ok=True)
    os.environ["RIGCONF_HOME"] = str(home)

    rigs = start_radios()
    write_config(home, rigs)
    if not store.items_path("ft-dx10").exists():
        print(f"Setting up the demo in {home} …")
        seed(home, rigs)

    holders = []
    for name in args.held:
        port = rigs[name].port
        holders.append(subprocess.Popen(["sleep", "infinity"], stdin=open(port, "rb")))

    print(f"Demo rigs: {', '.join(RIGS)}  (config and profiles in {home})")
    try:
        command = [a for a in args.command if a != "--"]
        if command:
            from rigconf.cli import main as cli
            return cli(command) or 0
        from rigconf.gui import main as gui
        return gui([sys.argv[0]])
    finally:
        for p in holders:
            p.terminate()
        for r in rigs.values():
            r.close()


if __name__ == "__main__":
    sys.exit(main())
