"""rigconf-gui against the fake radio, with Qt's offscreen platform (no screen needed)."""

import os
import time

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from rigconf import detect, engine, gui, store  # noqa: E402
from rigconf.cli import main  # noqa: E402

from .fake_radio import FakeRadio  # noqa: E402
from .test_cli import CORE, MENUS  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def radio(tmp_path, monkeypatch, app):
    monkeypatch.setenv("RIGCONF_HOME", str(tmp_path))
    r = FakeRadio({**MENUS, **CORE, "EX030105": "1"}, readonly={"EX020102"})
    (tmp_path / "config.toml").write_text(f'[rigs.dx10]\nradio = "ftdx10"\nport = "{r.port}"\ntimeout = 0.1\n')
    main(["discover"])
    main(["capture", "hexbeam"])
    main(["capture", "tuner", "--only", "@tuner"])
    yield r
    r.close()


@pytest.fixture
def win(radio, monkeypatch):
    # Dialogs would block a test; each test that expects one replaces exec.
    monkeypatch.setattr(gui.ChangesDialog, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: None)
    w = gui.Window()
    yield w
    w.timer.stop()
    w.close()


def wait(w, timeout=10):
    end = time.monotonic() + timeout
    while w.busy and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    QApplication.processEvents()
    assert not w.busy


def buttons(w):
    """Button texts in reading order."""
    return [w.grid.tiles[n].text for n in w.grid.tile_names()]


def center(w, name):
    return w.grid.slot_rect(*w.grid.grid.tiles[name]).center()


def test_window_lists_rigs_and_profiles(win):
    assert win.rig_name() == "dx10"
    assert "connected" in win.combo.itemText(0)
    assert win.combo.itemData(win.combo.count() - 1) == gui.SETUP
    assert buttons(win) == ["hexbeam", "tuner"]
    assert win.banner.isHidden()
    assert win.grid.usable


def test_click_applies_and_undo_puts_it_back(win, radio):
    radio.state.update({"PC": "050", "EX030105": "2"})
    radio.writes.clear()
    win.clicked("hexbeam")
    wait(win)
    # TUNER SELECT changed, so the tuner state (AC, off here) is set again last
    assert sorted(radio.writes) == [("AC", "000"), ("EX030105", "1"), ("PC", "100")]
    assert "3/3 change(s) applied" in win.status_text.text()
    assert win.undo_btn.isVisible() or not win.undo_btn.isHidden()

    win.undo()
    wait(win)
    assert radio.state["PC"] == "050" and radio.state["EX030105"] == "2"
    assert win.undo_btn.text() == "Redo"
    win.undo()
    wait(win)
    assert radio.state["PC"] == "100"


def test_apply_only_a_section(win, radio):
    radio.state.update({"PC": "050", "EX030105": "2"})
    radio.writes.clear()
    win.apply("hexbeam", only=["@tuner"])
    wait(win)
    assert radio.writes == [("EX030105", "1"), ("AC", "000")]


def test_diff_and_dry_run_write_nothing(win, radio, monkeypatch):
    shown = []
    monkeypatch.setattr(gui.ChangesDialog, "exec", lambda self: shown.append(self.windowTitle()) or 0)
    radio.state["PC"] = "050"
    radio.writes.clear()
    win.diff("hexbeam")
    wait(win)
    win.apply("hexbeam", dry_run=True)
    wait(win)
    assert radio.writes == []
    assert shown == ["Diff: hexbeam", "Dry run: hexbeam"]


def test_failed_write_opens_the_problem_list(win, radio, monkeypatch):
    shown = []
    monkeypatch.setattr(gui.ChangesDialog, "exec", lambda self: shown.append(self.windowTitle()) or 0)
    radio.state["EX020102"] = "9"
    win.clicked("hexbeam")
    wait(win)
    assert shown == ["Apply problems"]


def test_busy_port_disables_buttons(win, monkeypatch):
    monkeypatch.setattr(detect, "port_users", lambda port: ["wsjtx"])
    win.poll()
    assert "in use by wsjtx" in win.combo.itemText(0)
    assert "held by wsjtx" in win.banner_text.text() and not win.banner.isHidden()
    assert not win.grid.usable
    monkeypatch.setattr(detect, "port_users", lambda port: [])
    win.poll()
    assert win.grid.usable


def test_order_is_saved_and_new_profiles_go_last(win, radio):
    assert win.grid.grid.tiles == {"hexbeam": (0, 0), "tuner": (0, 1)}
    win.grid.grid.move("tuner", 0, 0)  # swaps with hexbeam
    win.save_layout()
    assert buttons(win) == ["tuner", "hexbeam"]
    assert store.load_gui()["grid"]["dx10"]["tiles"] == {"tuner": [0, 0], "hexbeam": [0, 1]}
    main(["-r", "dx10", "capture", "aaa"])  # made with the CLI meanwhile
    win.reload()
    assert buttons(win) == ["tuner", "hexbeam", "aaa"]


def test_properties_rename_delete(win, radio, monkeypatch):
    rig = engine.rig_from_config("dx10")
    engine.set_profile_meta(rig, "hexbeam", button="Hex 20m", tooltip="beam, tuner off")
    win.reload()
    assert win.grid.tiles["hexbeam"].text == "Hex 20m"
    assert win.grid.tiles["hexbeam"].tooltip == "beam, tuner off"
    _, settings = store.read_settings(store.profile_path("dx10", "hexbeam"))
    assert settings["PC"] == "100"  # settings kept

    win.grid.grid.move("hexbeam", 1, 2)
    win.save_layout()
    with monkeypatch.context() as m:
        m.setattr(gui.QDialog, "exec", lambda self: 1)
        m.setattr(gui.QLineEdit, "text", lambda self: "beam")
        win.rename("hexbeam")
    assert sorted(win.profiles) == ["beam", "tuner"]
    assert win.grid.grid.tiles["beam"] == (1, 2)  # keeps its place
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    win.delete("beam")
    assert list(win.profiles) == ["tuner"]


def test_capture_dialog_sections(win, radio, monkeypatch):
    def fake_exec(dlg):
        dlg.name.setText("antenna")
        dlg.button.setText("Ant")
        dlg.everything.setChecked(False)
        for i in range(dlg.sections.count()):
            if dlg.sections.item(i).data(Qt.UserRole) == "tuner":
                dlg.sections.item(i).setCheckState(Qt.Checked)
        return QDialog.Accepted

    monkeypatch.setattr(gui.CaptureDialog, "exec", fake_exec)
    win.capture()
    wait(win)
    meta, settings = store.read_settings(store.profile_path("dx10", "antenna"))
    assert set(settings) == {"AC", "EX030105"} and meta["button"] == "Ant"
    assert "Ant" in buttons(win)


def test_update_from_radio_keeps_keys_and_button(win, radio, monkeypatch):
    rig = engine.rig_from_config("dx10")
    engine.set_profile_meta(rig, "tuner", button="Tuner")
    radio.state["EX030105"] = "2"
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    win.reload()
    win.recapture("tuner")
    wait(win)
    meta, settings = store.read_settings(store.profile_path("dx10", "tuner"))
    assert settings == {"EX030105": "2", "AC": "000"} and meta["button"] == "Tuner"


def test_unscanned_rig_offers_scan(win, radio, tmp_path):
    store.items_path("dx10").unlink()
    win.reload()
    assert "hasn't been scanned" in win.banner_text.text() and not win.banner_button.isHidden()
    assert not win.capture_btn.isEnabled()
    win.discover()
    wait(win)
    assert store.items_path("dx10").exists() and win.banner.isHidden()


def test_setup_dialog_names_new_rig(tmp_path, monkeypatch, app):
    monkeypatch.setenv("RIGCONF_HOME", str(tmp_path))
    r = FakeRadio({**MENUS, **CORE}, rid="0650")
    monkeypatch.setattr(engine, "probe_ports", lambda port=None, baud=None: ([(r.port, 38400, "0650")], []))
    try:
        dlg = gui.SetupDialog(None)
        end = time.monotonic() + 5
        while dlg.plan is None and time.monotonic() < end:
            QApplication.processEvents()
        assert dlg.table.item(0, 0).text() == "ft-891"
        dlg.table.item(0, 0).setText("shack-891")
        dlg.add_rigs()
        end = time.monotonic() + 20
        while dlg.progress.isVisible() or not dlg.close_btn.isEnabled():
            QApplication.processEvents()
            assert time.monotonic() < end
        assert store.load_config()["rigs"]["shack-891"]["radio"] == "ft891"
        assert store.items_path("shack-891").exists()
    finally:
        r.close()


def test_right_click_menu(win, monkeypatch):
    seen = {}

    class Menu(gui.QMenu):
        def exec(self, *a):
            seen["top"] = [a.text() for a in self.actions() if a.text()]
            seen["only"] = [a.text() for a in self.actions()[1].menu().actions()]

    monkeypatch.setattr(gui, "QMenu", Menu)
    win.context_menu(center(win, "tuner"))
    assert seen["top"][:4] == ["Apply", "Apply only", "Diff…", "Dry run…"]
    assert "Delete…" in seen["top"]
    assert "@tuner  (2)" in seen["only"]  # TUNER SELECT is also in @general


def test_capture_dialog_vfo_box(win, radio, monkeypatch):
    radio.state.update({"FB": "007074000", "ST": "0"})
    main(["discover"])
    win.reload()
    picks = iter([(True, True), (False, True)])  # (everything, vfo)

    def fake_exec(dlg):
        everything, vfo = next(picks)
        assert all(dlg.sections.item(i).data(Qt.UserRole) != "vfo" for i in range(dlg.sections.count()))
        dlg.name.setText("all" if everything else "tune")
        dlg.everything.setChecked(everything)
        dlg.vfo.setChecked(vfo)
        return QDialog.Accepted

    monkeypatch.setattr(gui.CaptureDialog, "exec", fake_exec)
    win.capture()
    wait(win)
    win.capture()
    wait(win)
    _, everything = store.read_settings(store.profile_path("dx10", "all"))
    _, tune = store.read_settings(store.profile_path("dx10", "tune"))
    assert {"FA", "FB", "MD0", "ST", "PC"} <= set(everything)
    assert set(tune) == {"FA", "FB", "MD0", "ST"}


def test_button_color(win, radio, monkeypatch):
    assert gui.color_value("43A047") == "#43a047" and gui.color_value("#zzzzzz") is None
    dlg = gui.PropertiesDialog(win, win.profiles["hexbeam"])
    dlg.color.swatches[gui.COLORS["Green"]].click()
    assert dlg.values()["color"] == gui.COLORS["Green"]
    dlg.color.hex.setText("#123456")
    dlg.color.typed("#123456")
    assert dlg.values()["color"] == "#123456"
    assert not any(b.isChecked() for b in dlg.color.swatches.values())
    engine.set_profile_meta(win.rig, "hexbeam", **dlg.values())
    win.reload()
    assert win.grid.tiles["hexbeam"].color == "#123456"
    win.grid.grab()  # paints every tile

    # kept by Update from radio; cleared with None from the right-click menu
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    win.recapture("hexbeam")
    wait(win)
    assert win.profiles["hexbeam"].meta["color"] == "#123456"
    win.set_color("hexbeam", None)
    assert "color" not in win.profiles["hexbeam"].meta
    assert win.grid.tiles["hexbeam"].color is None


def test_capture_dialog_memories_box(win, radio, monkeypatch):
    from .test_cli import mem
    radio.memories["MT005"] = mem("003573000", "C", "FT8 80")
    main(["discover"])
    win.reload()

    def fake_exec(dlg):
        assert dlg.memories.isEnabled()
        dlg.name.setText("chans")
        dlg.everything.setChecked(False)
        dlg.memories.setChecked(True)
        return QDialog.Accepted

    monkeypatch.setattr(gui.CaptureDialog, "exec", fake_exec)
    win.capture()
    wait(win)
    _, chans = store.read_settings(store.profile_path("dx10", "chans"))
    assert chans == {"MT005": mem("003573000", "C", "FT8 80")}


def drag(w, src, dst):
    """Drag with the mouse from point SRC to DST on the tile grid."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtCore import QEvent

    def send(kind, pos, buttons):
        e = QMouseEvent(kind, QPointF(pos), QPointF(w.grid.mapToGlobal(pos)), Qt.LeftButton, buttons, Qt.NoModifier)
        QApplication.sendEvent(w.grid, e)

    send(QEvent.MouseButtonPress, src, Qt.LeftButton)
    send(QEvent.MouseMove, (src + dst) / 2, Qt.LeftButton)
    send(QEvent.MouseMove, dst, Qt.LeftButton)
    send(QEvent.MouseButtonRelease, dst, Qt.NoButton)


def test_drag_moves_and_swaps_tiles_without_applying(win, radio):
    radio.writes.clear()
    drag(win, center(win, "hexbeam"), win.grid.slot_rect(2, 3).center())
    assert win.grid.grid.tiles["hexbeam"] == (2, 3)
    drag(win, center(win, "tuner"), center(win, "hexbeam"))
    assert win.grid.grid.tiles == {"tuner": (2, 3), "hexbeam": (0, 1)}
    assert store.load_gui()["grid"]["dx10"]["tiles"]["tuner"] == [2, 3]
    assert radio.writes == [] and not win.busy  # a drag isn't a click


def test_grid_menu_and_old_order_carried_over(radio, monkeypatch, tmp_path):
    store.save_gui({"order": {"dx10": ["tuner", "hexbeam"]}})
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: None)
    w = gui.Window()
    try:
        assert w.grid.grid.tiles == {"tuner": (0, 0), "hexbeam": (0, 1)}
        assert (w.grid.grid.rows, w.grid.grid.cols) == (3, 4)
        w.change_grid(lambda g: g.insert_row(0))
        assert w.grid.grid.tiles["tuner"] == (1, 0)
        w.change_grid(lambda g: g.remove_col(0))  # not empty: nothing happens
        assert w.grid.grid.cols == 4
        w.change_grid(lambda g: g.remove_col(3))
        w.set_tile_size(128)
        saved = store.load_gui()
        assert saved["grid"]["dx10"]["rows"] == 4 and saved["grid"]["dx10"]["cols"] == 3
        assert saved["defaults"]["tile"] == 128 and "order" not in saved
        assert w.grid.sizeHint().width() == 3 * (128 + w.grid.GAP) + w.grid.GAP
        w.grid.grab()
    finally:
        w.timer.stop()
        w.close()


def test_capture_button(win, radio, monkeypatch):
    def fake_exec(dlg):
        dlg.name.setText("fromthebutton")
        return QDialog.Accepted

    monkeypatch.setattr(gui.CaptureDialog, "exec", fake_exec)
    win.capture_btn.click()  # the real button, signal and all
    wait(win)
    assert "fromthebutton" in win.grid.grid.tiles


def test_capture_into_an_empty_slot(win, radio, monkeypatch):
    def fake_exec(dlg):
        dlg.name.setText("here")
        return QDialog.Accepted

    monkeypatch.setattr(gui.CaptureDialog, "exec", fake_exec)
    win.capture(at=(2, 2))
    wait(win)
    assert win.grid.grid.tiles["here"] == (2, 2)


def test_long_text_wraps_to_three_lines(app):
    from PySide6.QtGui import QFont
    lines = gui.wrap(QFont(), "Hexbeam north 20 m with the tuner off and 100 W", 70)
    assert len(lines) == 3 and lines[-1].endswith("…")
    assert gui.wrap(QFont(), "Hex\n20m", 200) == ["Hex", "20m"]


def test_tile_icons(win, radio, monkeypatch, tmp_path):
    from PySide6.QtGui import QImage
    img = tmp_path / "My Beam!.png"
    QImage(16, 16, QImage.Format_ARGB32).save(str(img))

    dlg = gui.PropertiesDialog(win, win.profiles["hexbeam"])
    assert not dlg.icon_only.isEnabled()
    monkeypatch.setattr(gui.QFileDialog, "getOpenFileName", lambda *a: (str(img), ""))
    dlg.icon.pick_file()
    assert dlg.icon_only.isEnabled()
    dlg.icon_only.setChecked(True)
    values = dlg.values()
    assert values["icon"] == "file:My-Beam.png" and values["icon_only"] is True
    assert (store.icons_dir("dx10") / "My-Beam.png").read_bytes() == img.read_bytes()
    engine.set_profile_meta(win.rig, "hexbeam", **values)

    # the same image again is reused; a different one with that name gets -1
    assert store.add_icon("dx10", img) == "My-Beam.png"
    other = tmp_path / "x" / "My Beam!.png"
    other.parent.mkdir()
    QImage(8, 8, QImage.Format_ARGB32).save(str(other))
    assert store.add_icon("dx10", other) == "My-Beam-1.png"

    dlg = gui.PropertiesDialog(win, win.profiles["tuner"])
    monkeypatch.setattr(gui.EmojiPicker, "get", classmethod(lambda cls, parent: "📡"))
    dlg.icon.pick_emoji()
    engine.set_profile_meta(win.rig, "tuner", **dlg.values())
    win.reload()
    hexbeam, tuner = win.grid.tiles["hexbeam"], win.grid.tiles["tuner"]
    assert hexbeam.icon.icon is not None and hexbeam.icon_only
    assert tuner.icon.emoji == "📡" and not tuner.icon_only
    win.grid.grab()

    # a missing file or unknown theme icon just means no graphic
    engine.set_profile_meta(win.rig, "tuner", icon="theme:no-such-icon-anywhere")
    engine.set_profile_meta(win.rig, "hexbeam", icon="file:gone.png")
    win.reload()
    assert win.grid.tiles["tuner"].icon is None and win.grid.tiles["hexbeam"].icon is None
    assert not win.grid.tiles["hexbeam"].icon_only
    win.grid.grab()


def type_text(widget, text):
    """Type TEXT into WIDGET, one key press per character."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    widget.setFocus()
    for ch in text:
        key = Qt.Key_Return if ch == "\n" else Qt.Key_unknown
        QApplication.sendEvent(widget, QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier, ch))
    QApplication.processEvents()


def test_colon_search_in_text_fields(app):
    assert "📡" in {e.char for e in gui.usable_emoji()}
    edit = gui.EmojiLineEdit()
    type_text(edit, "Beam :sat")
    rows = list(edit.emoji_rows)
    assert edit.emoji_popup.popup().isVisible() and rows[0].startswith("🛰️")
    edit.emoji_chosen(next(r for r in rows if r.startswith("📡")))
    assert edit.text() == "Beam 📡"
    edit.emoji_popup.popup().hide()

    for text in ("20m:FT8", "Tuner: on", "x :a"):  # colon inside a word, then a space, one letter
        e = gui.EmojiLineEdit()
        type_text(e, text)
        assert not e.emoji_popup.popup().isVisible(), text

    # the multi-line button text, with an emoji already before the cursor
    b = gui.ButtonText("📡 Hex\n")
    b.moveCursor(gui.QTextCursor.End)
    type_text(b, "20m :anten")
    b.emoji_chosen(next(r for r in b.emoji_rows if r.startswith("📡")))
    assert b.text() == "📡 Hex\n20m 📡"
    b.emoji_popup.popup().hide()


def test_emoji_picker(app, monkeypatch):
    dlg = gui.EmojiPicker()
    assert dlg.list.count() > 50  # the first category
    dlg.search.setText("antenna")
    found = [dlg.list.item(i).data(Qt.UserRole) for i in range(dlg.list.count())]
    assert "📡" in found and not dlg.tabs.isEnabled()
    dlg.search.setText("👨‍🔧")  # pasted: offered as typed
    assert dlg.list.count() == 1 and dlg.list.item(0).data(Qt.UserRole) == "👨‍🔧"
    dlg.pick(dlg.list.item(0))
    assert dlg.chosen == "👨‍🔧" and dlg.result() == QDialog.Accepted

    box = gui.emoji_button(gui.ButtonText("Hex "))
    box.edit.moveCursor(gui.QTextCursor.End)
    monkeypatch.setattr(gui.EmojiPicker, "get", classmethod(lambda cls, parent: "📡"))
    box.picker_button.click()
    assert box.edit.text() == "Hex 📡"


@pytest.fixture
def fake_icon_theme(tmp_path, app):
    from PySide6.QtGui import QIcon
    from .test_themeicons import make_theme
    make_theme(tmp_path / "icons", "fake", {
        "48x48/devices": ("Devices", ["audio-card", "network-wireless"]),
        "48x48/status": ("Status", ["weather-storm", "network-wireless-symbolic"]),
    })
    saved = QIcon.themeSearchPaths(), QIcon.themeName(), QIcon.fallbackThemeName()
    QIcon.setThemeSearchPaths([str(tmp_path / "icons")])
    QIcon.setThemeName("fake")
    QIcon.setFallbackThemeName("")
    yield
    QIcon.setThemeSearchPaths(saved[0])
    QIcon.setThemeName(saved[1])
    QIcon.setFallbackThemeName(saved[2])


def test_theme_icon_picker(fake_icon_theme, win, monkeypatch):
    dlg = gui.ThemeIconPicker()
    assert dlg.model.names == ["audio-card", "network-wireless", "weather-storm"]  # -symbolic hidden
    dlg.symbolic.setChecked(True)
    dlg.search.setText("network")
    assert dlg.model.names == ["network-wireless", "network-wireless-symbolic"]
    dlg.search.setText("")
    dlg.context.setCurrentIndex(dlg.context.findData("Status"))
    assert dlg.model.names == ["network-wireless-symbolic", "weather-storm"]
    assert not dlg.model.data(dlg.model.index(1), Qt.DecorationRole).isNull()
    dlg.pick(dlg.model.index(1))
    assert dlg.chosen == "weather-storm"

    props = gui.PropertiesDialog(win, win.profiles["tuner"])
    monkeypatch.setattr(gui.ThemeIconPicker, "get", classmethod(lambda cls, parent, current="": "audio-card"))
    props.icon.pick_theme()
    engine.set_profile_meta(win.rig, "tuner", **props.values())
    win.reload()
    assert win.grid.tiles["tuner"].icon.icon is not None
    assert win.profiles["tuner"].meta["icon"] == "theme:audio-card"


def test_window_fits_the_grid_and_scrolls_when_it_cant(win):
    def settle():
        for _ in range(3):
            QApplication.processEvents()

    win.show()
    settle()
    for size in (128, 72, 128):
        win.set_tile_size(size)
        settle()
        assert win.scroll.viewport().width() >= win.grid.width()
        assert win.scroll.viewport().height() >= win.grid.height()
    big = win.size()
    win.change_grid(lambda g: g.insert_col(0))
    settle()
    assert win.width() > big.width()

    # a size you choose yourself stays until the grid changes again
    win.resize(200, 200)
    win.reload()
    settle()
    assert win.width() == 200 and win.scroll.horizontalScrollBar().maximum() > 0  # scrolls instead
