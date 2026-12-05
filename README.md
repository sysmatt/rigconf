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

A profile is a plain TOML file you can edit by hand:

```toml
[meta]
rig = "dx10"
radio = "ftdx10"
saved = "2026-10-17T09:30:00-04:00"

[settings]
EX030105 = "1"  # TUNER SELECT
PC = "100"      # RF power
AC = "001"      # antenna tuner
```

- **`apply` only writes keys that are in the file.** Trim a profile down to
  just the settings that change between antennas, and applying it leaves
  everything else alone.
- **Frequency, mode and width are left out by default**, so switching
  antennas doesn't retune the radio. Use `capture --with-vfo` to include them.
- **`--only` and `--exclude`** take comma-separated globs, on `capture`,
  `apply` and `diff`. For example, `rigconf capture tuner --only 'EX03*,AC,PC'`.
- **Before writing, `apply` snapshots the old value of everything it's about
  to change** into `~/.local/state/rigconf/<rig>/snapshots/`. `undo`
  restores the latest snapshot, and running it again flips back.
- **Every write is read back.** Rejected or clamped values are reported,
  and `apply` exits non-zero.

Other commands: `list`, `show NAME`, `apply -n` (dry run), and
`raw ID PC EX010101` for poking at the radio directly.

## Development

```
python3 -m pytest
```

The tests drive the real CLI and serial code against a fake radio on a
pseudo-terminal (`tests/fake_radio.py`).
