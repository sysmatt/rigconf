"""Find radios: which serial ports are Yaesu CAT ports, what's on them, at what baud.

The FTDX10, FT-991A and FT-891 each have a built-in Silicon Labs CP2105 dual
UART. Its first interface (-if00-port0) is the CAT port; the second carries TX
control (PTT/keying) and is never touched here. The /dev/serial/by-id name
contains the chip's serial number, so it identifies the radio itself, whatever
USB socket it's plugged into.

Probing only ever sends "ID;" (a read), so it is safe on any radio.
"""

import glob
import os
import re
import time

import serial

BY_ID = "/dev/serial/by-id"
BAUDS = (38400, 19200, 9600, 4800)  # the CAT RATE menu's choices, most likely first
PROBE_TIMEOUT = 0.5
PROBE_ASKS = 3  # times to ask "ID;" at a baud where the radio answers "?;"
# After an error (including garbage from a probe at the wrong baud) the FT-891
# ignores everything for 0.5-1 s, so wait this long before asking again.
DEAF = 1.2

# ID answer -> (radio key in radios.RADIOS, default rig name)
MODELS = {
    "0761": ("ftdx10", "ft-dx10"),
    "0670": ("ft991a", "ft-991a"),
    "0570": ("ft991a", "ft-991"),
    "0650": ("ft891", "ft-891"),
}


def default_name(radio_key):
    """Default rig name for a radio model key, e.g. 'ftdx10' -> 'ft-dx10'."""
    return next(name for key, name in MODELS.values() if key == radio_key)


def cat_ports():
    """By-id paths that look like a Yaesu radio's CAT port."""
    return sorted(p for p in glob.glob(os.path.join(BY_ID, "*")) if is_cat_port(p))


def is_cat_port(path):
    name = os.path.basename(path)
    return "CP210" in name and name.endswith("-if00-port0")


def usb_serial(path):
    """The USB chip's serial number from a by-id path, or None."""
    m = re.search(r"_([0-9A-Za-z]+)-if\d+-port\d+$", os.path.basename(path))
    return m.group(1) if m else None


def same_port(a, b):
    return a == b or os.path.realpath(a) == os.path.realpath(b)


def port_users(path):
    """Names of other processes that have PATH open (Linux /proc), e.g. ['wsjtx']."""
    real = os.path.realpath(path)
    me = str(os.getpid())
    users = set()
    for fd in glob.glob("/proc/[0-9]*/fd/*"):
        pid = fd.split("/")[2]
        if pid == me:
            continue
        try:
            if os.readlink(fd) == real:
                with open(f"/proc/{pid}/comm") as f:
                    users.add(f.read().strip())
        except OSError:
            continue
    return sorted(users)


def probe(path, bauds=BAUDS, timeout=PROBE_TIMEOUT):
    """Return (baud, radio ID) for the radio on PATH, or None if nothing answers.

    Raises OSError if the port can't be opened.
    """
    for i, baud in enumerate(bauds):
        if i:
            time.sleep(DEAF)  # the last try may have been garbage to the radio
        ser = serial.Serial()
        ser.port, ser.baudrate, ser.timeout = path, baud, 0.05
        ser.exclusive = True
        ser.rts = ser.dtr = False  # never key the transmitter by opening the port
        ser.open()
        try:
            ser.reset_input_buffer()
            # Plain "ID;": the FT-891 answers a leading ";" (an empty command)
            # with "?;" and then ignores what follows. If junk from a probe at
            # the wrong baud gets glued onto our command, the radio answers
            # "?;": it's at this baud, so wait until it listens and ask again.
            ser.write(b"ID;")
            buf, deadline, asks = b"", time.monotonic() + timeout, 1
            while time.monotonic() < deadline:
                buf += ser.read(64)
                if m := re.search(rb"ID([0-9A-Fa-f]{4});", buf):
                    return baud, m.group(1).decode()
                if b"?;" in buf and asks < PROBE_ASKS:
                    time.sleep(DEAF)
                    ser.reset_input_buffer()
                    ser.write(b"ID;")
                    buf, deadline, asks = b"", time.monotonic() + timeout, asks + 1
        finally:
            ser.close()
    return None
