"""A pretend Yaesu radio on a pty, speaking just enough newcat for the tests."""

import os
import termios
import threading
import tty


class FakeRadio:
    def __init__(self, state, rid="0761", readonly=(), ai="0", baud=None, slow=None, slow_reject=False):
        self.state = dict(state)
        self.state["ID"] = rid
        self.state["AI"] = ai
        self.readonly = set(readonly)
        self.baud = baud  # if set, only answer when the port is opened at this speed
        self.writes = []
        # key -> seconds before a write to it shows up (like the tuner relays);
        # with slow_reject the radio also answers the write itself with "?;".
        self.slow = dict(slow or {})
        self.slow_reject = slow_reject
        self.master, slave = os.openpty()
        tty.setraw(slave)
        self.port = os.ttyname(slave)
        self._slave = slave
        threading.Thread(target=self._run, daemon=True).start()

    def _reply(self, text):
        os.write(self.master, text.encode())

    def _handle(self, cmd):
        if self.baud and termios.tcgetattr(self._slave)[5] != getattr(termios, f"B{self.baud}"):
            return  # wrong speed: a real radio would only see garbage
        if cmd == "":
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

    def _run(self):
        buf = b""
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
