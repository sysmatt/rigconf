import argparse
import fnmatch
import sys
from dataclasses import dataclass, field

from . import radios, sections, store
from .cat import CatError, Rig, Unsupported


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
    sections: dict = field(default_factory=dict)  # name -> (description, patterns)

    @property
    def model(self):
        return radios.get(self.radio)

    def open(self):
        return Rig(self.port, self.baud, self.timeout, self.stopbits, self.rts, self.dtr)


def resolve_rig(args):
    cfg = store.load_config()
    rigs = cfg.get("rigs", {})
    name = args.rig or cfg.get("default_rig") or (next(iter(rigs)) if len(rigs) == 1 else None)
    if name is None and args.radio:
        name = args.radio
    if name is None:
        raise SystemExit("no rig selected: pass --rig, or set default_rig in " f"{store.config_root() / 'config.toml'}")
    settings = dict(rigs.get(name, {}))
    settings.pop("sections", None)
    for field in ("radio", "port", "baud"):
        if getattr(args, field):
            settings[field] = getattr(args, field)
    missing = [f for f in ("radio", "port") if f not in settings]
    if missing:
        raise SystemExit(f"rig {name!r} has no {' or '.join(missing)} (config file or --{missing[0]})")
    radio = radios.get(settings["radio"])
    return RigConf(name=name, **settings, sections=sections.for_rig(radio, cfg, name))


def progress(i, total, what):
    if sys.stderr.isatty():
        print(f"\r{what} {i}/{total}", end="" if i < total else "\n", file=sys.stderr, flush=True)


def select(keys, only, exclude, secs):
    """Keys matching --only and not --exclude (globs or @sections)."""

    def match(key, patterns):
        return any(fnmatch.fnmatchcase(key, p) for p in patterns)

    def patterns(args):
        return sections.expand([p.strip() for a in args for p in a.split(",") if p.strip()], secs)

    only, exclude = patterns(only), patterns(exclude)
    return [k for k in keys if (not only or match(k, only)) and not match(k, exclude)]


def read_all(r, keys):
    """Read KEYS from the radio; unsupported ones are reported and skipped."""
    values = {}
    for i, key in enumerate(keys, 1):
        progress(i, len(keys), "reading")
        try:
            values[key] = radios.normalize(key, r.query(key))
        except Unsupported:
            print(f"  {key}: not readable in the radio's current state, skipped", file=sys.stderr)
    return values


def fmt_row(key, labels, *cols):
    label = labels.get(key, "")
    return f"  {key:<10} {label[:28]:<28} " + "  ".join(cols)


# --- commands ---------------------------------------------------------------

def cmd_ports(args):
    from serial.tools import list_ports

    for p in list_ports.comports():
        print(f"{p.device:<16} {p.description}")
    print("\nStable paths (use these in config.toml):")
    import glob

    for path in sorted(glob.glob("/dev/serial/by-id/*")):
        print(f"  {path}")


def cmd_discover(args):
    rig = resolve_rig(args)
    radio = rig.model
    try:
        old_labels = store.load_items(rig.name)
    except SystemExit:
        old_labels = {}

    with rig.open() as r:
        rid = r.query("ID")
        if rid not in radio.ids:
            msg = f"radio identifies as ID{rid}, expected {'/'.join(sorted(radio.ids))} for {radio.name}"
            if not args.force:
                raise SystemExit(msg + " (use --force to scan anyway)")
            print("warning: " + msg, file=sys.stderr)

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
                    if sys.stderr.isatty():
                        print(f"\rscanning {key}  found {len(menus)}", end="", file=sys.stderr, flush=True)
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
        if sys.stderr.isatty():
            print(file=sys.stderr)
        menus.sort()
        skipped = [k for k in menus if k in radio.protected]
        menus = [k for k in menus if k not in radio.protected]
        if skipped:
            print(f"  left out (never written by rigconf): {', '.join(skipped)}", file=sys.stderr)
        # Undocumented items could be anything (reset, calibration...), so they
        # stay out of items.toml unless the user adds them by hand.
        unknown = [k for k in menus if k not in radio.menus]
        menus = [k for k in menus if k in radio.menus]
        if unknown:
            print(
                f"  left out, not in the {radio.name} CAT manual: {', '.join(unknown)}\n"
                "  (add a line to items.toml by hand if you know what one is and want it)",
                file=sys.stderr,
            )

        core = []
        for c in radio.core:
            try:
                r.query(c.key)
                core.append(c)
            except Unsupported:
                print(f"  {c.key} ({c.label}): not supported, left out", file=sys.stderr)

    catalog = radio.labels()
    items = {k: old_labels.get(k) or catalog.get(k, "") for k in menus}
    items.update({c.key: old_labels.get(c.key) or c.label for c in core})
    store.write_settings(
        store.items_path(rig.name),
        f"Every setting rigconf reads and writes on {rig.name} ({radio.name}), in the order\n"
        "they are applied. Each line is  KEY = \"label\" .\n"
        "\n"
        "Labels are the radio's menu names from the CAT manual; edit them freely.\n"
        "Delete a line and rigconf won't touch that setting again. Re-running\n"
        "`rigconf discover` keeps your labels.",
        {"rig": rig.name, "radio": rig.radio, "id": rid, "discovered": store.now()},
        items,
        heading=radio.heading,
    )
    print(f"{len(menus)} menu items + {len(core)} core settings -> {store.items_path(rig.name)}")


def cmd_capture(args):
    rig = resolve_rig(args)
    radio = rig.model
    labels = store.load_items(rig.name)
    path = store.profile_path(rig.name, args.name)
    if path.exists() and not args.force:
        raise SystemExit(f"{path} exists (use --force to overwrite)")

    vfo = {c.key for c in radio.core if c.vfo}
    keys = [k for k in labels if args.with_vfo or k not in vfo]
    keys = select(keys, args.only, args.exclude, rig.sections)
    with rig.open() as r:
        values = read_all(r, keys)
    meta = {"rig": rig.name, "radio": rig.radio, "saved": store.now()}
    if args.note:
        meta["note"] = args.note
    store.write_settings(
        path,
        f"rigconf profile {args.name!r} for {rig.name} ({radio.name}).\n"
        "\n"
        f"`rigconf apply {args.name}` writes these values to the radio, changing only\n"
        "the ones that differ. Delete any line, or a whole block, that this profile\n"
        "shouldn't touch. After each value is the radio's menu name; each block's\n"
        "heading names the menu and the @section that selects it with --only.",
        meta,
        values,
        labels,
        heading=radio.heading,
    )
    print(f"{radio.name} -> {path} ({len(values)} settings)")


def apply(rig, settings, labels, source, dry_run=False, snapshot=True):
    """Bring the radio to SETTINGS (read from SOURCE). Returns the number of failures."""
    radio = rig.model
    print(f"{source} -> {radio.name}")
    protected = radio.protected
    if refused := [k for k in settings if k in protected]:
        print(f"  never written by rigconf, skipped: {', '.join(refused)}", file=sys.stderr)
        settings = {k: v for k, v in settings.items() if k not in protected}
    settings = {k: radios.normalize(k, v) for k, v in settings.items()}
    with rig.open() as r:
        current = read_all(r, list(settings))
        changes = {k: v for k, v in settings.items() if k in current and current[k] != v}
        if not changes:
            print("radio already matches")
            return 0
        if dry_run:
            for k, v in changes.items():
                print(fmt_row(k, labels, f"{current[k]} -> {v}"))
            print(f"{len(changes)} change(s) (dry run, nothing written)")
            return 0
        if snapshot:
            meta = {"rig": rig.name, "radio": rig.radio, "saved": store.now()}
            snap = store.write_snapshot(rig.name, meta, {k: current[k] for k in changes}, labels, radio.heading)
            print(f"snapshot of previous values: {snap}")

        failures = 0
        for k, v in changes.items():
            try:
                actual = radios.normalize(k, r.set(k, v))
                status = "ok" if actual == v else f"MISMATCH, radio reads {actual!r}"
            except CatError as e:
                actual, status = None, f"FAILED: {e}"
            if actual != v:
                failures += 1
            print(fmt_row(k, labels, f"{current[k]} -> {v}", status))
    print(f"{len(changes) - failures}/{len(changes)} change(s) applied")
    return failures


def cmd_apply(args):
    rig = resolve_rig(args)
    labels = store.load_items(rig.name)
    path = store.profile_path(rig.name, args.name)
    meta, settings = store.read_settings(path)
    if meta.get("radio") not in (None, rig.radio) and not args.force:
        raise SystemExit(f"profile is for a {meta['radio']}, this rig is a {rig.radio} (use --force)")
    keys = select(settings, args.only, args.exclude, rig.sections)
    return 1 if apply(rig, {k: settings[k] for k in keys}, labels, path, args.dry_run) else 0


def cmd_undo(args):
    rig = resolve_rig(args)
    snap = store.latest_snapshot(rig.name)
    if snap is None:
        raise SystemExit("no snapshots yet")
    _, settings = store.read_settings(snap)
    return 1 if apply(rig, settings, store.load_items(rig.name), snap, args.dry_run) else 0


def cmd_diff(args):
    rig = resolve_rig(args)
    labels = store.load_items(rig.name)
    _, settings = store.read_settings(store.profile_path(rig.name, args.name))
    keys = select(settings, args.only, args.exclude, rig.sections)
    with rig.open() as r:
        current = read_all(r, keys)
    diffs = [k for k in keys if k in current and current[k] != settings[k]]
    for k in diffs:
        print(fmt_row(k, labels, f"radio={current[k]}", f"profile={settings[k]}"))
    print(f"{len(diffs)} difference(s)" if diffs else "radio matches profile")
    return 1 if diffs else 0


def cmd_show(args):
    rig = resolve_rig(args)
    path = store.profile_path(rig.name, args.name)
    meta, settings = store.read_settings(path)
    try:
        labels = store.load_items(rig.name)
    except SystemExit:
        labels = {}
    print(path)
    for k, v in meta.items():
        print(f"  {k}: {v}")
    for k, v in settings.items():
        print(fmt_row(k, labels, v))


def cmd_list(args):
    rig = resolve_rig(args)
    for path in store.list_profiles(rig.name):
        meta, settings = store.read_settings(path)
        note = f"  {meta['note']}" if meta.get("note") else ""
        print(f"{path.stem:<20} {len(settings):>4} settings  {meta.get('saved', '')}{note}")


def cmd_sections(args):
    rig = resolve_rig(args)
    radio = rig.model
    try:
        known = list(store.load_items(rig.name))
    except SystemExit:
        known = list(radio.menus) + [c.key for c in radio.core]
    labels = {**radio.labels(), **{c.key: c.label for c in radio.core}}

    if args.name:
        name = args.name.lstrip("@")
        keys = select(known, [f"@{name}"], [], rig.sections)
        print(f"@{name}: {rig.sections[name][0]}")
        for k in keys:
            print(f"  {k:<10} {labels.get(k, '')}")
        return 0

    print(f"Sections for {rig.name} ({radio.name}); use with --only / --exclude, e.g. --only @ssb,@tuner")
    for name, (desc, _) in rig.sections.items():
        n = len(select(known, [f"@{name}"], [], rig.sections))
        print(f"  @{name:<10} {n:>3}  {desc}")
    print("`rigconf sections NAME` lists a section's settings.")
    return 0


def cmd_raw(args):
    rig = resolve_rig(args)
    with rig.open() as r:
        for text in args.commands:
            reply = r.raw(text)
            print(f"{text} -> {reply + ';' if reply is not None else '(no reply)'}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="rigconf", description="Capture Yaesu rig settings into profiles and apply them back, over CAT.")
    p.add_argument("-r", "--rig", help="rig name from config.toml")
    p.add_argument("--radio", choices=sorted(radios.RADIOS), help="override radio model")
    p.add_argument("--port", help="override serial port")
    p.add_argument("--baud", type=int, help="override baud rate (must match the radio's CAT RATE menu)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def filters(sp):
        sp.add_argument("--only", action="append", default=[], metavar="GLOB", help="only these keys or @sections, e.g. '@ssb,EX0303*,PC'")
        sp.add_argument("--exclude", action="append", default=[], metavar="GLOB", help="skip these keys or @sections")

    sub.add_parser("ports", help="list serial ports").set_defaults(fn=cmd_ports)

    sp = sub.add_parser("discover", help="scan the radio for readable menu items (run once per rig)")
    sp.add_argument("--force", action="store_true", help="scan even if the radio ID doesn't match")
    sp.set_defaults(fn=cmd_discover)

    sp = sub.add_parser("capture", help="radio -> profile: read the radio's settings into profile NAME")
    sp.add_argument("name")
    sp.add_argument("-f", "--force", action="store_true", help="overwrite an existing profile")
    sp.add_argument("--with-vfo", action="store_true", help="also capture frequency, mode and width")
    sp.add_argument("-m", "--note", help="free-text note stored in the profile")
    filters(sp)
    sp.set_defaults(fn=cmd_capture)

    sp = sub.add_parser("apply", help="profile -> radio: write profile NAME to the radio (only what differs)")
    sp.add_argument("name")
    sp.add_argument("-n", "--dry-run", action="store_true", help="show what would change")
    sp.add_argument("--force", action="store_true", help="apply a profile captured from another model")
    filters(sp)
    sp.set_defaults(fn=cmd_apply)

    sp = sub.add_parser("diff", help="compare the radio against profile NAME")
    sp.add_argument("name")
    filters(sp)
    sp.set_defaults(fn=cmd_diff)

    sp = sub.add_parser("undo", help="put back the values changed by the last apply")
    sp.add_argument("-n", "--dry-run", action="store_true")
    sp.set_defaults(fn=cmd_undo)

    sp = sub.add_parser("show", help="print a profile")
    sp.add_argument("name")
    sp.set_defaults(fn=cmd_show)

    sub.add_parser("list", help="list profiles").set_defaults(fn=cmd_list)

    sp = sub.add_parser("sections", help="list named groups of settings (@ssb, @tuner, ...) for --only/--exclude")
    sp.add_argument("name", nargs="?", help="show the settings in this section")
    sp.set_defaults(fn=cmd_sections)

    sp = sub.add_parser("raw", help="send raw CAT commands, e.g. rigconf raw ID PC")
    sp.add_argument("commands", nargs="+")
    sp.set_defaults(fn=cmd_raw)

    args = p.parse_args(argv)
    try:
        return args.fn(args) or 0
    except CatError as e:
        hint = ""
        if "no reply" in str(e):
            hint = (
                "\nhint: check the port, that --baud matches the radio's CAT RATE menu, and if the\n"
                "radio's CAT RTS menu is ON either turn it OFF or set rts = true in config.toml"
            )
        raise SystemExit(f"CAT error: {e}{hint}")
    except OSError as e:
        raise SystemExit(f"serial error: {e}")


if __name__ == "__main__":
    sys.exit(main())
