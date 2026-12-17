"""rigconf-gui: pick a rig, click a profile to apply it.

A small window over the same files the CLI uses. The serial port is only open
while an action runs, so other programs can use the radio the rest of the
time. Radio work runs in a background thread; the window stays responsive.
"""

import re
import sys
import threading
from functools import lru_cache
from pathlib import Path

try:
    from PySide6.QtCore import (
        QAbstractListModel, QEvent, QModelIndex, QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal,
    )
    from PySide6.QtGui import (
        QAction, QColor, QDesktopServices, QFont, QFontDatabase, QFontMetricsF, QIcon, QPainter, QPen,
        QPixmap, QRawFont, QRegularExpressionValidator, QStandardItem, QStandardItemModel, QTextCursor,
        QTextLayout, QTextOption,
    )
    from PySide6.QtWidgets import (
        QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QCompleter, QDialog,
        QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel,
        QLineEdit, QListView, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
        QPushButton, QScrollArea, QSizePolicy, QTabBar, QTableWidget, QTableWidgetItem, QToolButton, QToolTip, QVBoxLayout, QWidget,
    )
except ImportError:  # pragma: no cover
    QObject = None

from . import emoji, engine, radios, store, themeicons, tiles
from .cat import CatError

SETUP = "\x00setup"  # combo item data for "Set up radios…"
POLL_MS = 2500
NAME_RX = r"[A-Za-z0-9_.-]+"
HEX_RX = r"#?[0-9A-Fa-f]{6}"

# The button colors offered in Properties and the right-click menu. Any other
# color can be picked or typed as #rrggbb.
COLORS = {
    "Red": "#e53935",
    "Orange": "#fb8c00",
    "Yellow": "#fdd835",
    "Green": "#43a047",
    "Cyan": "#00acc1",
    "Blue": "#1e88e5",
    "Purple": "#8e24aa",
    "Pink": "#d81b60",
}


def color_value(text):
    """'#rrggbb' for a color given as #rrggbb / rrggbb (or a name in a
    hand-edited file), else None."""
    text = (text or "").strip()
    if not text:
        return None
    if not text.startswith("#") and len(text) == 6:
        text = "#" + text
    c = QColor(text)
    return c.name() if c.isValid() else None


def describe(e):
    """A user-facing message for an exception from the engine."""
    if isinstance(e, SystemExit):
        return str(e.code)
    if isinstance(e, CatError):
        msg = f"CAT error: {e}"
        if "no reply" in str(e):
            msg += "\nCheck that the baud in config.toml matches the radio's CAT RATE menu."
        return msg
    if isinstance(e, OSError):
        return f"serial error: {e}"
    return f"{type(e).__name__}: {e}"


def dot(color):
    pm = QPixmap(12, 12)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.NoPen)
    p.drawEllipse(1, 1, 10, 10)
    p.end()
    return QIcon(pm)


def mix(a, b, t):
    """Color T of the way from A to B."""
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
    )


if QObject is not None:

    def wrap(font, text, width, max_lines=3):
        """TEXT broken into at most MAX_LINES lines of WIDTH pixels; the last
        one is cut short with "…" if there's more. A newline forces a break."""
        fm = QFontMetricsF(font)
        lines = []
        for para in text.split("\n"):
            layout = QTextLayout(para, font)
            opt = QTextOption()
            opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
            layout.setTextOption(opt)
            layout.beginLayout()
            while (line := layout.createLine()).isValid():
                line.setLineWidth(width)
                lines.append(para[line.textStart():line.textStart() + line.textLength()].strip())
            layout.endLayout()
        if len(lines) > max_lines:
            rest = " ".join(lines[max_lines - 1:])
            lines = lines[:max_lines - 1] + [fm.elidedText(rest + " …", Qt.ElideRight, width)]
        return lines

    def submenu(menu, title):
        """A submenu owned by MENU. (menu.addMenu(title) can leave it owned by
        Python alone, and some PySide6 versions free it before it's shown.)"""
        sub = QMenu(title, menu)
        menu.addMenu(sub)
        return sub

    def current_icon_theme():
        """(theme name, {icon name: context}) for the desktop's icon theme."""
        theme = QIcon.themeName() or QIcon.fallbackThemeName() or "hicolor"
        bases = [p for p in QIcon.themeSearchPaths() if not p.startswith(":")]
        icons = themeicons.theme_icons(theme, bases)
        if QIcon.fallbackThemeName() and QIcon.fallbackThemeName() != theme:
            for name, context in themeicons.theme_icons(QIcon.fallbackThemeName(), bases).items():
                icons.setdefault(name, context)
        return theme, icons

    class ThemeIconModel(QAbstractListModel):
        """Icon names; each icon is only loaded when the view first shows it."""

        def __init__(self, parent=None):
            super().__init__(parent)
            self.names, self.cache = [], {}

        def set_names(self, names):
            self.beginResetModel()
            self.names = names
            self.endResetModel()

        def rowCount(self, parent=QModelIndex()):
            return 0 if parent.isValid() else len(self.names)

        def data(self, index, role=Qt.DisplayRole):
            name = self.names[index.row()]
            if role in (Qt.DisplayRole, Qt.ToolTipRole, Qt.UserRole):
                return name
            if role == Qt.DecorationRole:
                if name not in self.cache:
                    self.cache[name] = QIcon.fromTheme(name)
                return self.cache[name]
            return None

    class ThemeIconPicker(QDialog):
        """The desktop icon theme's icons: search by name, filter by category."""

        def __init__(self, parent=None, current=""):
            super().__init__(parent)
            self.chosen = None
            self.theme, self.icons = current_icon_theme()
            self.setWindowTitle(f"Theme icon ({self.theme})")
            lay = QVBoxLayout(self)
            top = QHBoxLayout()
            self.search = QLineEdit(current)
            self.search.setPlaceholderText("Search icon names, e.g. network, weather, audio")
            self.search.setClearButtonEnabled(True)
            self.context = QComboBox()
            self.context.addItem("All categories", "")
            for c in sorted(set(self.icons.values())):
                self.context.addItem(c, c)
            top.addWidget(self.search, 1)
            top.addWidget(self.context)
            lay.addLayout(top)
            self.model = ThemeIconModel(self)
            self.list = QListView()
            self.list.setModel(self.model)
            self.list.setViewMode(QListView.IconMode)
            self.list.setMovement(QListView.Static)
            self.list.setResizeMode(QListView.Adjust)
            self.list.setUniformItemSizes(True)
            self.list.setIconSize(QSize(40, 40))
            self.list.setGridSize(QSize(104, 84))
            self.list.setWordWrap(True)
            self.list.setTextElideMode(Qt.ElideMiddle)
            lay.addWidget(self.list, 1)
            bottom = QHBoxLayout()
            self.status = QLabel()
            self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.symbolic = QCheckBox("Include -symbolic (one-color) icons")
            bottom.addWidget(self.status, 1)
            bottom.addWidget(self.symbolic)
            lay.addLayout(bottom)
            self.search.textChanged.connect(self.refresh)
            self.context.currentIndexChanged.connect(self.refresh)
            self.symbolic.toggled.connect(self.refresh)
            self.list.activated.connect(self.pick)
            self.list.clicked.connect(self.pick)
            self.list.setMouseTracking(True)
            self.list.entered.connect(lambda i: self.status.setText(i.data(Qt.UserRole)))
            self.search.returnPressed.connect(lambda: self.model.names and self.pick(self.model.index(0)))
            self.resize(600, 460)
            self.refresh()
            self.search.setFocus()

        def refresh(self):
            words = self.search.text().lower().split()
            context = self.context.currentData()
            names = sorted(
                n for n, c in self.icons.items()
                if all(w in n.lower() for w in words) and (not context or c == context)
                and (self.symbolic.isChecked() or not n.endswith("-symbolic"))
            )
            typed = self.search.text().strip()
            if typed and typed not in self.icons and QIcon.hasThemeIcon(typed):
                names.insert(0, typed)  # a name the scan missed but the theme has
            self.model.set_names(names)
            if not self.icons:
                self.status.setText(f"No icons found for the {self.theme!r} icon theme.")
            else:
                self.status.setText(f"{len(names)} of {len(self.icons)} icons")

        def pick(self, index):
            self.chosen = index.data(Qt.UserRole)
            self.accept()

        @classmethod
        def get(cls, parent, current=""):
            dlg = cls(parent, current)
            return dlg.chosen if dlg.exec() else None

    class TileIcon:
        """A tile's graphic from the profile's `icon` field: "file:NAME" (in the
        rig's icons folder), "emoji:📡" or "theme:NAME". Unusable values (a
        missing file, an icon the theme lacks) give no graphic."""

        def __init__(self, value, rig):
            self.value = value or ""
            self.emoji = self.icon = None
            kind, _, data = self.value.partition(":")
            if kind == "emoji" and data.strip():
                self.emoji = data.strip()
            elif kind == "file" and data:
                path = store.icons_dir(rig) / data
                icon = QIcon(str(path)) if path.is_file() else QIcon()
                if not icon.pixmap(32, 32).isNull():
                    self.icon = icon
            elif kind == "theme" and data and QIcon.hasThemeIcon(data):
                self.icon = QIcon.fromTheme(data)

        def __bool__(self):
            return bool(self.emoji or self.icon)

        def paint(self, p, rect, enabled=True):
            if self.icon:
                self.icon.paint(p, rect, Qt.AlignCenter, QIcon.Normal if enabled else QIcon.Disabled)
            elif self.emoji:
                p.save()
                font = QFont(p.font())
                font.setPixelSize(max(8, int(rect.height() * 0.8)))
                p.setFont(font)
                if not enabled:
                    p.setOpacity(p.opacity() * 0.4)
                p.drawText(rect, Qt.AlignCenter, self.emoji)
                p.restore()

        def pixmap(self, size):
            pm = QPixmap(size, size)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            self.paint(p, QRect(0, 0, size, size))
            p.end()
            return pm

    class Tile:
        """What one profile's tile shows."""

        def __init__(self, name, text, tooltip="", color=None, icon=None, icon_only=False):
            self.name, self.text, self.tooltip, self.color = name, text, tooltip, color
            self.icon = icon  # TileIcon or None
            self.icon_only = icon_only and bool(icon)

    class TileGrid(QWidget):
        """Profiles as square tiles in a rows x columns grid. Click a tile to
        apply it; drag it to another slot to move it (or swap with the tile
        there). Empty slots show as faint dashed outlines."""

        clicked = Signal(str)
        moved = Signal()
        GAP = 6

        def __init__(self, parent=None):
            super().__init__(parent)
            self.grid = tiles.Grid(1, 1)
            self.tiles = {}  # name -> Tile
            self.tile_px = tiles.DEFAULTS["tile"]
            self.usable = True  # tiles can be clicked (radio there and free)
            self.movable = True  # tiles can be dragged (nothing running)
            self.hover = None  # (row, col) under the mouse
            self.press = None  # (name, QPoint) of a left press
            self.drag = None  # name of the tile being dragged
            self.drag_pos = QPoint()
            self.setMouseTracking(True)
            self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        def set_content(self, grid, tile_list, size):
            self.grid, self.tile_px = grid, size
            self.tiles = {t.name: t for t in tile_list}
            self.drag = self.press = None
            self.updateGeometry()
            self.resize(self.sizeHint())
            self.update()

        def set_state(self, usable, movable):
            if (usable, movable) != (self.usable, self.movable):
                self.usable, self.movable = usable, movable
                self.update()

        def tile_names(self):
            """Profile names in reading order."""
            return [n for n, _ in sorted(self.grid.tiles.items(), key=lambda t: t[1])]

        # --- geometry ---

        def sizeHint(self):
            step = self.tile_px + self.GAP
            return QSize(self.grid.cols * step + self.GAP, self.grid.rows * step + self.GAP)

        def minimumSizeHint(self):
            return self.sizeHint()

        def slot_rect(self, row, col):
            step = self.tile_px + self.GAP
            return QRect(self.GAP + col * step, self.GAP + row * step, self.tile_px, self.tile_px)

        def slot_at(self, pos, nearest=False):
            """(row, col) under POS: only on a tile, or the nearest slot."""
            step = self.tile_px + self.GAP
            col, row = int((pos.x() - self.GAP / 2) // step), int((pos.y() - self.GAP / 2) // step)
            if nearest:
                return min(max(row, 0), self.grid.rows - 1), min(max(col, 0), self.grid.cols - 1)
            if 0 <= row < self.grid.rows and 0 <= col < self.grid.cols and self.slot_rect(row, col).contains(pos):
                return row, col
            return None

        def name_at(self, pos):
            slot = self.slot_at(pos)
            return self.grid.at(*slot) if slot else None

        # --- mouse ---

        def mousePressEvent(self, e):
            if e.button() == Qt.LeftButton and (name := self.name_at(e.position().toPoint())):
                self.press = (name, e.position().toPoint())

        def mouseMoveEvent(self, e):
            pos = e.position().toPoint()
            if self.press and not self.drag and self.movable and \
                    (pos - self.press[1]).manhattanLength() >= QApplication.startDragDistance():
                self.drag = self.press[0]
            if self.drag:
                self.drag_pos = pos
                self.update()
            slot = self.slot_at(pos)
            if slot != self.hover:
                self.hover = slot
                self.update()

        def mouseReleaseEvent(self, e):
            pos = e.position().toPoint()
            if self.drag:
                name, self.drag = self.drag, None
                target = self.slot_at(pos, nearest=True)
                if target != self.grid.tiles.get(name):
                    self.grid.move(name, *target)
                    self.moved.emit()
                self.update()
            elif self.press and self.name_at(pos) == self.press[0] and self.usable:
                self.clicked.emit(self.press[0])
            self.press = None

        def leaveEvent(self, e):
            self.hover = None
            self.update()

        def event(self, e):
            if e.type() == QEvent.ToolTip:
                name = self.name_at(e.pos())
                if name and self.tiles[name].tooltip:
                    QToolTip.showText(e.globalPos(), self.tiles[name].tooltip, self)
                else:
                    QToolTip.hideText()
                return True
            return super().event(e)

        # --- drawing ---

        def paintEvent(self, e):
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            pal = self.palette()
            bg, fg = pal.window().color(), pal.windowText().color()
            target = self.slot_at(self.drag_pos, nearest=True) if self.drag else None
            for r in range(self.grid.rows):
                for c in range(self.grid.cols):
                    rect = self.slot_rect(r, c)
                    name = self.grid.at(r, c)
                    if name and name != self.drag:
                        hover = (r, c) == self.hover and self.usable and not self.drag
                        self.paint_tile(p, rect, self.tiles[name], hover, self.usable)
                    else:
                        pen = QPen(mix(bg, fg, 0.22), 1, Qt.DashLine)
                        p.setPen(pen)
                        p.setBrush(Qt.NoBrush)
                        p.drawRoundedRect(rect.adjusted(3, 3, -3, -3), 6, 6)
                    if (r, c) == target:
                        p.setPen(QPen(pal.highlight().color(), 2, Qt.DashLine))
                        p.setBrush(Qt.NoBrush)
                        p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 7, 7)
            if self.drag:
                p.setOpacity(0.75)
                rect = QRect(0, 0, self.tile_px, self.tile_px)
                rect.moveCenter(self.drag_pos)
                self.paint_tile(p, rect, self.tiles[self.drag], True, True)
            p.end()

        def paint_tile(self, p, rect, tile, hover, enabled):
            """The button look: a 2 px outline and a faint face, mixed from the
            theme's colors (so it shows in light and dark themes) or from the
            profile's own color. Text stays in the theme's text color."""
            pal = self.palette()
            bg, fg, hi = pal.window().color(), pal.windowText().color(), pal.highlight().color()
            own = QColor(tile.color) if tile.color else None
            if own:
                border, face = own, mix(bg, own, 0.28 if hover else 0.18)
            else:
                border, face = (hi if hover else mix(bg, fg, 0.5)), mix(bg, fg, 0.14 if hover else 0.08)
            text = fg
            if not enabled:
                border, face, text = mix(bg, border, 0.45), mix(bg, face, 0.5), mix(bg, fg, 0.35)
            r = rect.adjusted(2, 2, -2, -2)
            p.save()
            p.setPen(QPen(border, 3 if hover and own else 2))
            p.setBrush(face)
            p.drawRoundedRect(r, 6, 6)
            p.setPen(text)
            font = self.font()
            lh = QFontMetricsF(font).lineSpacing()
            icon = tile.icon or None
            if icon and tile.icon_only:
                icon.paint(p, r.adjusted(12, 12, -12, -12), enabled)
                lines, top = [], 0
            elif icon:
                # graphic on top, up to two lines of text below it
                lines = wrap(font, tile.text, r.width() - 10, max_lines=2)
                side = int(min(r.width() * 0.6, r.height() - 14 - lh * len(lines)))
                y = r.center().y() - (side + 4 + lh * len(lines)) / 2
                icon.paint(p, QRect(int(r.center().x() - side / 2), int(y), side, side), enabled)
                top = y + side + 4
            else:
                lines = wrap(font, tile.text, r.width() - 10)
                top = r.center().y() - lh * len(lines) / 2
            for i, line in enumerate(lines):
                p.drawText(QRectF(r.left() + 5, top + i * lh, r.width() - 10, lh), Qt.AlignCenter, line)
            p.restore()

    # --- emoji -------------------------------------------------------------

    def u16len(text):
        """Length of TEXT as Qt counts it (UTF-16 units: an emoji is often 2)."""
        return len(text.encode("utf-16-le")) // 2

    def u16head(text, n):
        """The first N UTF-16 units of TEXT, as a Python string."""
        return text.encode("utf-16-le")[: n * 2].decode("utf-16-le", errors="ignore")

    @lru_cache(maxsize=1)
    def usable_emoji():
        """The emoji the installed emoji font can draw. The data is newer than
        most fonts, so drop the Emoji versions the font doesn't (mostly) have,
        and anything else it lacks. All of them if there's no emoji font."""
        every = emoji.all_emoji()
        families = [f for f in QFontDatabase.families() if "emoji" in f.lower()]
        if not families:
            return every
        raw = QRawFont.fromFont(QFont(next((f for f in families if "color" in f.lower()), families[0])))
        if not raw.isValid():
            return every

        def drawable(e):
            return all(raw.supportsCharacter(ord(c)) for c in e.char if ord(c) > 0x7F and c not in "\u200d\ufe0f")

        top = 0.0
        for v in sorted({e.version for e in every}):
            singles = [e for e in every if e.version == v and len(e.char.replace("\ufe0f", "")) == 1]
            if singles and sum(map(drawable, singles)) < 0.9 * len(singles):
                break
            top = v
        return tuple(e for e in every if e.version <= top and drawable(e))

    class EmojiCompletion:
        """":" search for a text field: typing :sat (a ":" that starts a word,
        then two or more letters) pops up matching emoji; Enter or Tab puts
        the chosen one in place of :sat, Esc or a space closes the list."""

        TRIGGER = re.compile(r"(?:^|(?<=\s)):([^\s:]{2,})$")

        def init_emoji(self):
            self.emoji_popup = QCompleter(self)
            self.emoji_popup.setWidget(self)
            self.emoji_popup.setCompletionMode(QCompleter.UnfilteredPopupCompletion)
            self.emoji_popup.setMaxVisibleItems(8)
            font = QFont(self.font())
            font.setPointSizeF(font.pointSizeF() * 1.3)
            self.emoji_popup.popup().setFont(font)
            self.emoji_model = QStandardItemModel(self.emoji_popup)
            self.emoji_popup.setModel(self.emoji_model)
            self.emoji_popup.activated.connect(self.emoji_chosen)
            self.emoji_rows, self.emoji_token = {}, ""

        def emoji_key(self, e):
            """True if E is for the open popup (Enter, Tab, Esc), not the field."""
            if self.emoji_popup.popup().isVisible() and e.key() in (
                    Qt.Key_Enter, Qt.Key_Return, Qt.Key_Escape, Qt.Key_Tab, Qt.Key_Backtab):
                e.ignore()
                return True
            return False

        def emoji_update(self):
            m = self.TRIGGER.search(self.text_before_cursor())
            hits = emoji.search(m.group(1), usable_emoji(), limit=40) if m else []
            if not hits:
                self.emoji_popup.popup().hide()
                return
            self.emoji_model.clear()
            self.emoji_rows = {}
            for e in hits:
                text = f"{e.char}  {e.name}"
                self.emoji_rows[text] = e.char
                self.emoji_model.appendRow(QStandardItem(text))
            self.emoji_token = m.group(0)
            rect = self.cursorRect()
            rect.setWidth(300)
            self.emoji_popup.complete(rect)
            self.emoji_popup.popup().setCurrentIndex(self.emoji_model.index(0, 0))

        def emoji_chosen(self, text):
            if char := self.emoji_rows.get(text):
                self.replace_before_cursor(self.emoji_token, char)

    class EmojiLineEdit(EmojiCompletion, QLineEdit):
        """A one-line text field with ":" emoji search."""

        def __init__(self, text=""):
            QLineEdit.__init__(self, text)
            self.init_emoji()

        def keyPressEvent(self, e):
            if self.emoji_key(e):
                return
            super().keyPressEvent(e)
            self.emoji_update()

        def text_before_cursor(self):
            return u16head(self.text(), self.cursorPosition())

        def replace_before_cursor(self, token, text):
            before = self.text_before_cursor()
            after = self.text()[len(before):]
            head = before[: len(before) - len(token)] + text
            self.setText(head + after)
            self.setCursorPosition(u16len(head))

        def insert_emoji(self, text):
            self.insert(text)

    class EmojiPicker(QDialog):
        """Emoji by category, or search by name and keyword ("antenna", "dish")."""

        def __init__(self, parent=None):
            super().__init__(parent)
            self.setWindowTitle("Emoji")
            self.chosen = None
            self.items = usable_emoji()
            lay = QVBoxLayout(self)
            self.search = QLineEdit()
            self.search.setPlaceholderText("Search, e.g. antenna, radio, sun… or paste an emoji")
            self.search.setClearButtonEnabled(True)
            lay.addWidget(self.search)
            self.tabs = QTabBar()
            self.tabs.setExpanding(False)
            for i, name in enumerate(emoji.groups()):
                first = next((e.char for e in self.items if e.group == i), "?")
                self.tabs.addTab(first)
                self.tabs.setTabToolTip(i, name)
            lay.addWidget(self.tabs)
            self.list = QListWidget()
            self.list.setViewMode(QListWidget.IconMode)
            self.list.setMovement(QListWidget.Static)
            self.list.setResizeMode(QListWidget.Adjust)
            self.list.setUniformItemSizes(True)
            font = QFont(self.list.font())
            font.setPixelSize(26)
            self.list.setFont(font)
            self.list.setGridSize(QSize(44, 44))
            lay.addWidget(self.list, 1)
            self.status = QLabel()
            lay.addWidget(self.status)
            self.search.textChanged.connect(self.refresh)
            self.tabs.currentChanged.connect(self.refresh)
            self.list.itemActivated.connect(self.pick)
            self.list.itemClicked.connect(self.pick)
            self.list.currentItemChanged.connect(
                lambda item, _: self.status.setText(item.toolTip() if item else ""))
            self.search.returnPressed.connect(lambda: self.list.count() and self.pick(self.list.item(0)))
            self.resize(470, 400)
            self.refresh()
            self.search.setFocus()

        def refresh(self):
            q = self.search.text().strip()
            if q and not emoji.WORD.search(q):
                found = [emoji.Emoji(q, 0.0, -1, "as typed", "")]  # a pasted emoji
            elif q:
                found = emoji.search(q, self.items)
            else:
                found = [e for e in self.items if e.group == self.tabs.currentIndex()]
            self.tabs.setEnabled(not q)
            self.list.clear()
            for e in found:
                item = QListWidgetItem(e.char)
                item.setToolTip(e.name)
                item.setData(Qt.UserRole, e.char)
                item.setTextAlignment(Qt.AlignCenter)
                self.list.addItem(item)
            self.status.setText(f"{len(found)} found" if q else emoji.groups()[self.tabs.currentIndex()])

        def pick(self, item):
            self.chosen = item.data(Qt.UserRole)
            self.accept()

        @classmethod
        def get(cls, parent):
            dlg = cls(parent)
            return dlg.chosen if dlg.exec() else None

    def emoji_button(edit):
        """EDIT with a 🙂 button beside it that opens the emoji picker."""
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(edit, 1)
        b = QToolButton()
        b.setText("🙂")
        b.setToolTip("Insert an emoji (or type : and a name, e.g. :antenna)")

        def pick():
            if char := EmojiPicker.get(box.window()):
                edit.insert_emoji(char)
                edit.setFocus()

        b.clicked.connect(pick)
        lay.addWidget(b, 0, Qt.AlignTop)
        box.edit, box.picker_button = edit, b
        return box

    class ButtonText(EmojiCompletion, QPlainTextEdit):
        """Button text: two lines high, Enter starts a new line on the button.
        Has ":" emoji search."""

        def __init__(self, text=""):
            QPlainTextEdit.__init__(self, text)
            self.init_emoji()
            self.setTabChangesFocus(True)
            fm = self.fontMetrics()
            self.setFixedHeight(fm.lineSpacing() * 2 + 2 * self.frameWidth() + 10)
            self.setToolTip("Long text wraps on the button; press Enter to break the line yourself")

        def text(self):
            return self.toPlainText()

        def setText(self, text):
            self.setPlainText(text)

        def keyPressEvent(self, e):
            if self.emoji_key(e):
                return
            super().keyPressEvent(e)
            self.emoji_update()

        def text_before_cursor(self):
            c = self.textCursor()
            return u16head(c.block().text(), c.positionInBlock())

        def replace_before_cursor(self, token, text):
            c = self.textCursor()
            c.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor, u16len(token))
            c.insertText(text)
            self.setTextCursor(c)

        def insert_emoji(self, text):
            self.insertPlainText(text)

    class IconPicker(QWidget):
        """A tile graphic: an image file, an emoji or a theme icon, or none."""

        PREVIEW = 32

        def __init__(self, value, rig, parent=None):
            super().__init__(parent)
            self.rig = rig
            self.source = None  # an image picked from elsewhere, copied by save()
            self.on_change = None
            lay = QHBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(3)
            self.preview = QLabel()
            self.preview.setFixedSize(self.PREVIEW + 4, self.PREVIEW + 4)
            self.preview.setAlignment(Qt.AlignCenter)
            lay.addWidget(self.preview)
            for text, fn in (("Image…", self.pick_file), ("Emoji…", self.pick_emoji),
                             ("Theme icon…", self.pick_theme), ("None", lambda: self.set_value(""))):
                b = QPushButton(text)
                b.clicked.connect(fn)
                lay.addWidget(b)
            lay.addStretch(1)
            self.set_value(value or "")

        def set_value(self, value, source=None):
            self.value, self.source = value, source
            icon = TileIcon(value, self.rig)
            if source:
                icon.icon = QIcon(source)
            self.preview.setPixmap(icon.pixmap(self.PREVIEW) if icon else QPixmap())
            self.preview.setText("" if icon else "–")
            self.preview.setToolTip(self.value)
            if self.on_change:
                self.on_change()

        def pick_file(self):
            types = " ".join(f"*{t}" for t in store.ICON_TYPES)
            path, _ = QFileDialog.getOpenFileName(self, "Tile image", str(store.icons_dir(self.rig)),
                                                  f"Images ({types})")
            if path:
                self.set_value(f"file:{Path(path).name}", source=path)

        def pick_emoji(self):
            if char := EmojiPicker.get(self.window()):
                self.set_value(f"emoji:{char}")

        def pick_theme(self):
            current = self.value[6:] if self.value.startswith("theme:") else ""
            if name := ThemeIconPicker.get(self.window(), current):
                self.set_value(f"theme:{name}")

        def save(self):
            """The value to store; copies a newly picked image into the icons folder."""
            if self.source:
                self.set_value(f"file:{store.add_icon(self.rig, self.source)}")
            return self.value

    class GridScroll(QScrollArea):
        """The tile grid, scrollable when the window is smaller than the grid
        (it can't grow that far, or you made it smaller). Its size hint is the
        whole grid, so the window asks for room for every tile."""

        def __init__(self, grid):
            super().__init__()
            self.setWidget(grid)
            self.setWidgetResizable(False)
            self.setAlignment(Qt.AlignCenter)
            self.setFrameShape(QFrame.NoFrame)
            self.viewport().setAutoFillBackground(False)
            grid.setAutoFillBackground(False)

        def sizeHint(self):
            return self.widget().sizeHint()

        def minimumSizeHint(self):
            side = self.widget().tile_px + 2 * TileGrid.GAP
            return QSize(side, side)

    class ColorPicker(QWidget):
        """None, the standard colors, a custom pick, or #rrggbb typed in."""

        def __init__(self, color=None, parent=None):
            super().__init__(parent)
            lay = QHBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(3)
            self.group = QButtonGroup(self)
            self.swatches = {}
            for name, value in [("None", None)] + list(COLORS.items()):
                b = QToolButton()
                b.setCheckable(True)
                b.setToolTip(name if value else "No color (theme default)")
                b.setAutoRaise(True)
                b.setIcon(dot(value) if value else QIcon())
                if not value:
                    b.setText("–")
                b.clicked.connect(lambda _=False, v=value: self.set_color(v))
                self.group.addButton(b)
                self.swatches[value] = b
                lay.addWidget(b)
            self.hex = QLineEdit()
            self.hex.setPlaceholderText("#rrggbb")
            self.hex.setValidator(QRegularExpressionValidator(HEX_RX))
            self.hex.setMaximumWidth(90)
            self.hex.textEdited.connect(self.typed)
            lay.addWidget(self.hex)
            pick = QPushButton("Custom…")
            pick.clicked.connect(self.pick)
            lay.addWidget(pick)
            lay.addStretch(1)
            self.set_color(color_value(color))

        def set_color(self, value):
            self.value = value
            self.hex.setText(value or "")
            self.check_swatch()

        def typed(self, text):
            self.value = color_value(text) if len(text.lstrip("#")) == 6 else None
            self.check_swatch()

        def check_swatch(self):
            b = self.swatches.get(self.value)
            self.group.setExclusive(False)
            for sw in self.swatches.values():
                sw.setChecked(sw is b)
            self.group.setExclusive(True)

        def pick(self):
            c = QColorDialog.getColor(QColor(self.value or "#888888"), self, "Button color")
            if c.isValid():
                self.set_color(c.name())

        def color(self):
            return self.value

    class Job(QObject):
        """Runs FN(rep) on a thread; signals come back on the GUI thread."""

        progress = Signal(int, int, str)  # total -1 = unknown
        warned = Signal(str)
        done = Signal(object)
        failed = Signal(str)

        def __init__(self, fn, parent=None):
            super().__init__(parent)
            self.fn = fn
            self.warnings = []
            job = self

            class Rep(engine.Reporter):
                def progress(self, d, total, what):
                    job.progress.emit(d, -1 if total is None else total, what)

                def warn(self, msg):
                    job.warnings.append(msg.strip())
                    job.warned.emit(msg.strip())

            self.rep = Rep()

        def start(self):
            threading.Thread(target=self._run, daemon=True).start()

        def _run(self):
            try:
                result = self.fn(self.rep)
            except (Exception, SystemExit) as e:
                self.failed.emit(describe(e))
            else:
                self.done.emit(result)

    # --- dialogs --------------------------------------------------------------

    class ChangesDialog(QDialog):
        """A table of settings: diff, dry run, or the result of an apply."""

        def __init__(self, parent, title, intro, changes, columns, apply_label=None, warnings=()):
            super().__init__(parent)
            self.setWindowTitle(title)
            lay = QVBoxLayout(self)
            lay.addWidget(QLabel(intro))
            t = QTableWidget(len(changes), 2 + len(columns))
            t.setHorizontalHeaderLabels(["Key", "Setting"] + [c[0] for c in columns])
            t.verticalHeader().hide()
            t.setEditTriggers(QAbstractItemView.NoEditTriggers)
            for row, c in enumerate(changes):
                cells = [c.key, c.label] + [fn(c) for _, fn in columns]
                for col, text in enumerate(cells):
                    t.setItem(row, col, QTableWidgetItem(str(text)))
            t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
            t.horizontalHeader().setStretchLastSection(True)
            lay.addWidget(t)
            if warnings:
                w = QLabel("\n".join(warnings))
                w.setWordWrap(True)
                lay.addWidget(w)
            buttons = QDialogButtonBox(QDialogButtonBox.Close)
            buttons.rejected.connect(self.reject)
            if apply_label:
                buttons.addButton(apply_label, QDialogButtonBox.AcceptRole)
                buttons.accepted.connect(self.accept)
            lay.addWidget(buttons)
            self.resize(640, min(160 + 30 * len(changes), 600))

    class PropertiesDialog(QDialog):
        def __init__(self, parent, profile):
            super().__init__(parent)
            self.setWindowTitle(f"Profile {profile.name}")
            form = QFormLayout(self)
            self.button = ButtonText(profile.meta.get("button", ""))
            self.button.setPlaceholderText(profile.name)
            self.tooltip = EmojiLineEdit(profile.meta.get("tooltip", ""))
            self.tooltip.setPlaceholderText(profile.meta.get("note", ""))
            self.note = EmojiLineEdit(profile.meta.get("note", ""))
            form.addRow("Button text:", emoji_button(self.button))
            self.color = ColorPicker(profile.meta.get("color"))
            self.icon = IconPicker(profile.meta.get("icon"), profile.path.parent.parent.name)
            self.icon_only = QCheckBox("Icon only (no text on the tile)")
            self.icon_only.setChecked(bool(profile.meta.get("icon_only")))
            self.icon.on_change = lambda: self.icon_only.setEnabled(bool(self.icon.value))
            self.icon.on_change()
            form.addRow("Tooltip:", self.tooltip)
            form.addRow("Color:", self.color)
            form.addRow("Icon:", self.icon)
            form.addRow("", self.icon_only)
            form.addRow("Note:", self.note)
            form.addRow(QLabel(f"{len(profile.settings)} settings in {profile.path}"))
            buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            buttons.accepted.connect(self.accept)
            buttons.rejected.connect(self.reject)
            form.addRow(buttons)
            self.resize(520, 0)

        def values(self):
            icon = self.icon.save()
            return {"button": self.button.text().strip(), "tooltip": self.tooltip.text().strip(),
                    "color": self.color.color() or "", "icon": icon,
                    "icon_only": bool(icon) and self.icon_only.isChecked(), "note": self.note.text().strip()}

    class CaptureDialog(QDialog):
        """Name a new profile and pick which settings go in it."""

        def __init__(self, parent, rig, keys, existing):
            super().__init__(parent)
            self.existing = {n.lower() for n in existing}
            self.setWindowTitle(f"Capture a profile from {rig.name}")
            lay = QVBoxLayout(self)
            form = QFormLayout()
            self.name = QLineEdit()
            self.name.setValidator(QRegularExpressionValidator(NAME_RX))
            self.name.setPlaceholderText("e.g. hexbeam")
            self.button = ButtonText()
            self.button.setPlaceholderText("(the profile name)")
            self.tooltip = EmojiLineEdit()
            self.color = ColorPicker()
            self.icon = IconPicker("", rig.name)
            self.icon_only = QCheckBox("Icon only (no text on the tile)")
            self.icon.on_change = lambda: self.icon_only.setEnabled(bool(self.icon.value))
            self.icon.on_change()
            form.addRow("Profile name:", self.name)
            form.addRow("Button text:", emoji_button(self.button))
            form.addRow("Tooltip:", self.tooltip)
            form.addRow("Color:", self.color)
            form.addRow("Icon:", self.icon)
            form.addRow("", self.icon_only)
            lay.addLayout(form)

            lay.addWidget(QLabel("Settings to capture:"))
            self.everything = QCheckBox("All menu and front-panel settings")
            self.everything.setChecked(True)
            lay.addWidget(self.everything)
            self.vfo = QCheckBox("Frequency / mode / width (VFO A and B, split)")
            self.vfo.setToolTip("Applying the profile will retune the radio")
            self.vfo.setEnabled(any(k in rig.model.sections()["vfo"][1] for k in keys))
            lay.addWidget(self.vfo)
            self.memories = QCheckBox("Memory channels (the ones in use)")
            self.memories.setToolTip("Applying the profile will overwrite these memory channels")
            self.memories.setEnabled(any(radios.is_memory(k) for k in keys))
            lay.addWidget(self.memories)
            lay.addWidget(QLabel("…or only these sections:"))
            self.sections = QListWidget()
            for name, desc, n in engine.sections_in(rig, keys):
                if name in ("vfo", "memories"):
                    continue  # they have their own tick boxes
                item = QListWidgetItem(f"@{name}  ({n})  {desc}")
                item.setData(Qt.UserRole, name)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked)
                self.sections.addItem(item)
            self.sections.setEnabled(False)
            self.everything.toggled.connect(lambda on: self.sections.setEnabled(not on))
            lay.addWidget(self.sections)

            self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
            self.ok = self.buttons.addButton("Capture", QDialogButtonBox.AcceptRole)
            self.buttons.accepted.connect(self.accept)
            self.buttons.rejected.connect(self.reject)
            lay.addWidget(self.buttons)
            self.name.textChanged.connect(self.check)
            self.check()
            self.resize(520, 520)

        def check(self):
            name = self.name.text().strip()
            self.ok.setEnabled(bool(name) and name.lower() not in self.existing)
            self.ok.setToolTip("a profile with that name exists" if name.lower() in self.existing else "")

        def chosen(self):
            """(name, only patterns or None for everything, with_vfo, with_memories, meta)."""
            only, with_vfo, with_memories = None, self.vfo.isChecked(), self.memories.isChecked()
            if not self.everything.isChecked():
                only = [
                    "@" + self.sections.item(i).data(Qt.UserRole)
                    for i in range(self.sections.count())
                    if self.sections.item(i).checkState() == Qt.Checked
                ]
                if with_vfo:
                    only.append("@vfo")
                if with_memories:
                    only.append("@memories")
            icon = self.icon.save()
            meta = {"button": self.button.text().strip(), "tooltip": self.tooltip.text().strip(),
                    "color": self.color.color() or "", "icon": icon,
                    "icon_only": bool(icon) and self.icon_only.isChecked()}
            return self.name.text().strip(), only, with_vfo, with_memories, meta

    class SetupDialog(QDialog):
        """Find radios, name the new ones, write config.toml, scan them."""

        def __init__(self, parent):
            super().__init__(parent)
            self.setWindowTitle("Set up radios")
            self.probed = None
            self.plan = None
            self.added = []
            lay = QVBoxLayout(self)
            self.info = QLabel()
            self.info.setWordWrap(True)
            lay.addWidget(self.info)
            self.table = QTableWidget(0, 5)
            self.table.setHorizontalHeaderLabels(["Name", "Radio", "Baud", "USB", "Status"])
            self.table.verticalHeader().hide()
            self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
            self.table.horizontalHeader().setStretchLastSection(True)
            lay.addWidget(self.table)
            self.progress = QProgressBar()
            self.progress.hide()
            lay.addWidget(self.progress)
            buttons = QHBoxLayout()
            self.search = QPushButton("Search again")
            self.search.clicked.connect(self.start_search)
            self.add = QPushButton("Add and scan")
            self.add.clicked.connect(self.add_rigs)
            self.close_btn = QPushButton("Close")
            self.close_btn.clicked.connect(self.accept)
            buttons.addWidget(self.search)
            buttons.addStretch()
            buttons.addWidget(self.add)
            buttons.addWidget(self.close_btn)
            lay.addLayout(buttons)
            self.resize(680, 320)
            QTimer.singleShot(0, self.start_search)

        def busy(self, on, text=""):
            for b in (self.search, self.add, self.close_btn):
                b.setEnabled(not on)
            self.progress.setVisible(on)
            if on:
                self.progress.setRange(0, 0)
                self.info.setText(text)

        def start_search(self):
            self.busy(True, "Looking for radios on the USB CAT ports…")
            self.job = Job(lambda rep: engine.probe_ports())
            self.job.done.connect(self.searched)
            self.job.failed.connect(self.search_failed)
            self.job.start()

        def search_failed(self, msg):
            self.busy(False)
            self.info.setText(msg)
            self.add.setEnabled(False)

        def searched(self, probed):
            self.busy(False)
            self.probed = probed
            self.replan()

        def names(self):
            out = {}
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item.flags() & Qt.ItemIsEditable:
                    out[item.data(Qt.UserRole)] = item.text().strip()
            return out

        def replan(self, names=None):
            try:
                self.plan = engine.plan_setup(probed=self.probed, names=names)
            except SystemExit as e:
                QMessageBox.warning(self, "Set up radios", str(e.code))
                return
            plan = self.plan
            self.table.setRowCount(len(plan.found))
            for row, f in enumerate(plan.found):
                name = QTableWidgetItem(f.name)
                name.setData(Qt.UserRole, f.port)
                if f.status == "new":
                    name.setToolTip("Double-click to rename")
                else:
                    name.setFlags(name.flags() & ~Qt.ItemIsEditable)
                cells = [name] + [QTableWidgetItem(str(x)) for x in (f.model, f.baud, f.where, f.status)]
                for col, item in enumerate(cells):
                    if col:
                        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                    self.table.setItem(row, col, item)
            lines = []
            if not plan.found:
                lines.append("No supported radios found. Is the radio on and connected by USB?")
            elif plan.new:
                lines.append("New radios can be renamed: double-click a name. "
                             "Add writes them to config.toml and scans their menus.")
            else:
                lines.append("All connected radios are already set up.")
            for model, names_ in plan.renamed.items():
                lines.append(f"More than one {model}, so they're named after their USB serial numbers; "
                             "rename them to something more meaningful.")
            lines += [f"Skipped {p}: {why}" for p, why in plan.skipped]
            if plan.gone:
                lines.append(f"Not connected (kept in config): {', '.join(plan.gone)}")
            self.info.setText("\n".join(lines))
            self.add.setEnabled(plan.changed)
            self.add.setText("Add and scan" if plan.new else "Save")

        def add_rigs(self):
            names = self.names()
            if any(f.name != names.get(f.port, f.name) for f in self.plan.found):
                self.replan(names)
                if any(f.name != names.get(f.port, f.name) for f in self.plan.found):
                    return  # the new names were refused
            engine.write_setup(self.plan)
            self.added = [f.name for f in self.plan.new]
            self.scan(list(self.added))

        def scan(self, todo):
            if not todo:
                self.busy(False)
                self.info.setText(f"Saved {store.config_path()}." + (
                    f" Scanned {', '.join(self.added)}." if self.added else ""))
                self.add.setEnabled(False)
                return
            name = todo.pop(0)
            self.busy(True, f"Scanning {name}'s menus (takes a minute)…")

            def run(rep):
                return engine.discover(engine.rig_from_config(name), rep=rep)

            self.job = Job(run)
            self.job.progress.connect(lambda d, t, what: self.info.setText(f"Scanning {name}: {what} {d}"))
            self.job.done.connect(lambda _: self.scan(todo))
            self.job.failed.connect(lambda msg: (self.busy(False), self.info.setText(f"{name}: {msg}")))
            self.job.start()

    # --- main window ----------------------------------------------------------

    class Window(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("rigconf")
            self.cfg = {}
            self.status = {}  # rig name -> engine.RigStatus
            self.rig = None  # engine.RigConf of the selected rig
            self.items = None  # items.toml of the selected rig, or None
            self.profiles = {}  # name -> engine.Profile
            self.job = None
            self.undo_snapshot = None
            self.gui = store.load_gui()

            lay = QVBoxLayout(self)
            self.combo = QComboBox()
            self.combo.activated.connect(self.combo_picked)
            lay.addWidget(self.combo)

            self.banner = QFrame()
            self.banner.setFrameShape(QFrame.StyledPanel)
            bl = QHBoxLayout(self.banner)
            bl.setContentsMargins(8, 4, 8, 4)
            self.banner_text = QLabel()
            self.banner_text.setWordWrap(True)
            self.banner_button = QPushButton()
            self.banner_button.clicked.connect(self.discover)
            bl.addWidget(self.banner_text, 1)
            bl.addWidget(self.banner_button)
            lay.addWidget(self.banner)

            self.grid = TileGrid()
            self.grid.clicked.connect(self.clicked)
            self.grid.moved.connect(self.save_layout)
            self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
            self.grid.customContextMenuRequested.connect(self.context_menu)
            self.scroll = GridScroll(self.grid)
            lay.addWidget(self.scroll, 1)

            bottom = QHBoxLayout()
            self.capture_btn = QPushButton("+ Capture…")
            self.capture_btn.setToolTip("Read the radio's settings into a new profile")
            self.capture_btn.clicked.connect(lambda: self.capture())  # not capture(checked)
            self.status_text = QLabel()
            self.status_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
            # Long messages mustn't widen the window, which fits the tile grid.
            self.status_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.status_text.setMinimumWidth(80)
            self.progress = QProgressBar()
            self.progress.setMaximumWidth(120)
            self.progress.setTextVisible(False)
            self.progress.hide()
            self.undo_btn = QPushButton("Undo")
            self.undo_btn.setToolTip("Put back the values the last apply changed")
            self.undo_btn.clicked.connect(self.undo)
            self.undo_btn.hide()
            bottom.addWidget(self.capture_btn)
            bottom.addWidget(self.status_text, 1)
            bottom.addWidget(self.progress)
            bottom.addWidget(self.undo_btn)
            lay.addLayout(bottom)

            self.timer = QTimer(self)
            self.timer.timeout.connect(self.poll)
            self.timer.start(POLL_MS)
            self.grid_hint = None  # the grid size the window was last fitted to
            self.reload()
            if not self.cfg.get("rigs"):
                QTimer.singleShot(0, self.setup)

        # --- state --------------------------------------------------------------

        @property
        def busy(self):
            return self.job is not None

        def rig_name(self):
            data = self.combo.currentData()
            return None if data in (None, SETUP) else data

        def reload(self):
            """Re-read config.toml and the profile folder (CLI may have changed them)."""
            if self.busy:
                return
            try:
                self.cfg = store.load_config()
            except Exception as e:
                self.cfg = {}
                self.say(f"can't read {store.config_path()}: {e}")
            self.status = {s.name: s for s in engine.rig_status(self.cfg)}
            rigs = list(self.cfg.get("rigs", {}))
            want = self.rig_name() or self.gui.get("last_rig") or self.cfg.get("default_rig")
            if want not in rigs:
                connected = [n for n in rigs if self.status[n].connected]
                want = (connected or rigs or [None])[0]
            self.combo.blockSignals(True)
            self.combo.clear()
            for name in rigs:
                self.combo.addItem(name, name)
            if rigs:
                self.combo.insertSeparator(len(rigs))
            self.combo.addItem("Set up radios…", SETUP)
            self.combo.setCurrentIndex(rigs.index(want) if want else self.combo.count() - 1)
            self.combo.blockSignals(False)
            self.update_combo()
            self.load_rig()

        def update_combo(self):
            for i in range(self.combo.count()):
                name = self.combo.itemData(i)
                if not (s := self.status.get(name)):
                    continue
                if not s.connected:
                    icon, state = dot("#999999"), "not connected"
                elif s.users:
                    icon, state = dot("#e08a00"), f"in use by {', '.join(s.users)}"
                else:
                    icon, state = dot("#2e9e3e"), "connected"
                self.combo.setItemIcon(i, icon)
                self.combo.setItemText(i, f"{name}    — {state}")

        def load_rig(self):
            name = self.rig_name()
            self.rig, self.items, self.profiles = None, None, {}
            grid, tile_list = tiles.Grid(1, 1), []
            if name:
                try:
                    self.rig = engine.rig_from_config(name, self.cfg)
                except (Exception, SystemExit) as e:
                    self.say(describe(e))
                if self.rig:
                    try:
                        self.items = store.load_items(name)
                    except SystemExit:
                        self.items = None
                    self.profiles = {p.name: p for p in engine.profiles(name)}
                    for p in self.profiles.values():
                        tip = p.tooltip
                        if "error" in p.meta:
                            tip = f"can't read {p.path}: {p.meta['error']}"
                        icon = TileIcon(p.meta.get("icon"), name)
                        tile_list.append(Tile(p.name, p.button, tip or f"{len(p.settings)} settings",
                                              color_value(p.meta.get("color")), icon or None,
                                              bool(p.meta.get("icon_only"))))
                    saved = self.gui.get("grid", {}).get(name)
                    grid = tiles.Grid.from_state(saved, self.gui.get("defaults"))
                    order = self.gui.get("order", {}).get(name, [])
                    if grid.place(self.profiles, order) or saved is None:
                        self.save_layout(grid)
            self.grid.set_content(grid, tile_list, self.tile_size())
            self.fit_window()
            self.update_state()

        def tile_size(self):
            return tiles._int(self.gui.get("defaults", {}).get("tile"), tiles.DEFAULTS["tile"])

        def save_layout(self, grid=None):
            """Save the selected rig's grid (default: as shown) to gui.toml."""
            if not self.rig:
                return
            grid = grid or self.grid.grid
            self.gui.setdefault("defaults", dict(tiles.DEFAULTS))
            self.gui.setdefault("grid", {})[self.rig.name] = grid.state()
            self.save_gui()

        def change_grid(self, fn):
            """Run FN on the shown grid, then save and redraw."""
            if fn(self.grid.grid) is not False:
                self.save_layout()
                self.grid.set_content(self.grid.grid, list(self.grid.tiles.values()), self.tile_size())
                self.fit_window()

        def set_tile_size(self, size):
            self.gui.setdefault("defaults", dict(tiles.DEFAULTS))["tile"] = size
            self.save_gui()
            self.grid.set_content(self.grid.grid, list(self.grid.tiles.values()), size)
            self.fit_window()

        def fit_window(self):
            """Resize the window to show the whole grid, when the grid's size
            has changed (not on every reload, so a size you chose stays)."""
            if self.grid.sizeHint() == self.grid_hint:
                return
            self.grid_hint = self.grid.sizeHint()
            QTimer.singleShot(0, self.resize_to_fit)

        def resize_to_fit(self):
            self.scroll.updateGeometry()  # its size hint is the grid's, which changed
            self.layout().invalidate()
            self.layout().activate()
            want = self.sizeHint().expandedTo(self.minimumSizeHint())
            if screen := self.screen():
                room = screen.availableGeometry().size() - QSize(40, 80)  # leave room for the title bar
                want = want.boundedTo(room)
            self.resize(want)

        def save_gui(self):
            try:
                store.save_gui(self.gui)
            except Exception as e:
                self.say(f"can't save {store.gui_path()}: {e}")

        def radio_problem(self):
            """Why the radio can't be used right now, or None."""
            if not self.rig:
                return "No radio selected." if self.cfg.get("rigs") else (
                    "No radios set up yet: choose “Set up radios…” above.")
            s = self.status.get(self.rig.name)
            if s and not s.connected:
                return f"{self.rig.name} is not connected (is the radio on?)"
            if s and s.users:
                return f"{self.rig.name} is held by {', '.join(s.users)} — close it to switch profiles."
            return None

        def update_state(self):
            problem = self.radio_problem()
            scan = self.rig is not None and problem is None and self.items is None
            if scan:
                problem = f"{self.rig.name} hasn't been scanned yet."
            elif self.rig and not problem and not self.profiles:
                problem = "No profiles yet: set the radio up the way you like it, then “+ Capture…”."
            self.banner.setVisible(bool(problem))
            self.banner_text.setText(problem or "")
            self.banner_button.setVisible(scan)
            self.banner_button.setText("Scan radio")
            self.banner_button.setEnabled(not self.busy)
            usable = self.radio_problem() is None and self.items is not None and not self.busy
            self.grid.set_state(usable, not self.busy)
            self.capture_btn.setEnabled(usable)
            self.combo.setEnabled(not self.busy)
            self.undo_btn.setEnabled(usable)

        def poll(self):
            if self.busy:
                return
            try:
                cfg = store.load_config()
            except Exception:
                return
            status = {s.name: s for s in engine.rig_status(cfg)}
            if list(cfg.get("rigs", {})) != list(self.cfg.get("rigs", {})):
                self.reload()
            elif status != self.status:
                self.status = status
                self.update_combo()
                self.update_state()

        def changeEvent(self, event):
            super().changeEvent(event)
            if event.type() == event.Type.PaletteChange:
                self.grid.update()
            if event.type() == event.Type.ActivationChange and self.isActiveWindow():
                self.reload()

        # --- running things -----------------------------------------------------

        def say(self, text, tip=""):
            self.status_text.setText(text)
            self.status_text.setToolTip(tip)

        def run(self, fn, what, on_done):
            """Run FN(rig, rep) in the background, then ON_DONE(job, result)."""
            if self.busy or not self.rig:
                return
            rig = self.rig
            job = Job(lambda rep: fn(rig, rep), self)
            self.job = job
            self.say(what)
            self.progress.setRange(0, 0)
            self.progress.show()
            self.update_state()

            def progress(d, total, _):
                if total > 0:
                    self.progress.setRange(0, total)
                    self.progress.setValue(d)

            def finish():
                self.job = None
                self.progress.hide()
                self.update_state()

            def done(result):
                finish()
                on_done(job, result)

            def failed(msg):
                finish()
                self.say(msg.splitlines()[0], msg)
                if "in use by" in msg or "busy" in msg:
                    self.poll()
                else:
                    QMessageBox.warning(self, "rigconf", msg)

            job.progress.connect(progress)
            job.done.connect(done)
            job.failed.connect(failed)
            job.start()

        def show_result(self, job, res, label):
            n = len(res.changes)
            if res.dry_run:
                self.say(f"{label}: {res.summary}")
                cols = [("Radio now", lambda c: c.old_text), ("Would become", lambda c: c.new_text)]
                if n:
                    ChangesDialog(self, f"Dry run: {label}", f"{label} would change {n} setting(s):",
                                  res.changes, cols, warnings=job.warnings).exec()
                return
            text = f"{label} -> {self.rig.name}: {res.summary}"
            self.say(text, "\n".join(job.warnings))
            if res.snapshot:
                self.undo_snapshot = res.snapshot
                self.undo_btn.setText("Undo")
                self.undo_btn.show()
            if res.failures:
                cols = [("Was", lambda c: c.old_text), ("Wanted", lambda c: c.new_text), ("Result", lambda c: c.status)]
                ChangesDialog(self, "Apply problems", text, res.changes, cols, warnings=job.warnings).exec()

        # --- actions ------------------------------------------------------------

        def combo_picked(self, index):
            if self.combo.itemData(index) == SETUP:
                self.setup()
                return
            self.undo_snapshot = None
            self.undo_btn.hide()
            self.say("")
            self.gui["last_rig"] = self.rig_name()
            self.save_gui()
            self.load_rig()

        def setup(self):
            previous = self.rig.name if self.rig else None
            dlg = SetupDialog(self)
            dlg.exec()
            if dlg.added:
                self.gui["last_rig"] = dlg.added[0]
            elif previous:
                self.gui["last_rig"] = previous
            self.combo.blockSignals(True)
            self.combo.setCurrentIndex(-1)
            self.combo.blockSignals(False)
            self.reload()

        def clicked(self, name):
            if self.grid.usable:
                self.apply(name)

        def apply(self, name, only=(), dry_run=False):
            label = name + (f" ({', '.join(only)})" if only else "")
            verb = "Checking" if dry_run else "Applying"
            self.run(
                lambda rig, rep: engine.apply_profile(rig, name, only=only, dry_run=dry_run, rep=rep),
                f"{verb} {label}…",
                lambda job, res: self.show_result(job, res, label),
            )

        def undo(self):
            snap = self.undo_snapshot
            if not snap:
                return

            def done(job, res):
                self.show_result(job, res, "undo")
                # Undoing an undo puts the profile back.
                self.undo_btn.setText("Redo" if res.snapshot else "Undo")

            self.run(lambda rig, rep: engine.undo(rig, snap, rep=rep), "Undoing…", done)

        def discover(self):
            def done(job, res):
                mem = f" + {res.memories} memory channels" if res.memories else ""
                self.say(f"{self.rig.name}: {res.menus} menu items + {res.core} core settings{mem} found",
                         "\n".join(job.warnings))
                self.load_rig()

            self.run(lambda rig, rep: engine.discover(rig, rep=rep),
                     f"Scanning {self.rig.name}'s menus (takes a minute)…", done)

        def capture(self, at=None):
            """Capture a new profile; AT is the (row, col) slot to put it in."""
            if not self.items:
                return
            dlg = CaptureDialog(self, self.rig, list(self.items), self.profiles)
            if not dlg.exec():
                return
            name, only, with_vfo, with_memories, meta = dlg.chosen()
            if only == []:
                self.say("nothing captured: nothing ticked")
                return

            def done(job, res):
                path, n = res
                self.say(f"{self.rig.model.name} -> {name} ({n} settings)", str(path))
                if at is not None and self.grid.grid.at(*at) is None:
                    self.grid.grid.tiles[name] = at
                    self.save_layout()
                self.load_rig()

            self.run(
                lambda rig, rep: engine.capture(rig, name, only=only or (), with_vfo=with_vfo,
                                                  with_memories=with_memories, meta=meta, rep=rep),
                f"Capturing {name}…", done,
            )

        def context_menu(self, pos):
            slot = self.grid.slot_at(pos)
            name = self.grid.grid.at(*slot) if slot else None
            menu = QMenu(self)
            if name is None:
                menu.addAction("Capture a new profile here…", lambda: self.capture(at=slot)).setEnabled(
                    self.capture_btn.isEnabled() and slot is not None)
                menu.addAction("Open profiles folder", self.open_folder).setEnabled(self.rig is not None)
                if slot and self.rig:
                    menu.addSeparator()
                    self.grid_actions(menu, *slot)
                menu.exec(self.grid.mapToGlobal(pos))
                return
            p = self.profiles[name]
            usable = self.grid.usable

            def add(text, fn, enabled=True):
                a = QAction(text, menu)
                a.triggered.connect(fn)
                a.setEnabled(enabled)
                menu.addAction(a)

            add("Apply", lambda: self.apply(name), usable)
            only = submenu(menu, "Apply only")
            only.setEnabled(usable)
            for sec, desc, n in engine.sections_in(self.rig, list(p.settings)):
                a = only.addAction(f"@{sec}  ({n})")
                a.setToolTip(desc)
                a.triggered.connect(lambda _=False, s=sec: self.apply(name, only=[f"@{s}"]))
            only.setToolTipsVisible(True)
            add("Diff…", lambda: self.diff(name), usable)
            add("Dry run…", lambda: self.apply(name, dry_run=True), usable)
            menu.addSeparator()
            add("Update from radio", lambda: self.recapture(name), usable)
            add("Properties…", lambda: self.properties(name))
            colors = submenu(menu, "Color")
            current = color_value(p.meta.get("color"))
            for cname, value in [("None", None)] + list(COLORS.items()):
                a = colors.addAction(dot(value) if value else QIcon(), cname)
                a.setCheckable(True)
                a.setChecked(value == current)
                a.triggered.connect(lambda _=False, v=value: self.set_color(name, v))
            if current and current not in COLORS.values():
                a = colors.addAction(dot(current), f"Custom {current}")
                a.setCheckable(True)
                a.setChecked(True)
            colors.addAction("Custom…", lambda: self.pick_color(name))
            add("Edit file", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.path))))
            add("Rename…", lambda: self.rename(name))
            add("Delete…", lambda: self.delete(name))
            menu.addSeparator()
            self.grid_actions(submenu(menu, "Grid"), *slot)
            menu.exec(self.grid.mapToGlobal(pos))

        def grid_actions(self, menu, row, col):
            """Insert / remove rows and columns around ROW, COL, and tile size."""
            g = self.grid.grid
            menu.addAction("Insert row above", lambda: self.change_grid(lambda g: g.insert_row(row)))
            menu.addAction("Insert row below", lambda: self.change_grid(lambda g: g.insert_row(row + 1)))
            menu.addAction("Insert column left", lambda: self.change_grid(lambda g: g.insert_col(col)))
            menu.addAction("Insert column right", lambda: self.change_grid(lambda g: g.insert_col(col + 1)))
            menu.addSeparator()
            a = menu.addAction("Remove this row", lambda: self.change_grid(lambda g: g.remove_row(row)))
            a.setEnabled(g.rows > 1 and g.row_empty(row))
            a = menu.addAction("Remove this column", lambda: self.change_grid(lambda g: g.remove_col(col)))
            a.setEnabled(g.cols > 1 and g.col_empty(col))
            menu.addSeparator()
            sizes = submenu(menu, "Tile size")
            for label, px in tiles.TILE_SIZES.items():
                a = sizes.addAction(label, lambda _=False, px=px: self.set_tile_size(px))
                a.setCheckable(True)
                a.setChecked(px == self.tile_size())

        def diff(self, name):
            def done(job, diffs):
                if not diffs:
                    self.say(f"{name}: radio matches profile")
                    return
                self.say(f"{name}: {len(diffs)} difference(s)")
                cols = [("Radio", lambda c: c.old_text), ("Profile", lambda c: c.new_text)]
                dlg = ChangesDialog(self, f"Diff: {name}", f"{len(diffs)} setting(s) differ from {name}:",
                                    diffs, cols, apply_label="Apply profile", warnings=job.warnings)
                if dlg.exec():
                    self.apply(name)

            self.run(lambda rig, rep: engine.diff(rig, name, rep=rep), f"Comparing {name}…", done)

        def recapture(self, name):
            p = self.profiles[name]
            ok = QMessageBox.question(
                self, "Update from radio",
                f"Replace the {len(p.settings)} values in {name} with what the radio has now?",
            )
            if ok != QMessageBox.Yes:
                return

            def done(job, res):
                self.say(f"{self.rig.model.name} -> {name} ({res[1]} settings)", str(res[0]))
                self.load_rig()

            self.run(lambda rig, rep: engine.recapture(rig, name, rep=rep), f"Reading {name}…", done)

        def properties(self, name):
            dlg = PropertiesDialog(self, self.profiles[name])
            if dlg.exec():
                try:
                    engine.set_profile_meta(self.rig, name, **dlg.values())
                except (Exception, SystemExit) as e:
                    QMessageBox.warning(self, "rigconf", describe(e))
                self.load_rig()

        def set_color(self, name, value):
            try:
                engine.set_profile_meta(self.rig, name, color=value or "")
            except (Exception, SystemExit) as e:
                QMessageBox.warning(self, "rigconf", describe(e))
            self.load_rig()

        def pick_color(self, name):
            old = color_value(self.profiles[name].meta.get("color")) or "#888888"
            c = QColorDialog.getColor(QColor(old), self, f"Button color: {name}")
            if c.isValid():
                self.set_color(name, c.name())

        def rename(self, name):
            dlg = QDialog(self)
            dlg.setWindowTitle(f"Rename {name}")
            form = QFormLayout(dlg)
            edit = QLineEdit(name)
            edit.setValidator(QRegularExpressionValidator(NAME_RX))
            form.addRow("New name:", edit)
            buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            buttons.accepted.connect(dlg.accept)
            buttons.rejected.connect(dlg.reject)
            form.addRow(buttons)
            if not dlg.exec() or edit.text().strip() in ("", name):
                return
            new = edit.text().strip()
            try:
                engine.rename_profile(self.rig, name, new)
            except (Exception, SystemExit) as e:
                QMessageBox.warning(self, "rigconf", describe(e))
                return
            self.grid.grid.rename(name, new)
            self.save_layout()
            self.load_rig()

        def delete(self, name):
            p = self.profiles[name]
            ok = QMessageBox.question(self, "Delete profile", f"Delete {name}?\n{p.path}")
            if ok != QMessageBox.Yes:
                return
            try:
                p.path.unlink()
            except OSError as e:
                QMessageBox.warning(self, "rigconf", str(e))
            self.load_rig()

        def open_folder(self):
            folder = store.config_root() / self.rig.name / "profiles"
            folder.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


def main(argv=None):
    if QObject is None:
        sys.exit(
            "rigconf-gui needs PySide6. Install it with:\n"
            "  pipx inject rigconf PySide6\n"
            'or reinstall with the gui extra: pipx install --force "rigconf[gui] @ git+https://github.com/sysmatt/rigconf"'
        )
    app = QApplication.instance() or QApplication(sys.argv if argv is None else argv)
    app.setApplicationName("rigconf")
    w = Window()
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
