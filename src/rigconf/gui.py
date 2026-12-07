"""rigconf-gui: pick a rig, click a profile to apply it.

A small window over the same files the CLI uses. The serial port is only open
while an action runs, so other programs can use the radio the rest of the
time. Radio work runs in a background thread; the window stays responsive.
"""

import sys
import threading

try:
    from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
    from PySide6.QtGui import (
        QAction, QColor, QDesktopServices, QIcon, QPainter, QPen, QPixmap, QRegularExpressionValidator,
    )
    from PySide6.QtWidgets import (
        QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDialog,
        QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListView,
        QListWidget, QListWidgetItem, QMenu, QMessageBox, QProgressBar, QPushButton, QStyle,
        QStyledItemDelegate, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
    )
except ImportError:  # pragma: no cover
    QObject = None

from . import engine, radios, store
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

    COLOR_ROLE = Qt.UserRole + 1

    class ButtonDelegate(QStyledItemDelegate):
        """Draws each profile as a button: a 2 px outline and a faint face,
        mixed from the theme's colors so they show in light and dark themes,
        or from the profile's own color. Text stays in the theme's text color."""

        def paint(self, painter, option, index):
            pal = option.palette
            bg, fg, hi = pal.window().color(), pal.windowText().color(), pal.highlight().color()
            enabled = bool(option.state & QStyle.State_Enabled)
            hover = bool(option.state & QStyle.State_MouseOver) and enabled
            own = index.data(COLOR_ROLE)
            if own:
                own = QColor(own)
                border, face = own, mix(bg, own, 0.28 if hover else 0.18)
            else:
                border, face = mix(bg, fg, 0.5), mix(bg, fg, 0.14 if hover else 0.08)
            text = fg
            if hover and not own:
                border = hi
            if not enabled:
                border, face, text = mix(bg, border, 0.45), mix(bg, face, 0.5), mix(bg, fg, 0.35)

            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            r = option.rect.adjusted(2, 2, -2, -2)
            painter.setPen(QPen(border, 3 if hover and own else 2))
            painter.setBrush(face)
            painter.drawRoundedRect(r, 6, 6)
            painter.setPen(text)
            label = option.fontMetrics.elidedText(index.data(Qt.DisplayRole) or "", Qt.ElideRight, r.width() - 8)
            painter.drawText(r, Qt.AlignCenter, label)
            painter.restore()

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
            self.button = QLineEdit(profile.meta.get("button", ""))
            self.button.setPlaceholderText(profile.name)
            self.tooltip = QLineEdit(profile.meta.get("tooltip", ""))
            self.tooltip.setPlaceholderText(profile.meta.get("note", ""))
            self.note = QLineEdit(profile.meta.get("note", ""))
            form.addRow("Button text:", self.button)
            self.color = ColorPicker(profile.meta.get("color"))
            form.addRow("Tooltip:", self.tooltip)
            form.addRow("Color:", self.color)
            form.addRow("Note:", self.note)
            form.addRow(QLabel(f"{len(profile.settings)} settings in {profile.path}"))
            buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            buttons.accepted.connect(self.accept)
            buttons.rejected.connect(self.reject)
            form.addRow(buttons)
            self.resize(520, 0)

        def values(self):
            return {"button": self.button.text().strip(), "tooltip": self.tooltip.text().strip(),
                    "color": self.color.color() or "", "note": self.note.text().strip()}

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
            self.button = QLineEdit()
            self.button.setPlaceholderText("(the profile name)")
            self.tooltip = QLineEdit()
            self.color = ColorPicker()
            form.addRow("Profile name:", self.name)
            form.addRow("Button text:", self.button)
            form.addRow("Tooltip:", self.tooltip)
            form.addRow("Color:", self.color)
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
            meta = {"button": self.button.text().strip(), "tooltip": self.tooltip.text().strip(),
                    "color": self.color.color() or ""}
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

            self.grid = QListWidget()
            # ListMode + LeftToRight + wrapping lays items out as a grid while
            # keeping InternalMove a real reorder of the list.
            self.grid.setViewMode(QListView.ListMode)
            self.grid.setFlow(QListView.LeftToRight)
            self.grid.setWrapping(True)
            self.grid.setResizeMode(QListView.Adjust)
            self.grid.setUniformItemSizes(True)
            self.grid.setSpacing(4)
            self.grid.setDragDropMode(QAbstractItemView.InternalMove)
            self.grid.setDefaultDropAction(Qt.MoveAction)
            self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
            self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
            self.grid.customContextMenuRequested.connect(self.context_menu)
            self.grid.itemClicked.connect(self.clicked)
            self.grid.model().rowsMoved.connect(lambda *a: QTimer.singleShot(0, self.save_order))
            self.grid.setItemDelegate(ButtonDelegate(self.grid))
            self.grid.setMouseTracking(True)
            self.grid.viewport().setAttribute(Qt.WA_Hover)
            self.grid.setStyleSheet("QListWidget { border: none; background: transparent; }")
            lay.addWidget(self.grid, 1)

            bottom = QHBoxLayout()
            self.capture_btn = QPushButton("+ Capture…")
            self.capture_btn.setToolTip("Read the radio's settings into a new profile")
            self.capture_btn.clicked.connect(self.capture)
            self.status_text = QLabel()
            self.status_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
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
            self.resize(460, 300)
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
            self.grid.clear()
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
                    for pname in self.ordered():
                        p = self.profiles[pname]
                        item = QListWidgetItem(p.button)
                        item.setData(Qt.UserRole, pname)
                        item.setData(COLOR_ROLE, color_value(p.meta.get("color")))
                        item.setTextAlignment(Qt.AlignCenter)
                        tip = p.tooltip
                        if "error" in p.meta:
                            tip = f"can't read {p.path}: {p.meta['error']}"
                        item.setToolTip(tip or f"{len(p.settings)} settings")
                        self.grid.addItem(item)
            self.size_buttons()
            self.update_state()

        def ordered(self):
            saved = self.gui.get("order", {}).get(self.rig.name, [])
            first = [n for n in saved if n in self.profiles]
            return first + sorted(n for n in self.profiles if n not in first)

        def size_buttons(self):
            fm = self.grid.fontMetrics()
            texts = [self.grid.item(i).text() for i in range(self.grid.count())]
            w = max([fm.horizontalAdvance(t) for t in texts] + [80]) + 28
            self.grid.setGridSize(QSize(w + 8, fm.height() + 30))
            for i in range(self.grid.count()):
                self.grid.item(i).setSizeHint(QSize(w, fm.height() + 22))

        def save_order(self):
            if not self.rig:
                return
            names = [self.grid.item(i).data(Qt.UserRole) for i in range(self.grid.count())]
            self.gui.setdefault("order", {})[self.rig.name] = names
            self.save_gui()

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
            for i in range(self.grid.count()):
                item = self.grid.item(i)
                flags = item.flags()
                item.setFlags(flags | Qt.ItemIsEnabled if usable else flags & ~Qt.ItemIsEnabled)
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
                self.grid.viewport().update()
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

        def clicked(self, item):
            if not item.flags() & Qt.ItemIsEnabled:
                return
            self.grid.clearSelection()
            self.apply(item.data(Qt.UserRole))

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

        def capture(self):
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
                self.load_rig()

            self.run(
                lambda rig, rep: engine.capture(rig, name, only=only or (), with_vfo=with_vfo,
                                                  with_memories=with_memories, meta=meta, rep=rep),
                f"Capturing {name}…", done,
            )

        def context_menu(self, pos):
            item = self.grid.itemAt(pos)
            menu = QMenu(self)
            if item is None:
                menu.addAction("Capture a new profile…", self.capture).setEnabled(self.capture_btn.isEnabled())
                menu.addAction("Open profiles folder", self.open_folder).setEnabled(self.rig is not None)
                menu.exec(self.grid.viewport().mapToGlobal(pos))
                return
            name = item.data(Qt.UserRole)
            p = self.profiles[name]
            usable = bool(item.flags() & Qt.ItemIsEnabled)

            def add(text, fn, enabled=True):
                a = QAction(text, menu)
                a.triggered.connect(fn)
                a.setEnabled(enabled)
                menu.addAction(a)

            add("Apply", lambda: self.apply(name), usable)
            only = menu.addMenu("Apply only")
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
            colors = menu.addMenu("Color")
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
            menu.exec(self.grid.viewport().mapToGlobal(pos))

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
            order = self.gui.setdefault("order", {}).get(self.rig.name, [])
            self.gui["order"][self.rig.name] = [new if n == name else n for n in order]
            self.save_gui()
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
            self.save_order()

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
