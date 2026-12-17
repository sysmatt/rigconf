"""Listing an icon theme's icons, without Qt."""

import base64

from rigconf.themeicons import theme_icons

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAQAAAAECAYAAACp8Z5+AAAAEklEQVR4nGP4z8DwHxkzkC4AADxAH+HggXe0AAAAAElFTkSuQmCC")  # a 4x4 red square


def make_theme(base, name, folders, inherits=""):
    """A theme NAME under BASE: FOLDERS is {folder: (context, [icon names])}."""
    d = base / name
    lines = ["[Icon Theme]", f"Name={name}", f"Directories={','.join(folders)}"]
    if inherits:
        lines.append(f"Inherits={inherits}")
    for folder, (context, icons) in folders.items():
        lines += ["", f"[{folder}]", f"Context={context}", "Size=48", "Type=Fixed"]
        (d / folder).mkdir(parents=True)
        for icon in icons:
            (d / folder / f"{icon}.png").write_bytes(PNG)
    (d / "index.theme").write_text("\n".join(lines) + "\n")


def test_icons_with_contexts_and_inherited_themes(tmp_path):
    make_theme(tmp_path, "mine", {"48x48/devices": ("Devices", ["radio", "antenna"])}, inherits="base")
    make_theme(tmp_path, "base", {"48x48/status": ("Status", ["radio", "weather-storm"])}, inherits="mine")
    make_theme(tmp_path, "hicolor", {"48x48/apps": ("Applications", ["rigconf"])})
    icons = theme_icons("mine", [tmp_path / "nowhere", tmp_path])
    assert icons == {"radio": "Devices", "antenna": "Devices", "weather-storm": "Status",
                     "rigconf": "Applications"}  # own theme wins; loops are fine; hicolor last
    assert theme_icons("missing", [tmp_path]) == {"rigconf": "Applications"}
