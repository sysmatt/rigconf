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

# --- OPERATION SETTING > GENERAL  (@general) ---
EX030105 = "1"    # TUNER SELECT

# --- OPERATION SETTING > TX GENERAL  (@tx) ---
EX030401 = "100"  # HF MAX POWER

# --- Front panel  (@rx, @tx, @tuner, @power) ---
PC = "100"        # RF power
AC = "001"        # Antenna tuner
```

- **`apply` only writes keys that are in the file.** Trim a profile down to
  just the settings that change between antennas, and applying it leaves
  everything else alone.
- **Frequency, mode and width are left out by default**, so switching
  antennas doesn't retune the radio. Use `capture --with-vfo` to include them.
- **`--only` and `--exclude`** take comma-separated globs or `@sections`, on
  `capture`, `apply` and `diff`. For example,
  `rigconf apply ft8 --only @data` or `rigconf capture hexbeam --only @tuner,@power`.
- **Before writing, `apply` snapshots the old value of everything it's about
  to change** into `~/.local/state/rigconf/<rig>/snapshots/`. `undo`
  restores the latest snapshot, and running it again flips back.
- **Every write is read back.** Rejected or clamped values are reported,
  and `apply` exits non-zero.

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
| `@vfo` | frequency, mode, width |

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
- **Buttons**: one per profile. **Click to apply** it (only the values that
  differ are written). **Drag** buttons to rearrange them. **Right-click** to
  apply only some @sections, or for Diff, Dry run, Update from radio,
  Properties, Edit file, Rename and Delete.
- **Undo** (bottom right) puts back the values the last apply changed. Press
  it again (**Redo**) to re-apply them.
- **+ Capture…** reads the radio into a new profile, either everything or just
  the @sections you tick.

While WSJT-X or another program has the radio's CAT port open, the buttons are
greyed out and the window names that program. Close it to switch profiles. The
GUI opens the port only while an action runs.

Button text and tooltip are optional fields in the profile's `[meta]` table
(set them with **Properties…**, or edit the file by hand). Without them, the
button shows the profile name and the tooltip shows the capture note:

```toml
[meta]
button  = "Hex 20m"
tooltip = "Hexbeam, tuner off, 100 W"
```

The GUI and the CLI share the same files. A profile captured with the CLI
appears as a new button when the window next gets focus. Button order is
kept in `~/.config/rigconf/gui.toml`.

## Development

```
python3 -m pytest
```

The tests drive the real CLI and serial code against a fake radio on a
pseudo-terminal (`tests/fake_radio.py`). The GUI tests run when PySide6 is
installed and need no screen (Qt's offscreen platform).
The CLI and GUI are thin layers over `engine.py`, which does the work and
returns results instead of printing them.
