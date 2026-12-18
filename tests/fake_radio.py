"""A pretend Yaesu radio on a pty, speaking just enough newcat for the tests."""

import os
import termios
import threading
import time
import tty


class FakeRadio:
    def __init__(self, state, rid="0761", readonly=(), ai="0", baud=None, slow=None, slow_reject=False, junk="", deaf=0.0):
        self.state = dict(state)
        self.state["ID"] = rid
        self.state["AI"] = ai
        self.readonly = set(readonly)
        self.baud = baud  # if set, only answer when the port is opened at this speed
        self.writes = []
        self.memories = {}  # "MT001" -> value
        # key -> seconds before a write to it shows up (like the tuner relays);
        # with slow_reject the radio also answers the write itself with "?;".
        self.slow = dict(slow or {})
        self.slow_reject = slow_reject
        # Bytes already in the radio's buffer when we connect (the tail of a
        # probe at the wrong baud); they get glued onto the first command.
        self.junk = junk
        # Like the FT-891: after garbage (a bare ";", or bytes at the wrong
        # baud) ignore everything for this many seconds. Ordinary errors
        # ("?;" for an unknown key or an empty channel) don't do this.
        self.deaf = deaf
        self.deaf_until = 0.0
        self.master, slave = os.openpty()
        tty.setraw(slave)
        self.port = os.ttyname(slave)
        self._slave = slave
        threading.Thread(target=self._run, daemon=True).start()

    def _reply(self, text):
        os.write(self.master, text.encode())

    def _handle(self, cmd):
        if self.baud and termios.tcgetattr(self._slave)[5] != getattr(termios, f"B{self.baud}"):
            # Wrong speed: a real radio only sees garbage.
            self.deaf_until = time.monotonic() + self.deaf
            return
        if time.monotonic() < self.deaf_until:
            return
        if cmd == "":
            self._reply("?;")  # what the FT-891 answers to a bare ";"
            self.deaf_until = time.monotonic() + self.deaf
            return
        if cmd.startswith("MT") and len(cmd) >= 5:
            self._memory(cmd[:5], cmd[5:])
            return
        # Longest matching key wins, so "EX010101" beats "EX0101".
        for key in sorted(self.state, key=len, reverse=True):
            if cmd.startswith(key):
                value = cmd[len(key):]
                if value == "":
                    self._reply(f"{key}{self.state[key]};")
                elif key in self.readonly or key == "ID":
                    self._reply("?;")
                else:
                    if key != "AI":
                        self.writes.append((key, value))
                    if key in self.slow:
                        threading.Timer(self.slow[key], self.state.__setitem__, (key, value)).start()
                        if self.slow_reject:
                            self._reply("?;")
                    else:
                        self.state[key] = value
                return
        self._reply("?;")

    def _memory(self, key, value):
        """Memory channels, any number of them: an empty one answers "?;". Like
        the real radios, a read says 1 (memory) where a write sends 0, and
        drops the tag's trailing spaces."""
        if value:
            self.writes.append((key, value))
            self.memories[key] = value
        elif key in self.memories:
            v = self.memories[key]
            self._reply(f"{key}{v[:17]}1{v[18:]}".rstrip() + ";")
        else:
            self._reply("?;")

    def _run(self):
        buf = self.junk.encode()
        while True:
            try:
                buf += os.read(self.master, 1024)
            except OSError:
                return
            while b";" in buf:
                cmd, buf = buf.split(b";", 1)
                self._handle(cmd.decode())

    def close(self):
        os.close(self.master)
        os.close(self._slave)
