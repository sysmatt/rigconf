"""Show exactly what a radio answers on its CAT port, one command at a time.

    python3 tools/catdebug.py PORT [BAUD]

PORT is the radio's CAT port (see `rigconf ports`); BAUD defaults to 9600.
Only read commands are sent, so it's safe on any radio. Each test opens the
port fresh, sends one thing, and prints every byte that comes back within a
second, with timings. Close rigconf and anything else using the port first.
"""

import sys
import time

import serial

sys.path.insert(0, __file__.rsplit("/tools/", 1)[0] + "/src")
from rigconf import detect  # noqa: E402
from rigconf.cat import Rig  # noqa: E402


def raw(port, baud, send, *, stopbits=1, timeout=0.05, settle=0.0, label=""):
    ser = serial.Serial()
    ser.port, ser.baudrate, ser.timeout = port, baud, timeout
    ser.stopbits = serial.STOPBITS_TWO if stopbits == 2 else serial.STOPBITS_ONE
    ser.rts = ser.dtr = False
    ser.exclusive = True
    ser.open()
    try:
        ser.reset_input_buffer()
        if settle:
            time.sleep(settle)
        t0 = time.monotonic()
        ser.write(send)
        ser.flush()
        got, first = b"", None
        while time.monotonic() - t0 < 1.0:
            chunk = ser.read(64)
            if chunk and first is None:
                first = time.monotonic() - t0
            got += chunk
        when = f"first byte after {first * 1000:.0f} ms" if first is not None else "nothing"
        print(f"  {label or send!r:<34} -> {got!r}  ({when})")
    finally:
        ser.close()
    time.sleep(0.2)


def after_error(port, baud, first, wait):
    """Send FIRST (something that draws "?;"), wait, then ask ID: still deaf?"""
    ser = serial.Serial()
    ser.port, ser.baudrate, ser.timeout = port, baud, 0.05
    ser.rts = ser.dtr = False
    ser.open()
    try:
        ser.reset_input_buffer()
        ser.write(first)
        time.sleep(wait)
        ser.write(b"ID;")
        got, t0 = b"", time.monotonic()
        while time.monotonic() - t0 < 1.0:
            got += ser.read(64)
        print(f"  {first.decode():<10} then ID; {wait * 1000:>5.0f} ms later -> {got!r}")
    finally:
        ser.close()
    time.sleep(0.2)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    port = sys.argv[1]
    baud = int(sys.argv[2]) if len(sys.argv) > 2 else 9600
    print(f"pyserial {serial.__version__}, {port} at {baud}\n")

    print("Raw, one command per fresh open (1 stop bit):")
    for cmd in (b";ID;", b"ID;", b"AI;", b";AI;", b"FA;", b"PC;", b"EX0101;", b"EX010101;"):
        raw(port, baud, cmd)
    raw(port, baud, b"AI;", timeout=0.5, label="AI; (timeout 0.5 like Rig)")
    raw(port, baud, b"AI;", settle=0.3, label="AI; (300 ms after open)")
    raw(port, baud, b"ID;AI;FA;", label="ID;AI;FA; in one write")

    print("\nRaw, 2 stop bits:")
    for cmd in (b";ID;", b"AI;"):
        raw(port, baud, cmd, stopbits=2)

    print("\nHow long after a \"?;\" does the radio ignore commands?")
    print("(MT099 is memory channel 99: \"?;\" if it's empty, else its contents)")
    for first in (b";", b"EX010101;", b"MT099;"):
        for wait in (0.05, 0.5, 0.8, 1.0, 1.2):
            after_error(port, baud, first, wait)

    print("\nrigconf's own probe (all bauds, as setup does it):")
    print(f"  {detect.probe(port)}")
    time.sleep(0.2)

    print("\nrigconf's own Rig class, an error then a read (holdoff 1.2 s like the FT-891):")
    try:
        with Rig(port, baud, holdoff=1.2) as r:
            try:
                r.query("EX010101")
            except Exception as e:  # noqa: BLE001
                print(f"  EX010101 -> {type(e).__name__}")
            t0 = time.monotonic()
            print(f"  then ID -> {r.query('ID')!r} after {time.monotonic() - t0:.2f} s")
    except Exception as e:  # noqa: BLE001
        print(f"  {type(e).__name__}: {e}")
    time.sleep(0.2)

    print("\nrigconf's own Rig class:")
    for stopbits in (1, 2):
        try:
            with Rig(port, baud, stopbits=stopbits) as r:
                print(f"  stopbits={stopbits}: open ok, ID={r.query('ID')!r} FA={r.query('FA')!r}")
        except Exception as e:  # noqa: BLE001 -- we want to see whatever it is
            print(f"  stopbits={stopbits}: {type(e).__name__}: {e}")
        time.sleep(0.2)


if __name__ == "__main__":
    main()
