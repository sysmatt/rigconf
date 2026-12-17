# rigconf

Capture Yaesu transceiver settings into named profiles, and apply them
back, from the command line over the radio's own USB CAT port.

```
rigconf capture hexbeam     # radio -> ~/.config/rigconf/<rig>/profiles/hexbeam.toml
rigconf apply dipole        # profile -> radio (only what differs, verified)
rigconf diff hexbeam        # what's different right now?
rigconf undo                # put back what the last apply changed
```

Supported: **FTDX10**, **FT-991A** (and FT-991), **FT-891**. All three use
Yaesu's "newcat" CAT dialect, where almost every menu item can be read and
written with the `EX` command. Hamlib doesn't model those menus, so rigconf
talks to the serial port directly.

## Install

```
pipx install .            # or: pip install -e .
pipx install ".[gui]"     # also installs rigconf-gui (needs PySide6)
```

To add the GUI to an existing install: `pipx inject rigconf PySide6`.

## Set up

1. Turn the radios on, connect them by USB, and let rigconf find them:

   ```
   rigconf setup
   ```

   ```
   Found 2 radios:
     ft-dx10        FTDX10   38400 bps  USB 01A2B3C4   new
     ft-891         FT-891   38400 bps  USB 05E6F7A8   new
   Wrote ~/.config/rigconf/config.toml
   Run discover for ft-dx10, ft-891 now? [Y/n]
   ```

   It looks for each radio's CAT port (`/dev/serial/by-id/...-if00-port0`),
   asks it `ID;` at each CAT RATE until it answers, and adds a
   `[rigs.<name>]` table to `config.toml`. It never changes the radio's baud
   rate; it uses whatever the radio is set to.

   - **Names** default to the model: `ft-dx10`, `ft-991a`, `ft-891`. If
     there's more than one of a model, they're named after their USB serial
     numbers (`ft-891-c3f5`); rename them in `config.toml` to something
     meaningful, before running discover.
   - **Re-run it any time.** Known radios are recognised by their USB
     serial number, whatever socket they're in; your edits to `config.toml`
     are kept; new radios are added; radios that aren't plugged in stay in
     the config. If a radio's CAT RATE changed, `baud` is updated.
   - **Choosing a rig:** `-r NAME` (any case). Without it, rigconf uses the
     only connected rig, and asks you to pick if several are connected.
   - `rigconf ports` shows which rig is on which port, and what else has a
     port open.

   `config.toml` can also be written by hand:

   ```toml
   [rigs.ft-dx10]
   radio = "ftdx10"     # ftdx10, ft991a or ft891
   port  = "/dev/serial/by-id/usb-Silicon_Labs_CP2105_Dual_USB_to_UART_Bridge_Controller_XXXXXXXX-if00-port0"
   baud  = 38400        # must match the radio's CAT RATE menu

   # optional per rig: timeout = 0.5, stopbits = 1, rts = false, dtr = false
   ```

   RTS and DTR are held low by default so opening the port can't key the
   transmitter. If the radio's **CAT RTS** menu is ON, either turn it off or
   set `rts = true`.

2. Let rigconf find which menus your radio answers to (one-time, under a
   minute; `setup` offers to do this for new rigs):

   ```
   rigconf discover            # or: rigconf -r ft-991a discover
   ```

   This writes `~/.config/rigconf/<rig>/items.toml`, listing every setting
   rigconf will read and write. Menu items appear as raw keys like
   `EX030102`, labelled from Yaesu's CAT manual (`src/rigconf/menus.py`).
   Delete any line you never want rigconf to touch. Re-running `discover`
   keeps your edited labels. Menu items the radio answers but the manual
   doesn't list (newer firmware) are reported and left out; add one by hand
   if you know what it is.

   A few menus are never written, even if a profile lists them: CAT RATE,
   CAT TOT and CAT RTS (changing them mid-session cuts the link), REF FREQ
   ADJ (calibration), and reset/version/ID items. Two core settings are
   adjusted so they round-trip: AGC AUTO-FAST/MID/SLOW (`GT0` 4/5/6) is
   stored as AUTO (4), the only AUTO value CAT can set; and the tuner
   (`AC`) is never written as "start tuning", since that transmits.

Close WSJT-X, flrig or anything else holding the CAT port while rigconf
runs; rigconf checks, and tells you which program has it open.

## Profiles

A profile is a plain TOML file you can edit by hand. Settings are grouped
in blocks that follow the radio's menu, and each block names the `@section`
that selects it:

```toml
[meta]
rig = "ft-dx10"
radio = "ftdx10"
saved = "2026-10-17T09:30:00-04:00"
note = "hexbeam via tuner"

[settings]

# --- RADIO SETTING > MODE SSB  (@ssb) ---
EX010104 = "0300"  # AGC FAST DELAY: 300 msec
EX010107 = "05"    # LCUT FREQ: 300 Hz

# --- OPERATION SETTING > GENERAL  (@general) ---
EX030105 = "1"     # TUNER SELECT: EXT1

# --- Front panel  (@rx, @tx, @tuner, @power) ---
PC = "100"         # RF power: 100 W
AC = "001"         # Antenna tuner: ON
```

Each comment gives the menu name and what the value means, taken from the
CAT manual. A plain number with no unit (a gain of `050`) gets no
explanation, as it needs none. To see the choices for a setting, look it up
in the rig's `items.toml`. Each line there lists the values the manual
allows, e.g. `EX030105 = "TUNER SELECT"  # 0: INT 1: EXT1 2: EXT2 3: EXT3`.
`apply`, `diff` and the GUI show values the same way: `2 (EXT2) -> 1 (EXT1)`.

- **`apply` only writes keys that are in the file.** Trim a profile down to
  just the settings that change between antennas, and applying it leaves
  everything else alone.
- **Frequency, mode and width are left out by default**, so switching
  antennas doesn't retune the radio. Use `capture --with-vfo` to include them
  (`@vfo`: VFO-A and VFO-B frequency, mode, narrow and width, and split, as
  far as the radio supports them), or `--only @vfo` for a profile that just
  tunes the radio. On apply they're written last, mode before frequency and
  width, because changing the mode resets the width.
- **`--only` and `--exclude`** take comma-separated globs or `@sections`, on
  `capture`, `apply` and `diff`. For example,
  `rigconf apply ft8 --only @data` or `rigconf capture hexbeam --only @tuner,@power`.
- **Before writing, `apply` snapshots the old value of everything it's about
  to change** into `~/.local/state/rigconf/<rig>/snapshots/`. `undo`
  restores the latest snapshot, and running it again flips back.
- **Every write is read back.** Rejected or clamped values are reported,
  and `apply` exits non-zero. Some settings switch relays and take a moment
  to show their new value. rigconf re-reads for up to 1.5 s before calling
  one a failure, and the line then says e.g. `ok (took 0.3s)`.

### Switching tuners

When a profile changes TUNER SELECT (internal ↔ external), the radio turns
the tuner off by itself and briefly refuses tuner commands while it switches
over. So when TUNER SELECT changes, `apply` does this:

1. turns the tuner off,
2. writes the other settings, including TUNER SELECT,
3. writes the profile's tuner on/off state last, even if it already matched
   before the switch. It then watches the tuner until it has held that state
   for 2 s, writing it again if the radio drops it (giving up after 8 s).

That apply takes a few seconds longer, and the tuner line looks like this:

```
AC  Antenna tuner  001 -> 001  ok (set last, after the tuner switch; written 2x, 2.8s)
```

`001 -> 001` and `written 2x` are normal. They mean the radio turned the
tuner off after the switch and rigconf turned it back on. rigconf never
writes the value that starts a tune cycle, so applying a profile never
transmits.

### Memory channels

Memory channels can go in a profile too. Like frequency and mode, they're
left out unless you ask:

```
rigconf capture chans --only @memories     # just the memory channels
rigconf capture shack --with-memories      # everything, plus the channels
```

Each channel in use is one line, read and written with the `MT` command
(frequency, mode, clarifier, tone mode, repeater shift and the channel's
name tag). The comment spells it out:

```toml
# --- Memory channels  (@memories) ---
MT001 = "014074000+000000C000000FT8 20      "  # Memory 001: 14.074 MHz DATA-U "FT8 20"
MTP1L = "007000000+0000002000000            "  # PMS P1L: 7.000 MHz USB
```

- **Empty channels aren't recorded.** Applying the profile fills in or
  overwrites the channels it lists and leaves all others alone.
- **CAT can't erase a channel**, so `undo` after an apply that filled an
  empty channel leaves it filled and says so. Clear it on the radio.
- **The tone frequency itself isn't stored** in the channel by the CAT
  command, only whether CTCSS/DCS is on. The FM menus' tone settings are
  separate menu items, in the `@fm` section.
- `discover` lists the channels in `items.toml` (001–099 and the PMS pairs
  P1L–P9U; 001–117 on the FT-991A). An empty channel looks the same as an
  unsupported command, so if no channel is in use when you run it, the
  channels are left out: store one and run `discover` again.

Other commands: `list`, `show NAME`, `apply -n` (dry run), and
`raw ID PC EX010101` for poking at the radio directly.

## Sections

Sections are named groups of settings. The built-in ones mean the same thing
on every supported radio, so `@ssb` is the SSB mode menu wherever the radio
keeps it. `rigconf sections` lists them with how many settings each covers,
and `rigconf sections tuner` shows exactly which.

| Section | What |
|---|---|
| `@ssb` `@am` `@fm` `@data` `@rtty` `@cw` | per-mode menus |
| `@keyer` `@general` `@rx-dsp` `@tx-audio` `@tx` `@tuning` `@display` `@agc` `@dvs` | the other menu groups |
| `@rx` | preamp, attenuator, RF gain, AGC, NB, NR, notch |
| `@tuner` | tuner on/off and TUNER SELECT |
| `@power` | RF power and per-band max power |
| `@vfo` | VFO A and B frequency, mode, narrow and width; split |
| `@memories` | memory channels in use (`MT001`…) |

Define your own in `config.toml`, for all rigs or for one. They can use
other sections, globs and plain keys:

```toml
[sections]
antenna = ["@tuner", "@power"]

[rigs.ft-dx10.sections]
digital = ["@data", "@tx-audio", "MG"]
```

Then `rigconf capture hexbeam --only @antenna` makes a small profile that
holds just the antenna settings, and `rigconf apply hexbeam` switches only
those.

## GUI

`rigconf-gui` is a small window for switching profiles with one click:

- **Rig list** (top): your configured rigs, each marked connected (green),
  not connected (grey) or *in use by* another program (orange). It updates
  every few seconds. **Set up radios…** at the bottom does what
  `rigconf setup` does: it finds radios, lets you rename new ones, and scans them.
- **Tiles**: one square button per profile, in a grid. **Click to apply** it
  (only the values that differ are written). **Drag** a tile to another slot
  to move it; dropping it on another tile swaps the two. **Right-click** a
  tile to apply only some @sections, or for Diff, Dry run, Update from radio,
  Properties, Color, Edit file, Rename and Delete.
- **Grid**: right-click a tile (its **Grid** menu) or an empty slot to insert
  a row or column, remove an empty one, or change the tile size (Small,
  Medium, Large). Right-click an empty slot to capture a new profile into it.
  The window resizes itself to fit the grid whenever the grid changes size.
  You can also resize it yourself; if it's smaller than the grid (or the grid
  is bigger than the screen), the grid scrolls.
- **Undo** (bottom right) puts back the values the last apply changed. Press
  it again (**Redo**) to re-apply them.
- **+ Capture…** reads the radio into a new profile: all menu and front-panel
  settings or just the @sections you tick, plus, if you tick them, frequency /
  mode / width (VFO A and B, split) and the memory channels in use.

While WSJT-X or another program has the radio's CAT port open, the buttons are
greyed out and the window names that program. Close it to switch profiles. The
GUI opens the port only while an action runs.

Button text, tooltip, color and icon are optional fields in the profile's
`[meta]` table. Set them with **Properties…** (or when capturing), pick a color quickly
from the right-click **Color** menu, or edit the file by hand. Without them,
the button shows the profile name, the tooltip shows the capture note, and the
button takes the theme's colors:

```toml
[meta]
button  = "Hex 20m"
tooltip = "Hexbeam, tuner off, 100 W"
color   = "#43a047"
icon    = "emoji:📡"
```

The color picker offers eight standard colors (red, orange, yellow, green,
cyan, blue, purple, pink), a color chooser, or any `#rrggbb` typed in. The
color is used for the button's outline and a light tint behind its text, so
the text stays readable in light and dark themes.

A tile can show a graphic above its text (**Icon** in Properties or when
capturing), or the graphic alone with **Icon only** (`icon_only = true`):

- **Image…**: a PNG, SVG, JPG (or GIF, BMP, WebP, ICO) file. It's copied
  into `~/.config/rigconf/<rig>/icons/`, so the profile keeps working if the
  original moves or is deleted: `icon = "file:hexbeam.png"`.
- **Emoji…**: one emoji drawn large, chosen in the emoji picker (below):
  `icon = "emoji:📡"`.
- **Theme icon…**: an icon from your desktop's icon theme (Yaru, Adwaita,
  Breeze…), picked from a browser with search and a category filter
  (Devices, Status, Applications…): `icon = "theme:network-server"`. One-color
  `-symbolic` icons are hidden unless you tick the box. Icon themes differ
  between desktops, so a profile copied to another desktop may lose its
  graphic.

If the image file is missing or the theme has no such icon, the tile shows
its text without a graphic.

**Emoji** can go in the button text, tooltip and note too:

- Type `:` and the start of a name, e.g. `:sat` or `:anten`, and a list of
  matching emoji pops up. ↑/↓ choose, Enter or Tab puts the emoji in place
  of `:sat`, and Esc or a space closes the list. Keywords count as well, so
  `:dish` finds 📡 and `:wave` finds 🌊 and 👋. It only pops up for a `:` at
  the start of a word, so `20m:FT8` or `Tuner: on` type normally.
- The 🙂 button beside the button text opens the **emoji picker**: emoji by
  category, or search by name. You can also paste an emoji into its search
  box.
- The desktop's own picker (Meta+. on KDE, Ctrl+. on GNOME) works too.

Emoji need a color emoji font such as Noto Color Emoji. The lists only offer
the emoji your font can draw (new emoji arrive in fonts a year or so after
Unicode adds them).

Text that doesn't fit on one line wraps, up to three lines (two under a
graphic). To choose where it breaks, press Enter in the button text field;
in the file that's a `\n` (`button = "FT8\nlow power"`).

The GUI and the CLI share the same files. A profile captured with the CLI
appears in the first empty slot when the window next gets focus; if the grid
is full, a row is added at the bottom.

The layout is kept in `~/.config/rigconf/gui.toml`: the tile size and the
grid size for new rigs under `[defaults]`, and each rig's grid and tile
positions (`[row, column]`, counted from 0 at the top left). It's fine to edit
with the GUI closed:

```toml
[defaults]
tile = 96     # pixels
rows = 3      # grid size for a rig seen for the first time
cols = 4

[grid."ft-dx10"]
rows = 3
cols = 4

[grid."ft-dx10".tiles]
"hexbeam" = [0, 0]
"dipole" = [0, 1]
```

## Development

```
python3 -m pytest
```

The tests drive the real CLI and serial code against a fake radio on a
pseudo-terminal (`tests/fake_radio.py`). The GUI tests run when PySide6 is
installed and need no screen (Qt's offscreen platform).
The CLI and GUI are thin layers over `engine.py`, which does the work and
returns results instead of printing them.

To try rigconf without a radio, `python3 tools/demo.py` simulates an FTDX10
and an FT-891, sets up sample profiles in `~/.cache/rigconf-demo` (your real
config isn't touched) and opens the GUI on them. `python3 tools/demo.py --
-r ft-dx10 apply ft8` runs a CLI command instead, `--held ft-891` shows a rig
as held by another program, and `--fresh` starts over. It needs PySide6 and
pyserial, and runs straight from a checkout.

`src/rigconf/emoji_data.py` is generated by `tools/gen_emoji.py` from
Unicode's `emoji-test.txt` and CLDR's English annotations; see that script to
update it for a newer Unicode version.
