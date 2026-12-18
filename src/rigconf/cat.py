"""Yaesu CAT (newcat dialect) over a serial port.

Every Yaesu command used here follows the same shape:

    read:   KEY;          ->  KEY<value>;
    write:  KEY<value>;   ->  (nothing on success, "?;" on error)

so a setting is fully described by its KEY (e.g. "PC", "PA0", "EX010101")
and the value string the radio hands back.
"""

import time

import serial

RETRY_WAIT = 1.2  # seconds to wait before asking again; longer than the FT-891 stays deaf after an error


class CatError(Exception):
    pass


class CatTimeout(CatError):
    pass


class Unsupported(CatError):
    """The radio answered "?;" -- command not valid in this radio/state."""


class Rig:
    def __init__(self, port, baud=38400, timeout=0.5, stopbits=1, rts=False, dtr=False, holdoff=0.0):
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
        # After answering "?;" the FT-891 ignores everything it's sent for
        # 0.5-1 s. HOLDOFF is how long to wait after a "?;" before sending.
        self.holdoff = holdoff
        self._error_at = None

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
        self.ser.reset_input_buffer()
        # Auto-information mode makes the radio spew unsolicited updates;
        # turn it off for the session and put it back afterwards.
        ai = self._first_query("AI")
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

    def _first_query(self, key, tries=3):
        """query(KEY), asked again if the radio answers "?;" or nothing.

        A stray byte from opening the port, or the tail of a probe at the
        wrong baud, can be waiting in the radio's buffer and get glued onto
        our first command. The radio then answers "?;" or nothing at all, and
        the FT-891 also drops the command that follows an error. Asking again
        after a pause gets a clean answer. (Never "clear" the line with a
        bare ";": the FT-891 answers that with "?;" and drops what follows.)
        """
        for attempt in range(tries):
            try:
                return self.query(key)
            except CatError:
                if attempt == tries - 1:
                    raise
                time.sleep(RETRY_WAIT)
                self.ser.reset_input_buffer()

    def _send(self, text):
        if self._error_at is not None:
            wait = self._error_at + self.holdoff - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._error_at = None
        self.ser.write(text.encode("ascii"))
        self.ser.flush()

    def _frame(self, deadline):
        buf = b""
        while time.monotonic() < deadline:
            chunk = self.ser.read_until(b";")
            buf += chunk
            if buf.endswith(b";"):
                frame = buf[:-1].decode("ascii", errors="replace").strip()
                if frame == "?":
                    self._error_at = time.monotonic()
                return frame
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
            try:
                frame = self._frame(deadline)
            except CatTimeout:
                if not rejected or not self.holdoff:
                    raise
                # The read-back went in while the radio was deaf from the "?;".
                raise CatError(f"radio rejected {key}{value} (still {self.query(key)!r})") from None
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
