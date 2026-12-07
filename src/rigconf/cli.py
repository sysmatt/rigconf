import argparse
import os
import sys

from . import detect, engine, meanings, radios, store
from .cat import CatError


class TermReporter(engine.Reporter):
    """Progress on stderr (only on a terminal) and warnings on stderr."""

    def __init__(self):
        self.pending = False

    def progress(self, done, total, what):
        if not sys.stderr.isatty():
            return
        text = f"{what} {done}" if total is None else f"{what} {done}/{total}"
        finished = total is not None and done >= total
        print(f"\r{text}", end="\n" if finished else "", file=sys.stderr, flush=True)
        self.pending = not finished

    def warn(self, msg):
        if self.pending:
            print(file=sys.stderr)
            self.pending = False
        print(msg, file=sys.stderr)


REP = TermReporter()


def pick_rig_name(args, cfg):
    """Which configured rig to use, or None for an ad-hoc rig given by --port."""
    rigs = cfg.get("rigs", {})
    if args.rig:
        for name in rigs:
            if name.lower() == args.rig.lower():
                return name
        if args.port:
            return None
        raise SystemExit(f"no rig named {args.rig!r} in {store.config_path()} (known: {', '.join(rigs) or 'none'})")
    if args.port:
        return next((n for n, r in rigs.items() if detect.same_port(r.get("port", ""), args.port)), None)
    if cfg.get("default_rig"):
        return cfg["default_rig"]
    if len(rigs) == 1:
        return next(iter(rigs))
    if not rigs:
        raise SystemExit("no rigs configured yet: run `rigconf setup`")
    connected = [n for n, r in rigs.items() if os.path.exists(r.get("port", ""))]
    if len(connected) == 1:
        return connected[0]
    if not connected:
        raise SystemExit(f"none of your rigs is connected ({', '.join(rigs)}); is the radio on?")
    raise SystemExit(f"{len(connected)} rigs connected: {', '.join(connected)}; pick one with -r")


def resolve_rig(args):
    cfg = store.load_config()
    name = pick_rig_name(args, cfg)
    rig = engine.rig_from_config(name, cfg, {k: getattr(args, k) for k in ("radio", "port", "baud")})
    if name is None and args.rig:
        rig.name = args.rig
    return rig


def fmt_row(key, labels, *cols):
    label = labels.get(key, "")
    return f"  {key:<10} {label[:28]:<28} " + "  ".join(cols)


def print_changes(result):
    """Print an engine.ApplyResult the way `apply` always has."""
    print(f"{result.source} -> {result.radio}")
    if not result.changes:
        print("radio already matches")
        return
    labels = {c.key: c.label for c in result.changes}
    if result.dry_run:
        for c in result.changes:
            print(fmt_row(c.key, labels, f"{c.old_text} -> {c.new_text}", c.note).rstrip())
    else:
        if result.snapshot:
            print(f"snapshot of previous values: {result.snapshot}")
        for c in result.changes:
            print(fmt_row(c.key, labels, f"{c.old_text} -> {c.new_text}", c.status))
    print(result.summary)


# --- commands ---------------------------------------------------------------

def cmd_ports(args):
    from serial.tools import list_ports

    rigs = store.load_config().get("rigs", {})
    cat = detect.cat_ports()
    print("Radio CAT ports:" if cat else f"No radio CAT ports under {detect.BY_ID} (is the radio on and plugged in?)")
    for port in cat:
        name = next((n for n, r in rigs.items() if detect.same_port(r.get("port", ""), port)), None)
        users = detect.port_users(port)
        note = f"in use by {', '.join(users)}" if users else ""
        print(f"  {name or '(not set up)':<14} {port}  {note}".rstrip())
    gone = [n for n, r in rigs.items() if not any(detect.same_port(r.get("port", ""), p) for p in cat)]
    if gone:
        print(f"Not connected: {', '.join(gone)}")

    cat_devs = {os.path.realpath(p) for p in cat}
    # Built-in serial ports with nothing attached show up as "n/a"; skip them.
    other = [
        p for p in list_ports.comports()
        if os.path.realpath(p.device) not in cat_devs and p.description != "n/a"
    ]
    if other:
        print("Other serial ports:")
        for p in other:
            print(f"  {p.device:<14} {p.description}")
    if cat and not rigs:
        print("Run `rigconf setup` to add these to config.toml.")


def cmd_setup(args):
    plan = engine.plan_setup(args.port, args.baud)
    for port, reason in plan.skipped:
        print(f"  skipped {port}: {reason}")
    if plan.found:
        print(f"Found {len(plan.found)} radio{'s' if len(plan.found) > 1 else ''}:")
        for f in plan.found:
            print(f"  {f.name:<14} {f.model:<8} {f.baud:>5} bps  {f.where:<14} {f.status}")
    else:
        print("No supported radios found.")
    if plan.gone:
        print(f"Not connected (kept in config): {', '.join(plan.gone)}")

    path = store.config_path()
    if plan.changed:
        engine.write_setup(plan)
        print(f"Wrote {path}")
    elif plan.found:
        print(f"{path} is up to date.")

    for model, names in plan.renamed.items():
        print(
            f"\nMore than one {model}, so they're named after their USB serial numbers: {', '.join(names)}.\n"
            f"Rename them in {path} to something more meaningful (before running discover)."
        )

    todo = [f.name for f in plan.new]
    if not todo:
        return 0
    if args.yes:
        go = True
    elif sys.stdin.isatty():
        go = input(f"\nRun discover for {', '.join(todo)} now? [Y/n] ").strip().lower() in ("", "y", "yes")
    else:
        go = False
    if not go:
        print("\nNext: " + "; ".join(f"rigconf -r {n} discover" for n in todo))
        return 0
    for name in todo:
        print(f"\n== {name} ==")
        cmd_discover(argparse.Namespace(rig=name, radio=None, port=None, baud=None, force=False))
    return 0


def cmd_discover(args):
    rig = resolve_rig(args)
    res = engine.discover(rig, force=args.force, rep=REP)
    mem = f" + {res.memories} memory channels ({res.in_use} in use)" if res.memories else ""
    print(f"{res.menus} menu items + {res.core} core settings{mem} -> {res.path}")


def cmd_capture(args):
    rig = resolve_rig(args)
    path, n = engine.capture(
        rig, args.name, only=args.only, exclude=args.exclude, with_vfo=args.with_vfo,
        with_memories=args.with_memories, note=args.note, force=args.force, rep=REP,
    )
    print(f"{rig.model.name} -> {path} ({n} settings)")


def cmd_apply(args):
    rig = resolve_rig(args)
    res = engine.apply_profile(
        rig, args.name, only=args.only, exclude=args.exclude, dry_run=args.dry_run, force=args.force, rep=REP
    )
    print_changes(res)
    return 1 if res.failures else 0


def cmd_undo(args):
    rig = resolve_rig(args)
    res = engine.undo(rig, dry_run=args.dry_run, rep=REP)
    print_changes(res)
    return 1 if res.failures else 0


def cmd_diff(args):
    rig = resolve_rig(args)
    diffs = engine.diff(rig, args.name, only=args.only, exclude=args.exclude, rep=REP)
    labels = {c.key: c.label for c in diffs}
    for c in diffs:
        print(fmt_row(c.key, labels, f"radio={c.old_text}", f"profile={c.new_text}"))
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
        means = meanings.describe(rig.radio, k, v)
        print(fmt_row(k, labels, engine.value_text(v, means)))


def cmd_list(args):
    rig = resolve_rig(args)
    for p in engine.profiles(rig.name):
        note = f"  {p.meta['note']}" if p.meta.get("note") else ""
        print(f"{p.name:<20} {len(p.settings):>4} settings  {p.meta.get('saved', '')}{note}")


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
        keys = engine.select(known, [f"@{name}"], [], rig.sections)
        print(f"@{name}: {rig.sections[name][0]}")
        for k in keys:
            print(f"  {k:<10} {labels.get(k, '')}")
        return 0

    print(f"Sections for {rig.name} ({radio.name}); use with --only / --exclude, e.g. --only @ssb,@tuner")
    for name, (desc, _) in rig.sections.items():
        n = len(engine.select(known, [f"@{name}"], [], rig.sections))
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
    p.add_argument("-r", "--rig", help="rig name from config.toml (default: the only connected rig)")
    p.add_argument("--radio", choices=sorted(radios.RADIOS), help="override radio model (default: ask the radio)")
    p.add_argument("--port", help="override serial port")
    p.add_argument("--baud", type=int, help="override baud rate (must match the radio's CAT RATE menu)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def filters(sp):
        sp.add_argument("--only", action="append", default=[], metavar="GLOB", help="only these keys or @sections, e.g. '@ssb,EX0303*,PC'")
        sp.add_argument("--exclude", action="append", default=[], metavar="GLOB", help="skip these keys or @sections")

    sub.add_parser("ports", help="list radio CAT ports and which rig is on each").set_defaults(fn=cmd_ports)

    sp = sub.add_parser("setup", help="find connected radios and add them to config.toml")
    sp.add_argument("-y", "--yes", action="store_true", help="run discover for new rigs without asking")
    sp.set_defaults(fn=cmd_setup)

    sp = sub.add_parser("discover", help="scan the radio for readable menu items (run once per rig)")
    sp.add_argument("--force", action="store_true", help="scan even if the radio ID doesn't match")
    sp.set_defaults(fn=cmd_discover)

    sp = sub.add_parser("capture", help="radio -> profile: read the radio's settings into profile NAME")
    sp.add_argument("name")
    sp.add_argument("-f", "--force", action="store_true", help="overwrite an existing profile")
    sp.add_argument("--with-vfo", action="store_true", help="also capture VFO A and B frequency, mode and width, and split")
    sp.add_argument("--with-memories", action="store_true", help="also capture the memory channels in use")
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
