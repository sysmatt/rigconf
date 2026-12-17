"""Config, discovered item lists, profiles and snapshots -- all small TOML files.

Layout (RIGCONF_HOME overrides both roots, handy for testing):

    ~/.config/rigconf/config.toml
    ~/.config/rigconf/<rig>/items.toml           from `rigconf discover`
    ~/.config/rigconf/<rig>/profiles/<name>.toml
    ~/.local/state/rigconf/<rig>/snapshots/<timestamp>.toml
"""

import datetime
import json
import os
import re
import tomllib
from pathlib import Path

KEEP_SNAPSHOTS = 50


def config_root():
    if home := os.environ.get("RIGCONF_HOME"):
        return Path(home)
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "rigconf"


def state_root():
    if home := os.environ.get("RIGCONF_HOME"):
        return Path(home) / "state"
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "rigconf"


def config_path():
    return config_root() / "config.toml"


def load_config():
    path = config_path()
    if not path.exists():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


# `rigconf setup` edits config.toml as text, so the user's comments, ordering
# and sections survive. It only ever appends a [rigs.NAME] table or changes the
# baud line inside one.

CONFIG_HEADER = """\
# rigconf configuration. `rigconf setup` adds the radios it finds; edit freely.
#
# Rig names are what you pass to -r. Rename one to something more meaningful
# if you like: do it before running `rigconf discover` on it, or also rename
# its folder next to this file. Without -r, rigconf uses the only connected rig.
"""


def _rig_header(name):
    return re.compile(rf'^\[\s*rigs\s*\.\s*(?:"{re.escape(name)}"|{re.escape(name)})\s*\]\s*$', re.M)


def add_rig(text, name, radio, port, baud):
    if not text.strip():
        text = CONFIG_HEADER
    block = (
        f"[rigs.{name}]\n"
        f'radio = "{radio}"\n'
        f"port  = {_q(port)}\n"
        f"baud  = {baud:<6}  # found by setup; matches the radio's CAT RATE menu\n"
    )
    return text.rstrip("\n") + "\n\n" + block


def set_rig_baud(text, name, baud):
    """Change the baud line in [rigs.NAME]; None if the table can't be found."""
    m = _rig_header(name).search(text)
    if not m:
        return None
    end = re.compile(r"^\s*\[", re.M).search(text, m.end())
    end = end.start() if end else len(text)
    body = text[m.end() : end]
    new, n = re.subn(r"^(\s*baud\s*=\s*)\d+", rf"\g<1>{baud}", body, count=1, flags=re.M)
    if not n:
        new = f"\nbaud = {baud}" + body
    return text[: m.end()] + new + text[end:]


def save_config_text(text):
    tomllib.loads(text)  # never write a config we couldn't read back
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _q(s):
    # A JSON string is a valid TOML basic string for anything we store.
    return json.dumps(s, ensure_ascii=False)


def write_settings(path, header, meta, settings, labels=None, heading=None):
    """Write a [meta] + [settings] TOML file meant to be read and edited by hand.

    Each value gets its label as a trailing comment, and HEADING(key), if
    given, splits the settings into commented blocks (one per radio menu).
    """
    labels = labels or {}
    lines = [f"# {line}".rstrip() for line in header.splitlines()]
    lines += ["", "[meta]"]
    lines += [f"{k} = {_q(v)}" for k, v in meta.items()]
    lines += ["", "[settings]"]
    width = max((len(f"{k} = {_q(v)}") for k, v in settings.items()), default=0)
    current = None
    for key, value in settings.items():
        if heading and (title := heading(key)) != current:
            current = title
            lines += ["", f"# --- {title} ---"]
        line = f"{key} = {_q(value)}"
        if label := labels.get(key):
            line = f"{line:<{width}}  # {label}"
        lines.append(line)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n")
    tmp.replace(path)


def read_settings(path):
    with Path(path).open("rb") as f:
        data = tomllib.load(f)
    return data.get("meta", {}), {k: str(v) for k, v in data.get("settings", {}).items()}


# Item lists use the same file shape; the "value" of each key is its label.

ICON_TYPES = (".png", ".svg", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".ico")


def icons_dir(rig):
    return config_root() / rig / "icons"


def add_icon(rig, src):
    """Copy image SRC into RIG's icons folder; returns its file name there.
    A file with the same name and contents is reused; a different one with
    the same name gets -1, -2... added."""
    src = Path(src)
    folder = icons_dir(rig)
    if src.parent.resolve() == folder.resolve():
        return src.name
    data = src.read_bytes()
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "-", src.stem).strip("-.") or "icon"
    n = 0
    while True:
        name = f"{stem}-{n}{src.suffix.lower()}" if n else f"{stem}{src.suffix.lower()}"
        path = folder / name
        if not path.exists():
            path.write_bytes(data)
            return name
        if path.read_bytes() == data:
            return name
        n += 1


def items_path(rig):
    return config_root() / rig / "items.toml"


def load_items(rig):
    path = items_path(rig)
    if not path.exists():
        raise SystemExit(f"no item list for {rig!r} yet -- run `rigconf discover` first")
    return read_settings(path)[1]


def profile_path(rig, name):
    p = Path(name)
    if p.suffix == ".toml" or "/" in name:
        return p
    return config_root() / rig / "profiles" / f"{name}.toml"


def list_profiles(rig):
    d = config_root() / rig / "profiles"
    return sorted(d.glob("*.toml")) if d.exists() else []


def snapshot_dir(rig):
    return state_root() / rig / "snapshots"


def write_snapshot(rig, meta, settings, labels, heading=None):
    d = snapshot_dir(rig)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = d / f"{stamp}.toml"
    write_settings(
        path,
        "Values the radio had before an apply. `rigconf undo` writes them back.",
        meta,
        settings,
        labels,
        heading,
    )
    for old in sorted(d.glob("*.toml"))[:-KEEP_SNAPSHOTS]:
        old.unlink()
    return path


def latest_snapshot(rig):
    d = snapshot_dir(rig)
    snaps = sorted(d.glob("*.toml")) if d.exists() else []
    return snaps[-1] if snaps else None


# The GUI's own state: the last rig picked and each rig's tile grid.

GUI_HEADER = """\
# rigconf-gui's layout. It rewrites this file when you move tiles around, but
# it's fine to edit (with the GUI closed) or delete.
#
# [defaults]: tile size in pixels, and the grid size for a rig seen for the
# first time. [grid."RIG"]: that rig's grid; [grid."RIG".tiles]: each
# profile's [row, column], counted from 0 at the top left.
"""


def gui_path():
    return config_root() / "gui.toml"


def load_gui():
    path = gui_path()
    if not path.exists():
        return {}
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def save_gui(state):
    lines = [GUI_HEADER.rstrip("\n"), ""]
    if state.get("last_rig"):
        lines.append(f"last_rig = {_q(state['last_rig'])}")
    defaults = state.get("defaults") or {}
    if defaults:
        lines += ["", "[defaults]"]
        lines += [f"{k} = {int(v)}" for k, v in defaults.items()]
    for rig, grid in (state.get("grid") or {}).items():
        lines += ["", f"[grid.{_q(rig)}]", f"rows = {int(grid['rows'])}", f"cols = {int(grid['cols'])}"]
        lines += ["", f"[grid.{_q(rig)}.tiles]"]
        for name, (r, c) in (grid.get("tiles") or {}).items():
            lines.append(f"{_q(name)} = [{int(r)}, {int(c)}]")
    # Button order from before the grid, kept until each rig's grid is made.
    order = {r: n for r, n in (state.get("order") or {}).items() if r not in (state.get("grid") or {})}
    if order:
        lines += ["", "[order]"]
        lines += [f"{_q(rig)} = [{', '.join(_q(n) for n in names)}]" for rig, names in order.items()]
    text = "\n".join(lines) + "\n"
    tomllib.loads(text)
    path = gui_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text)
    tmp.replace(path)
