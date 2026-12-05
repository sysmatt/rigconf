"""Named groups of settings, used as @name in --only / --exclude.

Built-in sections come from radios.py and mean the same thing on every radio
(@ssb is the SSB mode menu whatever its address). Users can add their own in
config.toml, either for every rig or for one:

    [sections]
    antenna = ["@tuner", "@power"]

    [rigs.ft-dx10.sections]
    digital = ["@data", "MG", "EX0303*"]

A user section may refer to other sections, and replaces a built-in one of
the same name.
"""


def for_rig(radio, config, rig_name):
    """All sections for a rig: name -> (description, patterns)."""
    sections = dict(radio.sections())
    user = dict(config.get("sections", {}))
    user.update(config.get("rigs", {}).get(rig_name, {}).get("sections", {}))
    for name, patterns in user.items():
        if isinstance(patterns, str):
            patterns = [p.strip() for p in patterns.split(",") if p.strip()]
        sections[name] = ("config.toml: " + ", ".join(patterns), tuple(patterns))
    return sections


def expand(patterns, sections):
    """Replace every @name in PATTERNS with that section's key globs."""
    out = []

    def add(pattern, seen):
        if not pattern.startswith("@"):
            out.append(pattern)
            return
        name = pattern[1:]
        if name not in sections:
            raise SystemExit(f"unknown section @{name}; see `rigconf sections`")
        if name in seen:
            raise SystemExit(f"section @{name} refers to itself (via {' -> '.join('@' + s for s in seen)})")
        for p in sections[name][1]:
            add(p, seen + [name])

    for p in patterns:
        add(p, [])
    return out
