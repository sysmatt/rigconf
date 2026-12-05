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
```

## Set up

1. Find the port. The radio's USB connection shows up as two serial ports.
   CAT is the **Enhanced** one, usually `...-if00-port0`.

   ```
   rigconf ports
   ```

2. Create `~/.config/rigconf/config.toml`:

   ```toml
   default_rig = "dx10"

   [rigs.dx10]
   radio = "ftdx10"
   port  = "/dev/serial/by-id/usb-Silicon_Labs_CP2105_Dual_USB_to_UART_Bridge_Controller_XXXXXXXX-if00-port0"
   baud  = 38400        # must match the radio's CAT RATE menu

   [rigs.991]
   radio = "ft991a"
   port  = "/dev/serial/by-id/..."
   baud  = 38400

   # optional per rig: timeout = 0.5, stopbits = 1, rts = false, dtr = false
   ```

   RTS and DTR are held low by default so opening the port can't key the
   transmitter. If the radio's **CAT RTS** menu is ON, either turn it off or
   set `rts = true`.

3. Let rigconf find which menus your radio answers to (one-time, under a
   minute):

   ```
   rigconf discover            # or: rigconf -r 991 discover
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
runs.

## Profiles

A profile is a plain TOML file you can edit by hand. Settings are grouped
in blocks that follow the radio's menu, and each block names the `@section`
that selects it:

```toml
[meta]
rig = "dx10"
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

[rigs.dx10.sections]
digital = ["@data", "@tx-audio", "MG"]
```

Then `rigconf capture hexbeam --only @antenna` makes a small profile that
holds just the antenna settings, and `rigconf apply hexbeam` switches only
those.

## Development

```
python3 -m pytest
```

The tests drive the real CLI and serial code against a fake radio on a
pseudo-terminal (`tests/fake_radio.py`).
