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


def load_config():
    path = config_root() / "config.toml"
    if not path.exists():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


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
