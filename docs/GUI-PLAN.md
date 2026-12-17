# rigconf-gui plan

Decisions about the GUI and the work still to do. The README describes what
exists; this file records what was agreed and why. Update both as work lands.

## Agreed so far (built)

- PySide6, optional `[gui]` extra, Linux only.
- One click applies a profile, no confirmation. Undo / Redo of the last apply.
- Shows when another program holds a rig's port; buttons greyed until it's closed.
- Optional button text, tooltip and color per profile, in the profile's `[meta]`.
- Tile matrix (steps 1-3 below), built 2026-12-17.
- Tile icons (step 4), built 2026-12-17.
- Emoji (step 5), built 2026-12-17: data from Emoji 18.0 / CLDR 48
  (1,923 emoji, `tools/gen_emoji.py`). The lists hide emoji the installed
  emoji font can't draw, found by checking the font at start-up (Noto Color
  Emoji here covers up to Emoji 17.0). A pasted emoji in the picker's search
  box is offered as typed.
- Theme icon browser (step 6), built 2026-12-17: lists the desktop icon
  theme and the themes it inherits (read from their `index.theme` files,
  `themeicons.py`), with search, a category filter, and `-symbolic` icons
  hidden by default. Icons load as they scroll into view.

All six steps of this plan are built.
- The CLI and GUI share the same files.
- Left out on purpose: "matches now" marks, always-on-top, 1-9 shortcut keys,
  rigctld (close WSJT-X before switching profiles).

## Tile matrix, icons and emoji (agreed 2026-12-17)

### Grid

- Buttons become **square tiles of a fixed size** in a grid of rows x columns.
  The window sizes itself to fit the grid; adding a row or column grows it.
  (Changed after testing on GNOME/Wayland, where a fixed-size window didn't
  follow the grid and tiles were cut off: the window now resizes itself
  whenever the grid changes size, can also be resized by hand, and the grid
  scrolls if the window is smaller than it.)
- Defaults (in `gui.toml`, `[defaults]`): `tile = 96` (pixels), `rows = 3`,
  `cols = 4`. Each rig has its own grid size and tile positions. Tile size
  can also be changed from the right-click menu (Small / Medium / Large).
- **Drag** a tile to another slot. Dropping on an empty slot moves it;
  dropping on another tile **swaps** the two. Positions are saved in
  `gui.toml` straight away.
- **Placement on load**: a profile with no saved position (new, or captured
  with the CLI) goes in the first empty slot, reading left to right, top to
  bottom. If there's no empty slot, rows are added at the bottom and the
  grid's saved size is updated. Saved positions outside the grid, or two
  profiles in one slot, are treated as "no position". A deleted profile frees
  its slot.
- Empty slots show as a faint dashed outline, so you can see where tiles can go.
- **Right-click on a tile or an empty slot** adds: Insert row above / below,
  Insert column left / right, Remove this row / column (only offered when it's
  empty). Right-click on an empty slot also offers "Capture a new profile here…".
- Replaces the old drag-to-reorder list and `[order]` in `gui.toml`; an
  existing order is carried over into the first rows.

`gui.toml` looks like this (one tile per line, easier to edit by hand than
an inline table):

```toml
last_rig = "ft-dx10"

[defaults]
tile = 96
rows = 3
cols = 4

[grid."ft-dx10"]
rows = 3
cols = 4

[grid."ft-dx10".tiles]
"hexbeam" = [0, 0]      # [row, column]
"dipole" = [0, 1]
```

### Tile contents

- Text **wraps** inside the tile (up to 3 lines, then cut short with "…").
  A line break can also be typed in Properties (the text field becomes two
  lines high).
- Optional **graphic** above the text (or filling the tile if there's no
  text). Stored as `icon` in the profile's `[meta]`, one of:
  - `icon = "file:hexbeam.png"`: an image (PNG, SVG, JPG) picked with a file
    dialog and copied into `~/.config/rigconf/<rig>/icons/`, so the profile
    keeps working if the original moves.
  - `icon = "emoji:📡"`: one emoji drawn large.
  - `icon = "theme:network-wireless"`: an icon from the desktop's icon theme
    (Breeze, Adwaita...). These differ between desktops; a missing one falls
    back to no icon.
- Color (border and tint) works as it does now.
- **Icon only** (`icon_only = true`): the graphic fills the tile and the text
  is left off (it's still the tooltip's fallback). Added while building
  step 4, for tiles that are just a picture.

### Emoji (decided 2026-12-17)

- Emoji can be used in button text and as the graphic. They need a color
  emoji font (Noto Color Emoji); without one they show as plain symbols.
- **Data**: generated once from Unicode's `emoji-test.txt` (names, categories,
  every emoji including flags, keycaps and joined ones like 👨‍🔧) and CLDR's
  annotations (keywords, so "radio" finds 📻 and "dish" finds 📡), shipped as
  a Python data file like `values.py`. Skin-tone variants are left out
  (about 1,900 emoji). rigconf never downloads anything itself.
- **Colon search** in every text field (button text, tooltip, note): type `:`
  and two or more letters (`:sat`) and a popup lists matching emoji, matching
  the start of any word in the name or keywords. Up/Down to choose,
  Enter/Tab inserts the emoji in place of `:sat`, Esc or space closes it.
  Only triggers when the `:` starts a word, so `20m:FT8` and `Tuner: on`
  don't pop anything up.
- **Grid picker**: a 🙂 button beside the button-text field opens a popup
  grid by category with a search box, the same data. The icon chooser's
  "Emoji" option uses it too.
- The desktop's own picker (KDE Meta+. / GNOME Ctrl+.) keeps working too.

### Effort and order

| # | Part | Size |
|---|---|---|
| 1 | Grid model, `gui.toml` storage, placement rules, carrying over the old order | small, **done** |
| 2 | Tile grid widget: drawing, wrapped text, drag to move / swap, window fits grid | medium, **done** |
| 3 | Right-click insert / remove rows and columns, tile size | small, **done** |
| 4 | Icons: image file (copied), emoji, theme icon; icon row in Properties | medium, **done** |
| 5 | Emoji data, colon search, grid picker | medium, **done** |
| 6 | Theme icon browser (searchable list of the theme's icons) | medium, **done** |

Steps 1-3 give the matrix and can be tested on their own. 4-5 add graphics
and emoji, and 6 can come last (until then a theme icon name can be typed in).
Tests and README are updated with each step.
