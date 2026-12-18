"""Yaesu CAT (newcat dialect) over a serial port.

Every Yaesu command used here follows the same shape:

    read:   KEY;          ->  KEY<value>;
    write:  KEY<value>;   ->  (nothing on success, "?;" on error)

so a setting is fully described by its KEY (e.g. "PC", "PA0", "EX010101")
and the value string the radio hands back.
"""

import time

import serial

SYNC_WAIT = 0.1  # seconds for the radio to answer a bare ";" before we drain it


class CatError(Exception):
    pass


class CatTimeout(CatError):
    pass


class Unsupported(CatError):
    """The radio answered "?;" -- command not valid in this radio/state."""


class Rig:
    def __init__(self, port, baud=38400, timeout=0.5, stopbits=1, rts=False, dtr=False):
        # Configure the control lines *before* opening: pyserial asserts
        # RTS/DTR on open by default, and on some setups that keys the
        # transmitter.
        self.ser = serial.Serial()
        self.ser.port = port
        self.ser.baudrate = baud
        self.ser.timeout = timeout
        self.ser.stopbits = serial.STOPBITS_TWO if stopbits == 2 else serial.STOPBITS_ONE
        self.ser.rts = rts
        self.ser.dtr = dtr
        # Lock the port while we use it, so a second rigconf (CLI and GUI at
        # once) gets a clear error instead of interleaving commands.
        self.ser.exclusive = True
        self._saved_ai = None

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    def open(self):
        try:
            self.ser.open()
        except serial.SerialException as e:
            if "lock" in str(e):
                raise serial.SerialException(f"{self.ser.port} is busy: another rigconf is using it") from None
            raise
        self._sync()
        # Auto-information mode makes the radio spew unsolicited updates;
        # turn it off for the session and put it back afterwards.
        try:
            ai = self.query("AI")
        except CatTimeout:
            self._sync()  # one more go, in case something else garbled it
            ai = self.query("AI")
        if ai != "0":
            self._saved_ai = ai
            self._send("AI0;")

    def close(self):
        if not self.ser.is_open:
            return
        try:
            if self._saved_ai is not None:
                self._send(f"AI{self._saved_ai};")
        finally:
            self.ser.close()

    def _sync(self):
        """Start the radio's command parser afresh.

        Opening the port can put a stray byte on the line, or leave the end
        of an earlier command (from a probe at the wrong baud) in the radio's
        buffer. Either one gets glued onto our first command, and the FT-891
        silently drops a command it can't parse, so the first query would
        just time out. A bare ";" ends whatever is pending; any "?;" it draws
        is thrown away.
        """
        self._send(";")
        time.sleep(SYNC_WAIT)
        self.ser.reset_input_buffer()

    def _send(self, text):
        self.ser.write(text.encode("ascii"))
        self.ser.flush()

    def _frame(self, deadline):
        buf = b""
        while time.monotonic() < deadline:
            chunk = self.ser.read_until(b";")
            buf += chunk
            if buf.endswith(b";"):
                return buf[:-1].decode("ascii", errors="replace").strip()
        raise CatTimeout(f"no reply from radio (partial: {buf!r})")

    def _await(self, key):
        """Read frames until the answer for KEY arrives, skipping strays."""
        deadline = time.monotonic() + self.ser.timeout * 2
        while True:
            frame = self._frame(deadline)
            if frame == "?":
                raise Unsupported(key)
            if frame.startswith(key):
                return frame[len(key):]

    def query(self, key):
        """Return the current value of KEY."""
        self._send(f"{key};")
        return self._await(key)

    def set(self, key, value):
        """Write KEY=value and return what the radio reads back afterwards.

        The read-back doubles as the error check: a rejected write shows up
        as "?;" ahead of the read reply.
        """
        self._send(f"{key}{value};{key};")
        deadline = time.monotonic() + self.ser.timeout * 2
        rejected = False
        while True:
            frame = self._frame(deadline)
            if frame == "?" and not rejected:
                rejected = True
            elif frame == "?":
                raise Unsupported(key)
            elif frame.startswith(key):
                actual = frame[len(key):]
                if rejected:
                    raise CatError(f"radio rejected {key}{value} (still {actual!r})")
                return actual

    def raw(self, text):
        """Send TEXT verbatim and return the first reply frame, if any."""
        if not text.endswith(";"):
            text += ";"
        self._send(text)
        try:
            return self._frame(time.monotonic() + self.ser.timeout)
        except CatTimeout:
            return None
