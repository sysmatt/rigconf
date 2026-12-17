"""The GUI's tile grid: which profile sits in which slot. No Qt here.

A rig's grid is ROWS x COLS slots; each profile has a [row, col]. Positions
are kept in gui.toml. Profiles without a usable position (new ones, ones
captured with the CLI, two in one slot, or outside the grid after a hand
edit) go in the first empty slot, reading left to right and top to bottom,
and rows are added at the bottom when the grid is full.
"""

from dataclasses import dataclass, field

DEFAULTS = {"tile": 96, "rows": 3, "cols": 4}
TILE_SIZES = {"Small": 72, "Medium": 96, "Large": 128}


@dataclass
class Grid:
    rows: int
    cols: int
    tiles: dict = field(default_factory=dict)  # profile name -> (row, col)

    @classmethod
    def from_state(cls, state, defaults=None):
        """A Grid from a [grid."rig"] table of gui.toml (or the defaults)."""
        d = {**DEFAULTS, **(defaults or {})}
        state = state or {}
        g = cls(max(1, _int(state.get("rows"), d["rows"])), max(1, _int(state.get("cols"), d["cols"])))
        for name, pos in (state.get("tiles") or {}).items():
            try:
                g.tiles[name] = (int(pos[0]), int(pos[1]))
            except (TypeError, ValueError, IndexError):
                pass
        return g

    def state(self):
        return {"rows": self.rows, "cols": self.cols,
                "tiles": {n: list(p) for n, p in sorted(self.tiles.items(), key=lambda t: t[1])}}

    def at(self, row, col):
        return next((n for n, p in self.tiles.items() if p == (row, col)), None)

    def place(self, names, order=()):
        """Fit the grid to the profiles NAMES: forget ones that are gone, give
        the others a slot (in ORDER first, then by name). True if anything
        changed, so the caller knows to save."""
        before = (self.rows, self.cols, dict(self.tiles))
        names = set(names)
        taken = {}
        for name, pos in sorted(self.tiles.items(), key=lambda t: t[0]):
            r, c = pos
            if name in names and 0 <= r < self.rows and 0 <= c < self.cols and pos not in taken:
                taken[pos] = name
        self.tiles = {n: p for p, n in taken.items()}
        todo = [n for n in order if n in names and n not in self.tiles]
        todo += sorted(n for n in names if n not in self.tiles and n not in todo)
        for name in todo:
            self.tiles[name] = self.free_slot()
        return before != (self.rows, self.cols, self.tiles)

    def free_slot(self):
        """The first empty slot, adding a row at the bottom if there's none."""
        used = set(self.tiles.values())
        for r in range(self.rows):
            for c in range(self.cols):
                if (r, c) not in used:
                    return (r, c)
        self.rows += 1
        return (self.rows - 1, 0)

    def move(self, name, row, col):
        """Put NAME at ROW, COL; a tile already there swaps into NAME's old slot."""
        old = self.tiles[name]
        other = self.at(row, col)
        if other and other != name:
            self.tiles[other] = old
        self.tiles[name] = (row, col)

    def rename(self, old, new):
        if old in self.tiles:
            self.tiles[new] = self.tiles.pop(old)

    def row_empty(self, row):
        return all(p[0] != row for p in self.tiles.values())

    def col_empty(self, col):
        return all(p[1] != col for p in self.tiles.values())

    def insert_row(self, row):
        self.tiles = {n: (r + (r >= row), c) for n, (r, c) in self.tiles.items()}
        self.rows += 1

    def insert_col(self, col):
        self.tiles = {n: (r, c + (c >= col)) for n, (r, c) in self.tiles.items()}
        self.cols += 1

    def remove_row(self, row):
        if self.rows <= 1 or not self.row_empty(row):
            return False
        self.tiles = {n: (r - (r > row), c) for n, (r, c) in self.tiles.items()}
        self.rows -= 1
        return True

    def remove_col(self, col):
        if self.cols <= 1 or not self.col_empty(col):
            return False
        self.tiles = {n: (r, c - (c > col)) for n, (r, c) in self.tiles.items()}
        self.cols -= 1
        return True


def _int(v, default):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default
