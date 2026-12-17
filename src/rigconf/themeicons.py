"""The icon names an icon theme offers, for the GUI's theme icon browser. No Qt.

Icon themes follow the freedesktop Icon Theme spec: <base>/<theme>/index.theme
lists the theme's folders, each with a Context (Actions, Devices, Status...),
and the themes it inherits from. An icon's name is its file name without the
extension, in any of those folders.
"""

import configparser
from pathlib import Path

EXTENSIONS = (".png", ".svg", ".svgz", ".xpm")


def _index(base_dirs, theme):
    """(theme folders, parsed index.theme) for THEME, or ([], None)."""
    dirs = [Path(b) / theme for b in base_dirs if (Path(b) / theme).is_dir()]
    for d in dirs:
        index = d / "index.theme"
        if index.is_file():
            cp = configparser.ConfigParser(strict=False, interpolation=None)
            cp.optionxform = str
            try:
                cp.read(index, encoding="utf-8")
            except (configparser.Error, UnicodeDecodeError):
                continue
            return dirs, cp
    return dirs, None


def theme_icons(theme, base_dirs, _seen=None):
    """{icon name: context} for THEME and the themes it inherits (hicolor last).
    BASE_DIRS are where themes live, e.g. ~/.local/share/icons, /usr/share/icons."""
    seen = _seen if _seen is not None else set()
    if not theme or theme in seen:
        return {}
    seen.add(theme)
    dirs, index = _index(base_dirs, theme)
    icons = {}
    if index is not None and index.has_section("Icon Theme"):
        head = index["Icon Theme"]
        folders = [f.strip() for key in ("Directories", "ScaledDirectories")
                   for f in head.get(key, "").split(",") if f.strip()]
        for folder in folders:
            context = index.get(folder, "Context", fallback="Other") if index.has_section(folder) else "Other"
            for d in dirs:
                path = d / folder
                if not path.is_dir():
                    continue
                for f in path.iterdir():
                    if f.suffix in EXTENSIONS:
                        icons.setdefault(f.stem, context)
        inherits = [t.strip() for t in head.get("Inherits", "").split(",") if t.strip()]
    else:
        inherits = []
    if theme != "hicolor" and "hicolor" not in inherits:
        inherits.append("hicolor")
    for parent in inherits:
        for name, context in theme_icons(parent, base_dirs, seen).items():
            icons.setdefault(name, context)
    return icons
