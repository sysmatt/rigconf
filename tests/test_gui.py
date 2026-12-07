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
    return [w.grid.item(i).text() for i in range(w.grid.count())]


def item(w, name):
    return next(w.grid.item(i) for i in range(w.grid.count()) if w.grid.item(i).data(Qt.UserRole) == name)


def test_window_lists_rigs_and_profiles(win):
    assert win.rig_name() == "dx10"
    assert "connected" in win.combo.itemText(0)
    assert win.combo.itemData(win.combo.count() - 1) == gui.SETUP
    assert buttons(win) == ["hexbeam", "tuner"]
    assert win.banner.isHidden()
    assert item(win, "hexbeam").flags() & Qt.ItemIsEnabled


def test_click_applies_and_undo_puts_it_back(win, radio):
    radio.state.update({"PC": "050", "EX030105": "2"})
    radio.writes.clear()
    win.clicked(item(win, "hexbeam"))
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
    win.clicked(item(win, "hexbeam"))
    wait(win)
    assert shown == ["Apply problems"]


def test_busy_port_disables_buttons(win, monkeypatch):
    monkeypatch.setattr(detect, "port_users", lambda port: ["wsjtx"])
    win.poll()
    assert "in use by wsjtx" in win.combo.itemText(0)
    assert "held by wsjtx" in win.banner_text.text() and not win.banner.isHidden()
    assert not item(win, "hexbeam").flags() & Qt.ItemIsEnabled
    monkeypatch.setattr(detect, "port_users", lambda port: [])
    win.poll()
    assert item(win, "hexbeam").flags() & Qt.ItemIsEnabled


def test_order_is_saved_and_new_profiles_go_last(win, radio):
    win.grid.model().moveRow(win.grid.model().index(1, 0).parent(), 1, win.grid.model().index(0, 0).parent(), 0)
    QApplication.processEvents()
    assert buttons(win) == ["tuner", "hexbeam"]
    assert store.load_gui()["order"]["dx10"] == ["tuner", "hexbeam"]
    main(["-r", "dx10", "capture", "aaa"])  # made with the CLI meanwhile
    win.reload()
    assert buttons(win) == ["tuner", "hexbeam", "aaa"]


def test_properties_rename_delete(win, radio, monkeypatch):
    rig = engine.rig_from_config("dx10")
    engine.set_profile_meta(rig, "hexbeam", button="Hex 20m", tooltip="beam, tuner off")
    win.reload()
    assert item(win, "hexbeam").text() == "Hex 20m"
    assert item(win, "hexbeam").toolTip() == "beam, tuner off"
    _, settings = store.read_settings(store.profile_path("dx10", "hexbeam"))
    assert settings["PC"] == "100"  # settings kept

    engine.rename_profile(rig, "hexbeam", "beam")
    win.reload()
    assert sorted(w for w in win.profiles) == ["beam", "tuner"]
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
    win.context_menu(win.grid.visualItemRect(item(win, "tuner")).center())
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
    assert item(win, "hexbeam").data(gui.COLOR_ROLE) == "#123456"
    win.grid.grab()  # paints every button through the delegate

    # kept by Update from radio; cleared with None from the right-click menu
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    win.recapture("hexbeam")
    wait(win)
    assert win.profiles["hexbeam"].meta["color"] == "#123456"
    win.set_color("hexbeam", None)
    assert "color" not in win.profiles["hexbeam"].meta
    assert item(win, "hexbeam").data(gui.COLOR_ROLE) is None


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
