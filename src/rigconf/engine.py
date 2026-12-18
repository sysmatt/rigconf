"""What rigconf does, without the printing: shared by the CLI and the GUI.

Functions here return results instead of printing them. Anything long-running
takes a Reporter, which receives progress and warnings; the CLI's reporter
writes them to the terminal and the GUI's feeds a progress bar.

Errors that the user has to act on are raised as SystemExit with a message, as
in the rest of rigconf; CatError and OSError come from the radio and port.
"""

import fnmatch
import os
import re
import time
from dataclasses import dataclass, field

from . import detect, meanings, radios, sections, store
from .cat import CatError, Rig, Unsupported


class Reporter:
    """Receives progress and warnings from long-running work. Does nothing by default."""

    def progress(self, done, total, what):
        """DONE of TOTAL steps of WHAT finished; TOTAL is None when unknown."""

    def warn(self, msg):
        pass


QUIET = Reporter()


# --- rigs -------------------------------------------------------------------

@dataclass
class RigConf:
    name: str
    radio: str
    port: str
    baud: int = 38400
    timeout: float = 0.5
    stopbits: int = 1
    rts: bool = False
    dtr: bool = False
    holdoff: float = None  # None: the radio model's default
    sections: dict = field(default_factory=dict)  # name -> (description, patterns)

    @property
    def model(self):
        return radios.get(self.radio)

    def open(self):
        # Two programs talking CAT on one port garble each other's replies.
        if users := detect.port_users(self.port):
            raise SystemExit(f"{self.port} is in use by {', '.join(users)}; close it first")
        holdoff = self.model.holdoff if self.holdoff is None else self.holdoff
        return Rig(self.port, self.baud, self.timeout, self.stopbits, self.rts, self.dtr, holdoff)


def rig_from_config(name, cfg=None, overrides=None):
    """RigConf for configured rig NAME (None: an ad-hoc rig), with OVERRIDES
    (radio/port/baud) on top. Asks the radio what it is if the model isn't known."""
    cfg = store.load_config() if cfg is None else cfg
    settings = dict(cfg.get("rigs", {}).get(name, {})) if name else {}
    settings.pop("sections", None)
    settings.update({k: v for k, v in (overrides or {}).items() if v})
    if "port" not in settings:
        raise SystemExit(f"rig {name!r} has no port in {store.config_path()}")
    if "radio" not in settings:
        try:
            found = detect.probe(settings["port"], [settings["baud"]] if "baud" in settings else detect.BAUDS)
        except OSError as e:
            raise SystemExit(f"serial error: {e}")
        if found is None:
            raise SystemExit(f"no radio answered on {settings['port']} (is it on, and is this its CAT port?)")
        baud, rid = found
        if rid not in detect.MODELS:
            raise SystemExit(f"radio on {settings['port']} identifies as ID{rid}, which rigconf doesn't support")
        settings.setdefault("baud", baud)
        settings["radio"] = detect.MODELS[rid][0]
    radio = radios.get(settings["radio"])
    name = name or detect.default_name(settings["radio"])
    return RigConf(name=name, **settings, sections=sections.for_rig(radio, cfg, name))


@dataclass
class RigStatus:
    name: str
    connected: bool
    users: list  # other programs holding the port, e.g. ["wsjtx"]


def rig_status(cfg=None):
    """Connected / in-use state of every configured rig, in config order."""
    cfg = store.load_config() if cfg is None else cfg
    out = []
    for name, r in cfg.get("rigs", {}).items():
        port = r.get("port", "")
        connected = bool(port) and os.path.exists(port)
        out.append(RigStatus(name, connected, detect.port_users(port) if connected else []))
    return out


# --- selecting settings ------------------------------------------------------

def split_patterns(args):
    """'@ssb,PC' style arguments (str or list of them) -> list of patterns."""
    if isinstance(args, str):
        args = [args]
    return [p.strip() for a in args or [] for p in a.split(",") if p.strip()]


def select(keys, only, exclude, secs):
    """Keys matching ONLY and not EXCLUDE (globs or @sections)."""

    def match(key, patterns):
        return any(fnmatch.fnmatchcase(key, p) for p in patterns)

    only = sections.expand(split_patterns(only), secs)
    exclude = sections.expand(split_patterns(exclude), secs)
    return [k for k in keys if (not only or match(k, only)) and not match(k, exclude)]


def sections_in(rig, keys):
    """[(section name, description, number of KEYS in it)] for sections KEYS touch."""
    out = []
    for name, (desc, _) in rig.sections.items():
        try:
            n = len(select(keys, [f"@{name}"], [], rig.sections))
        except SystemExit:  # a broken user section
            continue
        if n:
            out.append((name, desc, n))
    return out


def read_all(r, keys, rep=QUIET):
    """Read KEYS from the radio; unsupported ones are reported and skipped.
    An empty memory channel reads as ""."""
    values = {}
    for i, key in enumerate(keys, 1):
        rep.progress(i, len(keys), "reading")
        try:
            values[key] = radios.normalize(key, r.query(key))
        except Unsupported:
            if radios.is_memory(key):
                values[key] = ""
            else:
                rep.warn(f"  {key}: not readable in the radio's current state, skipped")
    return values


# --- profiles ----------------------------------------------------------------

@dataclass
class Profile:
    name: str
    path: object
    meta: dict
    settings: dict

    @property
    def button(self):
        return self.meta.get("button") or self.name

    @property
    def tooltip(self):
        return self.meta.get("tooltip") or self.meta.get("note") or ""


def profiles(rig_name):
    out = []
    for path in store.list_profiles(rig_name):
        try:
            meta, settings = store.read_settings(path)
        except Exception as e:  # a hand edit gone wrong shouldn't hide the others
            meta, settings = {"error": str(e)}, {}
        out.append(Profile(path.stem, path, meta, settings))
    return out


def load_profile(rig, name):
    path = store.profile_path(rig.name, name)
    if not path.exists():
        raise SystemExit(f"no profile {path}")
    meta, settings = store.read_settings(path)
    return Profile(path.stem, path, meta, settings)


PROFILE_HEADER = (
    "rigconf profile {name!r} for {rig} ({radio}).\n"
    "\n"
    "`rigconf apply {name}` writes these values to the radio, changing only\n"
    "the ones that differ. Delete any line, or a whole block, that this profile\n"
    "shouldn't touch. After each value is the radio's menu name and what the\n"
    "value means (`rigconf discover` lists every item's choices in items.toml).\n"
    "Each block's heading names the menu and the @section that selects it\n"
    "with --only."
)


def comments(radio, labels, settings):
    """Trailing comments for a settings file: "TUNER SELECT: EXT1"."""
    out = {}
    for k, v in settings.items():
        label, means = labels.get(k, ""), meanings.describe(radio, k, v)
        out[k] = f"{label}: {means}" if label and means else label or means or ""
    return out


def write_profile(rig, name, meta, settings, labels=None):
    if labels is None:
        labels = _labels(rig)
    path = store.profile_path(rig.name, name)
    store.write_settings(
        path,
        PROFILE_HEADER.format(name=name, rig=rig.name, radio=rig.model.name),
        meta,
        settings,
        comments(rig.radio, labels, settings),
        heading=rig.model.heading,
    )
    return path


def set_profile_meta(rig, name, **changes):
    """Change [meta] fields of a profile (None or "" removes one), keeping its settings."""
    p = load_profile(rig, name)
    meta = dict(p.meta)
    for k, v in changes.items():
        if v:
            meta[k] = v
        else:
            meta.pop(k, None)
    return write_profile(rig, p.name, meta, p.settings)


def rename_profile(rig, old, new):
    src, dst = store.profile_path(rig.name, old), store.profile_path(rig.name, new)
    if dst.exists():
        raise SystemExit(f"{dst} already exists")
    if not new or "/" in new or new.startswith("."):
        raise SystemExit(f"bad profile name {new!r}")
    p = load_profile(rig, old)
    write_profile(rig, new, p.meta, p.settings)
    src.unlink()
    return dst


def _labels(rig):
    try:
        return store.load_items(rig.name)
    except SystemExit:
        return {**rig.model.labels(), **{c.key: c.label for c in rig.model.core}}


def capture(rig, name, *, keys=None, only=(), exclude=(), with_vfo=False, with_memories=False,
            note=None, meta=None, force=False, rep=QUIET):
    """Radio -> profile NAME. KEYS (default: everything in items.toml, without
    frequency/mode or memory channels unless WITH_VFO / WITH_MEMORIES or asked
    for in ONLY) is narrowed by ONLY/EXCLUDE. Empty memory channels are left
    out. Extra META
    fields (button text, tooltip...) are stored as given. Returns (path, count)."""
    labels = store.load_items(rig.name)
    path = store.profile_path(rig.name, name)
    if path.exists() and not force:
        raise SystemExit(f"{path} exists (use --force to overwrite)")
    if keys is None:
        vfo = {c.key for c in rig.model.core if c.vfo}
        keys = [k for k in labels if only or (with_vfo or k not in vfo)
                and (with_memories or not radios.is_memory(k))]
    keys = select(keys, only, exclude, rig.sections)
    with rig.open() as r:
        values = read_all(r, keys, rep)
    values = {k: v for k, v in values.items() if v or not radios.is_memory(k)}
    m = {"rig": rig.name, "radio": rig.radio, "saved": store.now()}
    m.update({k: v for k, v in (meta or {}).items() if v and k not in m})
    if note:
        m["note"] = note
    write_profile(rig, name, m, values, labels)
    return path, len(values)


def recapture(rig, name, rep=QUIET):
    """Read the radio's current values for the keys already in profile NAME,
    keeping its button text, tooltip and note."""
    p = load_profile(rig, name)
    keep = {k: v for k, v in p.meta.items() if k not in ("rig", "radio", "saved")}
    return capture(rig, name, keys=list(p.settings), meta=keep, force=True, rep=rep)


# --- apply / diff / undo -----------------------------------------------------

@dataclass
class Change:
    key: str
    label: str
    old: str
    new: str
    actual: str = None  # read back after writing
    error: str = None
    waited: float = 0.0  # extra seconds the radio took to show the new value
    note: str = ""  # why this change is handled specially
    old_means: str = None  # what the values mean, e.g. "EXT1"
    new_means: str = None

    def explain(self, radio):
        self.old_means = meanings.describe(radio, self.key, self.old)
        self.new_means = meanings.describe(radio, self.key, self.new)
        return self

    @property
    def old_text(self):
        return value_text(self.old, self.old_means)

    @property
    def new_text(self):
        return value_text(self.new, self.new_means)

    @property
    def ok(self):
        return self.error is None and self.actual == self.new

    @property
    def status(self):
        if self.error:
            return f"FAILED: {self.error}"
        if self.actual is None:
            return self.note
        if not self.ok:
            return f"MISMATCH, radio reads {self.actual!r}"
        if self.note and self.waited:
            return f"ok ({self.note}, {self.waited:.1f}s)"
        return f"ok (took {self.waited:.1f}s)" if self.waited else "ok"


def value_text(value, means):
    """'2 (EXT2)'; just the meaning for a long value like a memory channel."""
    if not value:
        return f"({means})" if means else '""'
    if means:
        return means if len(value) > 12 else f"{value} ({means})"
    return value


@dataclass
class ApplyResult:
    source: object
    radio: str  # model name, e.g. FTDX10
    changes: list = field(default_factory=list)
    dry_run: bool = False
    snapshot: object = None  # path of the values from before, for undo
    refused: list = field(default_factory=list)  # protected keys left alone

    @property
    def failures(self):
        return 0 if self.dry_run else sum(not c.ok for c in self.changes)

    @property
    def summary(self):
        if not self.changes:
            return "radio already matches"
        n = len(self.changes)
        if self.dry_run:
            return f"{n} change(s) (dry run, nothing written)"
        return f"{n - self.failures}/{n} change(s) applied"


def apply(rig, settings, labels, source, *, dry_run=False, snapshot=True, rep=QUIET):
    """Bring the radio to SETTINGS (read from SOURCE), writing only what differs."""
    radio = rig.model
    result = ApplyResult(source, radio.name, dry_run=dry_run)
    if refused := [k for k in settings if k in radio.protected]:
        result.refused = refused
        rep.warn(f"  never written by rigconf, skipped: {', '.join(refused)}")
        settings = {k: v for k, v in settings.items() if k not in radio.protected}
    if erase := [k for k, v in settings.items() if radios.is_memory(k) and not v]:
        # e.g. undoing an apply that filled a channel: CAT can't empty one.
        rep.warn(f"  memory channels can't be erased over CAT, left as they are: {', '.join(erase)}")
        settings = {k: v for k, v in settings.items() if k not in erase}
    settings = {k: radios.normalize(k, v) for k, v in settings.items()}
    with rig.open() as r:
        current = read_all(r, list(settings), rep)
        result.changes = [
            Change(k, labels.get(k, ""), current[k], v)
            for k, v in settings.items() if k in current and current[k] != v
        ]
        # Frequency/mode/width go last, in the radio's order (mode resets the
        # width), whatever order the profile lists them in.
        vfo = {c.key: i for i, c in enumerate(radio.core) if c.vfo}
        result.changes.sort(key=lambda c: vfo.get(c.key, -1))
        tuner = tuner_last(radio, settings, current, result.changes, labels)
        for c in result.changes:
            c.explain(rig.radio)
        if not result.changes or dry_run:
            return result
        if snapshot:
            meta = {"rig": rig.name, "radio": rig.radio, "saved": store.now(), "before": str(source)}
            result.snapshot = store.write_snapshot(
                rig.name, meta, old := {c.key: c.old for c in result.changes},
                comments(rig.radio, labels, old), radio.heading
            )
        if tuner and tuner.old != radios.tuner_off(tuner.old):
            try:
                r.set("AC", radios.tuner_off(tuner.old))
            except CatError as e:
                rep.warn(f"  couldn't turn the tuner off before switching tuners: {e}")
        written = {}
        for i, c in enumerate(result.changes, 1):
            rep.progress(i, len(result.changes), "writing")
            written[c.key] = time.monotonic()
            if c is tuner:
                write_patiently(r, c)
                continue
            try:
                c.actual = radios.normalize(c.key, r.set(c.key, c.new))
            except CatError as e:
                c.error = str(e)
            if not c.ok:
                settle(r, c)
        # A later write can bring an earlier one about (the radio adjusting
        # one setting to fit another), so look once more at what failed.
        for c in result.changes:
            if c.ok:
                continue
            try:
                actual = radios.normalize(c.key, r.query(c.key))
            except CatError:
                continue
            if actual == c.new:
                c.actual, c.error = actual, None
                c.waited = time.monotonic() - written[c.key]
    return result


def tuner_last(radio, settings, current, changes, labels):
    """When TUNER SELECT changes, the radio turns the tuner off by itself and
    refuses AC writes while it switches over. So: tuner off first, the other
    settings, then the profile's tuner state last, written even if it matched
    to begin with. Moves (or adds) the AC change to the end of CHANGES and
    returns it, or None if no tuner switch is involved."""
    if "AC" not in settings or "AC" not in current:
        return None
    if not any(c.key in radio.tuner_select_keys() for c in changes):
        return None
    tuner = next((c for c in changes if c.key == "AC"), None)
    if tuner:
        changes.remove(tuner)
    else:
        tuner = Change("AC", labels.get("AC", ""), current["AC"], settings["AC"])
    tuner.note = "set last, after the tuner switch"
    changes.append(tuner)
    return tuner


# After a tuner switch the radio may accept the AC write and only then
# finish switching over and turn the tuner off. So keep watching: the value
# has to hold for TUNER_STABLE seconds, and is written again if it drops.
TUNER_STABLE = 2.0
TUNER_WAIT = 8.0  # give up after this long


def write_patiently(r, change, stable=None, wait=None, sleep=time.sleep):
    """Write CHANGE until the radio takes it and keeps it."""
    stable = TUNER_STABLE if stable is None else stable
    wait = TUNER_WAIT if wait is None else wait
    start = time.monotonic()
    held_since = None  # when the radio last started showing the wanted value
    writes = 0
    while time.monotonic() - start < wait:
        if held_since is None:
            writes += 1
            try:
                change.actual, change.error = radios.normalize(change.key, r.set(change.key, change.new)), None
            except CatError as e:
                change.error = str(e)
        else:
            try:
                change.actual = radios.normalize(change.key, r.query(change.key))
            except CatError:
                pass
        if change.ok:
            if held_since is None:
                held_since = time.monotonic()
            elif time.monotonic() - held_since >= stable:
                break
        else:
            held_since = None
        sleep(0.25)
    change.waited = round(time.monotonic() - start, 1)
    change.note = f"set last, after the tuner switch; written {writes}x"


# Some settings (TUNER SELECT, tuner on/off) switch relays, and the radio
# answers the read-back that follows the write with the old value, or even
# "?", before the change lands. Re-read for a while before calling it a failure.
SETTLE_DELAYS = (0.1, 0.2, 0.3, 0.4, 0.5)  # 1.5 s in all


def settle(r, change, sleep=time.sleep):
    waited = 0.0
    for delay in SETTLE_DELAYS:
        sleep(delay)
        waited += delay
        try:
            actual = radios.normalize(change.key, r.query(change.key))
        except CatError:
            continue
        if actual == change.new:
            change.actual, change.error, change.waited = actual, None, waited
            return
        if change.error is None:
            change.actual = actual


def apply_profile(rig, name, *, only=(), exclude=(), dry_run=False, force=False, rep=QUIET):
    labels = store.load_items(rig.name)
    p = load_profile(rig, name)
    if p.meta.get("radio") not in (None, rig.radio) and not force:
        raise SystemExit(f"profile is for a {p.meta['radio']}, this rig is a {rig.radio} (use --force)")
    keys = select(p.settings, only, exclude, rig.sections)
    return apply(rig, {k: p.settings[k] for k in keys}, labels, p.path, dry_run=dry_run, rep=rep)


def undo(rig, snapshot=None, *, dry_run=False, rep=QUIET):
    """Write back the values from SNAPSHOT (default: the latest one)."""
    snap = snapshot or store.latest_snapshot(rig.name)
    if snap is None:
        raise SystemExit("no snapshots yet")
    _, settings = store.read_settings(snap)
    return apply(rig, settings, _labels(rig), snap, dry_run=dry_run, rep=rep)


def diff(rig, name, *, only=(), exclude=(), rep=QUIET):
    """[Change(key, label, old=radio value, new=profile value)] where they differ."""
    labels = _labels(rig)
    p = load_profile(rig, name)
    keys = select(p.settings, only, exclude, rig.sections)
    with rig.open() as r:
        current = read_all(r, keys, rep)
    return [
        Change(k, labels.get(k, ""), current[k], radios.normalize(k, p.settings[k])).explain(rig.radio)
        for k in keys if k in current and current[k] != radios.normalize(k, p.settings[k])
    ]


# --- discover ----------------------------------------------------------------

@dataclass
class DiscoverResult:
    path: object
    menus: int
    core: int
    memories: int = 0  # memory channels listed
    in_use: int = 0  # of those, stored on the radio when scanned


def discover(rig, *, force=False, rep=QUIET):
    """Scan the radio for readable settings and write items.toml."""
    radio = rig.model
    try:
        old_labels = store.load_items(rig.name)
    except SystemExit:
        old_labels = {}

    with rig.open() as r:
        rid = r.query("ID")
        if rid not in radio.ids:
            msg = f"radio identifies as ID{rid}, expected {'/'.join(sorted(radio.ids))} for {radio.name}"
            if not force:
                raise SystemExit(msg + " (use --force to scan anyway)")
            rep.warn("warning: " + msg)

        menus = []
        levels = radio.menu_levels

        def walk(prefix, depth):
            lv, hits, misses = levels[depth], 0, 0
            for n in range(1, lv.max + 1):
                parts = prefix + [n]
                if depth == len(levels) - 1:
                    key = radio.menu_key(parts)
                    try:
                        r.query(key)
                        menus.append(key)
                        ok = True
                    except Unsupported:
                        ok = False
                    rep.progress(len(menus), None, f"scanning {key}  found")
                else:
                    ok = walk(parts, depth + 1) > 0
                if ok:
                    hits, misses = hits + 1, 0
                else:
                    misses += 1
                    if misses >= lv.gap:
                        break
            return hits

        walk([], 0)
        # Catalog items the walk skipped past (it gives up after a few gaps).
        for key in radio.menus:
            if key not in menus:
                try:
                    r.query(key)
                    menus.append(key)
                except Unsupported:
                    pass
        rep.progress(len(menus), len(menus), "scanning done, found")
        menus.sort()
        skipped = [k for k in menus if k in radio.protected]
        menus = [k for k in menus if k not in radio.protected]
        if skipped:
            rep.warn(f"  left out (never written by rigconf): {', '.join(skipped)}")
        # Undocumented items could be anything (reset, calibration...), so they
        # stay out of items.toml unless the user adds them by hand.
        unknown = [k for k in menus if k not in radio.menus]
        menus = [k for k in menus if k in radio.menus]
        if unknown:
            rep.warn(
                f"  left out, not in the {radio.name} CAT manual: {', '.join(unknown)}\n"
                "  (add a line to items.toml by hand if you know what one is and want it)"
            )

        core = []
        for c in radio.core:
            try:
                r.query(c.key)
                core.append(c)
            except Unsupported:
                if not c.optional:
                    rep.warn(f"  {c.key} ({c.label}): not supported, left out")

        # An empty channel answers "?;" just like an unsupported command, so
        # the channels are kept if any of them answers.
        in_use = 0
        mem = radio.memory_keys()
        for i, key in enumerate(mem, 1):
            rep.progress(i, len(mem), "checking memory channels")
            try:
                r.query(key)
                in_use += 1
            except Unsupported:
                pass
        if mem and not in_use:
            rep.warn("  memory channels: none answered (none stored, or the radio can't read them over CAT);"
                     " left out. Store one and run discover again to include them.")
        if not in_use:
            mem = []

    catalog = radio.labels()
    items = {k: old_labels.get(k) or catalog.get(k, "") for k in menus}
    items.update({c.key: old_labels.get(c.key) or c.label for c in core})
    items.update({k: old_labels.get(k) or radio.memory_label(k) for k in mem})
    path = store.items_path(rig.name)
    store.write_settings(
        path,
        f"Every setting rigconf reads and writes on {rig.name} ({radio.name}), in the order\n"
        "they are applied. Each line is  KEY = \"label\"  followed by the values the\n"
        "CAT manual lists for it (a handy reference when editing a profile by hand).\n"
        "\n"
        "Labels are the radio's menu names from the CAT manual; edit them freely.\n"
        "Delete a line and rigconf won't touch that setting again. Re-running\n"
        "`rigconf discover` keeps your labels.",
        {"rig": rig.name, "radio": rig.radio, "id": rid, "discovered": store.now()},
        items,
        {k: meanings.allowed(rig.radio, k) or "" for k in items},
        heading=radio.heading,
    )
    return DiscoverResult(path, len(menus), len(core), len(mem), in_use)


# --- setup -------------------------------------------------------------------

@dataclass
class Found:
    """A radio found by setup."""

    name: str
    radio: str  # key in radios.RADIOS
    baud: int
    port: str
    status: str  # "new", "already set up", or what changed

    @property
    def model(self):
        return radios.get(self.radio).name

    @property
    def where(self):
        serial = detect.usb_serial(self.port)
        return f"USB {serial}" if serial else self.port


@dataclass
class SetupPlan:
    found: list  # Found
    skipped: list  # (port, reason)
    gone: list  # configured rigs not connected
    renamed: dict  # model name -> names given from USB serials
    text: str  # config.toml as it would be written
    changed: bool

    @property
    def new(self):
        return [f for f in self.found if f.status == "new"]


def check_rig_name(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name or ""):
        raise SystemExit(f"bad rig name {name!r}: use letters, digits, - and _")


def probe_ports(port=None, baud=None):
    """Ask every CAT port (or just PORT) what radio is on it.

    Returns (found, skipped): [(port, baud, radio ID)] and [(port, reason)].
    """
    ports = [port] if port else detect.cat_ports()
    if not ports:
        raise SystemExit(
            f"no radio CAT ports found under {detect.BY_ID}.\n"
            "Is the radio on and connected by USB? `rigconf ports` lists every serial port;\n"
            "pass --port to probe a specific one."
        )
    rigs = store.load_config().get("rigs", {})
    probed, skipped = [], []
    for p in ports:
        # A radio we know is most likely still at its configured baud; trying
        # that first saves the wait that each wrong guess costs.
        known = next((r.get("baud") for r in rigs.values() if detect.same_port(r.get("port", ""), p)), None)
        bauds = [baud] if baud else sorted(detect.BAUDS, key=lambda b: b != known)
        if users := detect.port_users(p):
            skipped.append((p, f"in use by {', '.join(users)} (close it and re-run setup)"))
            continue
        try:
            result = detect.probe(p, bauds)
        except OSError as e:
            skipped.append((p, f"can't open it ({e})"))
            continue
        if result is None:
            skipped.append((p, f"no answer at {', '.join(map(str, bauds))} bps"))
        elif result[1] not in detect.MODELS:
            skipped.append((p, f"radio identifies as ID{result[1]}, which rigconf doesn't support"))
        else:
            probed.append((p, *result))
    return probed, skipped


def plan_setup(port=None, baud=None, names=None, probed=None):
    """Work out the new config.toml text for the radios found; writes nothing.

    PROBED is probe_ports()'s answer (probed now if not given). NAMES maps
    port -> name to use for a new radio instead of the default.
    """
    path = store.config_path()
    rigs = store.load_config().get("rigs", {})
    text = path.read_text() if path.exists() else ""
    probed, skipped = probed if probed is not None else probe_ports(port, baud)

    found, new, seen = [], [], set()
    for p, b, rid in probed:
        key = detect.MODELS[rid][0]
        name = next((n for n, r in rigs.items() if detect.same_port(r.get("port", ""), p)), None)
        if name is None:
            new.append((p, b, rid))
            continue
        seen.add(name)
        status = "already set up"
        if rigs[name].get("radio") != key:
            status = f"config says radio = {rigs[name].get('radio')!r} but it's a {radios.get(key).name}; check config.toml"
        old = rigs[name].get("baud", 38400)
        if old != b:
            updated = store.set_rig_baud(text, name, b)
            if updated is None:
                status = f"now answers at {b} bps; update baud in config.toml by hand"
            else:
                text, status = updated, f"baud {old} -> {b} (CAT RATE was changed on the radio)"
        found.append(Found(name, key, b, p, status))

    # Name the new ones. Several of one model are named after their USB serial
    # numbers, so a name always means the same physical radio.
    taken = {n.lower() for n in rigs}
    renamed = {}
    for p, b, rid in new:
        key, base = detect.MODELS[rid]
        chosen = (names or {}).get(p)
        if chosen:
            check_rig_name(chosen)
            if chosen.lower() in taken:
                raise SystemExit(f"there is already a rig named {chosen!r}")
            name = chosen
        else:
            twins = [q for q, _, r in new if detect.MODELS[r][1] == base]
            name = base
            if len(twins) > 1 or base in taken:
                serial = (detect.usb_serial(p) or "x")[-4:].lower()
                name, n = f"{base}-{serial}", 2
                while name in taken:
                    name, n = f"{base}-{serial}-{n}", n + 1
                renamed.setdefault(radios.get(key).name, []).append(name)
        taken.add(name.lower())
        text = store.add_rig(text, name, key, p, b)
        found.append(Found(name, key, b, p, "new"))

    gone = [n for n in rigs if n not in seen]
    changed = bool(found) and not (path.exists() and text == path.read_text())
    return SetupPlan(found, skipped, gone, renamed, text, changed)


def write_setup(plan):
    if plan.changed:
        store.save_config_text(plan.text)
    return store.config_path()
