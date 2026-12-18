import time

import pytest

from rigconf import store
from rigconf.cli import main

from .fake_radio import FakeRadio

MENUS = {
    # two groups with a hole at 01-01-03, then nothing until the scan gives up
    "EX010101": "1", "EX010102": "0", "EX010104": "2",
    "EX010201": "05",
    "EX020101": "1", "EX020102": "3",
}
CORE = {"MD0": "2", "FA": "014074000", "PC": "100", "AC": "000", "PA0": "1", "RA0": "0"}


@pytest.fixture
def radio(tmp_path, monkeypatch):
    monkeypatch.setenv("RIGCONF_HOME", str(tmp_path))
    r = FakeRadio({**MENUS, **CORE}, readonly={"EX020102"}, ai="1")
    (tmp_path / "config.toml").write_text(
        f'default_rig = "dx10"\n[rigs.dx10]\nradio = "ftdx10"\nport = "{r.port}"\ntimeout = 0.1\n'
    )
    yield r
    r.close()


def test_discover_finds_menus_and_core(radio):
    assert main(["discover"]) == 0
    items = store.load_items("dx10")
    assert [k for k in items if k.startswith("EX")] == list(MENUS)
    assert {"PC", "AC", "MD0"} <= set(items) and "NB0" not in items
    assert items["PC"] == "RF power"
    assert radio.state["AI"] == "1"  # auto-info restored on close


def test_capture_apply_roundtrip(radio, capsys):
    main(["discover"])
    capsys.readouterr()
    assert main(["capture", "hexbeam"]) == 0
    assert capsys.readouterr().out.startswith("FTDX10 -> ")
    _, saved = store.read_settings(store.profile_path("dx10", "hexbeam"))
    assert "FA" not in saved and saved["PC"] == "100"

    radio.state.update({"PC": "050", "EX010102": "1", "FA": "007074000"})
    radio.writes.clear()
    assert main(["diff", "hexbeam"]) == 1
    capsys.readouterr()
    assert main(["apply", "hexbeam"]) == 0
    assert capsys.readouterr().out.splitlines()[0].endswith("hexbeam.toml -> FTDX10")
    # only the changed settings are written, and frequency is left alone
    assert sorted(radio.writes) == [("EX010102", "0"), ("PC", "100")]
    assert radio.state["FA"] == "007074000"
    assert main(["diff", "hexbeam"]) == 0

    assert main(["undo"]) == 0
    assert radio.state["PC"] == "050" and radio.state["EX010102"] == "1"


def test_dry_run_writes_nothing(radio):
    main(["discover"])
    main(["capture", "a"])
    radio.state["PC"] = "025"
    radio.writes.clear()
    assert main(["apply", "-n", "a"]) == 0
    assert radio.writes == []


def test_rejected_write_is_reported(radio, capsys):
    main(["discover"])
    main(["capture", "a"])
    radio.state["EX020102"] = "9"
    assert main(["apply", "a"]) == 1
    assert "FAILED" in capsys.readouterr().out


def test_filters_and_overwrite_guard(radio):
    main(["discover"])
    main(["capture", "tuner", "--only", "EX01*,AC"])
    _, saved = store.read_settings(store.profile_path("dx10", "tuner"))
    assert set(saved) == {"EX010101", "EX010102", "EX010104", "EX010201", "AC"}
    with pytest.raises(SystemExit):
        main(["capture", "tuner"])


def test_wrong_radio_refused(radio):
    radio.state["ID"] = "0670"
    with pytest.raises(SystemExit, match="ID0670"):
        main(["discover"])


def test_manual_labels_and_protected_menus(radio, capsys):
    # EX030108 is CAT RATE on the FTDX10: changing it mid-session would cut the link
    radio.state["EX030108"] = "3"
    # groups 03 and 04 are documented; 05 isn't in the manual (like the real EX0601xx)
    radio.state.update({"EX030101": "1", "EX040101": "K2XYZ", "EX050101": "0"})
    main(["discover"])
    items = store.load_items("dx10")
    assert items["EX010101"] == "AF TREBLE GAIN"
    assert "EX030108" not in items and "EX050101" not in items
    err = capsys.readouterr().err
    assert "EX030108" in err and "EX050101" in err

    # even a hand-edited profile can't write it
    path = store.profile_path("dx10", "evil")
    store.write_settings(path, "", {"radio": "ftdx10"}, {"EX030108": "0", "PC": "050"})
    radio.writes.clear()
    assert main(["apply", "evil"]) == 0
    assert radio.writes == [("PC", "050")]


def test_agc_auto_variants_and_tuner_never_tunes(radio):
    radio.state.update({"GT0": "5", "AC": "002"})  # AUTO-MID, tuning in progress
    main(["discover"])
    main(["capture", "a"])
    _, saved = store.read_settings(store.profile_path("dx10", "a"))
    assert saved["GT0"] == "4" and saved["AC"] == "001"

    radio.state["GT0"] = "6"  # AUTO-SLOW is the same setting as far as CAT can write
    assert main(["diff", "a"]) == 0

    path = store.profile_path("dx10", "a")
    store.write_settings(path, "", {"radio": "ftdx10"}, {"AC": "002"}, {})
    radio.state["AC"] = "000"
    radio.writes.clear()
    main(["apply", "a"])
    assert radio.writes == [("AC", "001")]


def test_builtin_and_user_sections(radio, tmp_path, capsys):
    # TUNER SELECT plus a TX AUDIO item, so @tuner and @tx-audio have something to find
    radio.state.update({"EX030101": "1", "EX030105": "1", "EX030301": "05"})
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        cfg.read_text().replace('default_rig = "dx10"\n', 'default_rig = "dx10"\n[sections]\nantenna = ["@tuner", "PC"]\n')
        + '[rigs.dx10.sections]\nloop = "@antenna, EX0303*"\n'
    )
    main(["discover"])

    main(["capture", "tuner", "--only", "@tuner"])
    _, saved = store.read_settings(store.profile_path("dx10", "tuner"))
    assert set(saved) == {"AC", "EX030105"}

    main(["capture", "loop", "--only", "@loop"])
    _, saved = store.read_settings(store.profile_path("dx10", "loop"))
    assert set(saved) == {"AC", "EX030105", "PC", "EX030301"}

    main(["capture", "notx", "--exclude", "@tx,@tuner,@rx"])
    _, saved = store.read_settings(store.profile_path("dx10", "notx"))
    assert "PC" not in saved and "AC" not in saved and "PA0" not in saved and "EX010101" in saved

    with pytest.raises(SystemExit, match="unknown section @nope"):
        main(["capture", "x", "--only", "@nope"])

    capsys.readouterr()
    assert main(["sections"]) == 0
    out = capsys.readouterr().out
    assert "@ssb" in out and "@antenna" in out and "@loop" in out
    assert main(["sections", "tuner"]) == 0
    assert "EX030105   TUNER SELECT" in capsys.readouterr().out


def test_profile_file_is_readable(radio):
    radio.state.update({"EX030105": "1"})
    main(["discover"])
    main(["capture", "a", "-m", "hexbeam, tuner on"])
    text = store.profile_path("dx10", "a").read_text()
    assert "# --- RADIO SETTING > MODE SSB  (@ssb) ---" in text
    assert "# --- OPERATION SETTING > GENERAL  (@general) ---" in text
    assert "# --- Front panel  (@rx, @tx, @tuner, @power) ---" in text
    assert '# TUNER SELECT' in text and '# RF power' in text
    meta, settings = store.read_settings(store.profile_path("dx10", "a"))  # still valid TOML
    assert meta["note"] == "hexbeam, tuner on" and settings["EX030105"] == "1"


@pytest.mark.parametrize("reject", [False, True])
def test_slow_setting_is_given_time_to_change(tmp_path, monkeypatch, capsys, reject):
    # The tuner relays take a moment: the read-back right after the write
    # still shows the old value (or the write is answered with "?").
    monkeypatch.setenv("RIGCONF_HOME", str(tmp_path))
    r = FakeRadio({**MENUS, **CORE, "EX030105": "1"}, slow={"EX030105": 0.25}, slow_reject=reject)
    (tmp_path / "config.toml").write_text(f'[rigs.dx10]\nradio = "ftdx10"\nport = "{r.port}"\ntimeout = 0.1\n')
    try:
        main(["discover"])
        main(["capture", "a"])
        r.state["EX030105"] = "2"
        capsys.readouterr()
        assert main(["apply", "a"]) == 0
        out = capsys.readouterr().out
        assert "ok (took" in out and "MISMATCH" not in out and "FAILED" not in out
        assert r.state["EX030105"] == "1"
    finally:
        r.close()


def test_real_mismatch_still_reported_after_waiting(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RIGCONF_HOME", str(tmp_path))
    from rigconf import engine
    monkeypatch.setattr(engine, "SETTLE_DELAYS", (0.05, 0.05))
    r = FakeRadio({**MENUS, **CORE}, slow={"PC": 5})
    (tmp_path / "config.toml").write_text(f'[rigs.dx10]\nradio = "ftdx10"\nport = "{r.port}"\ntimeout = 0.1\n')
    try:
        main(["discover"])
        main(["capture", "a"])
        r.state["PC"] = "050"
        capsys.readouterr()
        assert main(["apply", "a"]) == 1
        assert "MISMATCH, radio reads '050'" in capsys.readouterr().out
    finally:
        r.close()


class TunerRadio(FakeRadio):
    """Models the FTDX10: changing TUNER SELECT (EX030105) turns the tuner
    off OFF_AFTER seconds later, and AC writes are refused for BUSY seconds
    while the radio switches over."""

    busy_until = 0.0
    off_after, busy = 0.3, 1.0

    def _handle(self, cmd):
        import time

        if cmd.startswith("AC") and len(cmd) > 2 and time.monotonic() < self.busy_until:
            self._reply("?;")
            return
        before = self.state.get("EX030105")
        super()._handle(cmd)
        if cmd.startswith("EX030105") and len(cmd) > 8 and self.state["EX030105"] != before:
            import threading

            self.busy_until = time.monotonic() + self.busy
            threading.Timer(self.off_after, self.state.__setitem__, ("AC", "000")).start()


@pytest.mark.parametrize("start_ac", ["001", "000"])
@pytest.mark.parametrize("timing", ["refuses-while-busy", "turns-off-late"])
def test_tuner_state_is_restored_after_switching_tuners(tmp_path, monkeypatch, capsys, start_ac, timing):
    monkeypatch.setenv("RIGCONF_HOME", str(tmp_path))
    from rigconf import engine
    monkeypatch.setattr(engine, "TUNER_STABLE", 1.0)
    r = TunerRadio({**MENUS, **CORE, "EX030105": "2", "AC": "001"})
    if timing == "turns-off-late":
        # accepts AC at once, then turns the tuner off after rigconf wrote it
        r.off_after, r.busy = 0.6, 0.0
    (tmp_path / "config.toml").write_text(f'[rigs.dx10]\nradio = "ftdx10"\nport = "{r.port}"\ntimeout = 0.1\n')
    try:
        main(["discover"])
        main(["capture", "external"])  # external tuner, on
        r.state.update({"EX030105": "0", "AC": start_ac})  # internal tuner
        r.writes.clear()
        capsys.readouterr()

        assert main(["apply", "external"]) == 0
        out = capsys.readouterr().out
        assert "FAILED" not in out and "MISMATCH" not in out
        assert r.state["AC"] == "001" and r.state["EX030105"] == "2"
        # tuner off (if it was on), switch tuners, then tuner on last (again
        # if the radio turned it off after the first try)
        first = ([("AC", "000")] if start_ac == "001" else []) + [("EX030105", "2"), ("AC", "001")]
        assert r.writes[: len(first)] == first
        assert set(r.writes[len(first):]) <= {("AC", "001")}
        time.sleep(0.7)
        assert r.state["AC"] == "001"  # and it stays on

        assert main(["undo"]) == 0
        time.sleep(0.7)
        assert r.state["EX030105"] == "0" and r.state["AC"] == start_ac
    finally:
        r.close()


def test_tuner_switch_shows_in_dry_run(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RIGCONF_HOME", str(tmp_path))
    r = TunerRadio({**MENUS, **CORE, "EX030105": "2", "AC": "001"})
    (tmp_path / "config.toml").write_text(f'[rigs.dx10]\nradio = "ftdx10"\nport = "{r.port}"\ntimeout = 0.1\n')
    try:
        main(["discover"])
        main(["capture", "external"])
        r.state["EX030105"] = "0"
        capsys.readouterr()
        main(["apply", "-n", "external"])
        assert "001 (ON) -> 001 (ON)  set last, after the tuner switch" in capsys.readouterr().out
        assert r.writes == []
    finally:
        r.close()


def test_values_are_explained_in_files_and_output(radio, capsys):
    radio.state.update({"EX030105": "1", "EX010104": "0300"})  # TUNER SELECT, AGC FAST DELAY
    main(["discover"])
    items = store.items_path("dx10").read_text()
    assert "# 0: INT 1: EXT1 2: EXT2 3: EXT3" in items  # choices, for hand edits
    main(["capture", "a"])
    text = store.profile_path("dx10", "a").read_text()
    assert "# TUNER SELECT: EXT1" in text
    assert "# AGC FAST DELAY: 300 msec" in text
    assert "# RF power: 100 W" in text and "# Antenna tuner: OFF" in text
    assert "# AF TREBLE GAIN\n" in text  # nothing to add when the number says it all

    radio.state["EX030105"] = "2"
    capsys.readouterr()
    assert main(["diff", "a"]) == 1
    assert "radio=2 (EXT2)  profile=1 (EXT1)" in capsys.readouterr().out
    main(["apply", "a"])
    assert "2 (EXT2) -> 1 (EXT1)" in capsys.readouterr().out


@pytest.mark.parametrize("radio_key, key, value, means", [
    ("ftdx10", "EX010107", "05", "300 Hz"),     # stepped run: 01: 100 Hz ~ 19: 1000 Hz
    ("ft991a", "MT010", "146520000-012010A030020            ", "146.520 MHz DATA-FM clar -120 Hz DCS ENC/DEC - shift"),
    ("ft891", "MTP1L", "007074000+0000007000000           ", "7.074 MHz CW-R"),
    ("ftdx10", "MT001", "", "empty"),
    ("ftdx10", "FB", "007074000", "7.074 MHz"),
    ("ftdx10", "MD1", "C", "DATA-U"),
    ("ftdx10", "EX010107", "00", "OFF"),
    ("ftdx10", "EX020203", "30", "3.0"),        # sent scaled: 2.5 ~ 4.5 as 25 ~ 45
    ("ftdx10", "EX010320", "12", "100.0 Hz"),   # CTCSS tone
    ("ftdx10", "EX010214", "1000", "MCVR"),
    ("ftdx10", "EX010214", "0050", "FIX 50"),
    ("ftdx10", "EX030114", "+05", "+5 kHz"),
    ("ftdx10", "EX030202", "-10", None),        # a plain number needs no comment
    ("ftdx10", "PR0", "1", "OFF"),              # FTDX10: 1 = OFF, 2 = ON
    ("ft891", "PR0", "1", "ON"),                # FT-891: 0 = OFF, 1 = ON
    ("ftdx10", "FA", "014074000", "14.074 MHz"),
    ("ft991a", "EX057", "0300", "300 msec"),    # "(P2 = 0030 ~ 3000, 10 msec/step)"
    ("ft991a", "EX064", "-0500", "-500 Hz"),
    ("ft991a", "EX015", "000", "OFF"),
    ("ft991a", "EX141", "2", "EXTERNAL"),
    ("ft891", "EX0803", "-0500", "-500 Hz"),   # "(10 Hz/steps)" after the range
    ("ft891", "EX1507", "10", "2400 Hz"),
])
def test_meanings(radio_key, key, value, means):
    from rigconf.meanings import describe

    assert describe(radio_key, key, value) == means


VFO = {"MD0": "2", "FA": "014074000", "NA0": "0", "SH0": "012", "FB": "007074000", "ST": "0"}


def test_vfo_a_and_b_captured_only_when_asked_and_written_last(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RIGCONF_HOME", str(tmp_path))
    r = FakeRadio({**MENUS, **CORE, **VFO})  # no MD1/NA1/SH1, like the smaller radios
    (tmp_path / "config.toml").write_text(f'[rigs.dx10]\nradio = "ftdx10"\nport = "{r.port}"\ntimeout = 0.1\n')
    try:
        main(["discover"])
        err = capsys.readouterr().err
        items = store.load_items("dx10")
        assert {"FB", "ST", "SH0"} <= set(items) and "MD1" not in items
        assert "MD1" not in err  # optional keys are dropped quietly

        main(["capture", "plain"])
        main(["capture", "ft8", "--with-vfo"])
        main(["capture", "tune", "--only", "@vfo"])
        _, plain = store.read_settings(store.profile_path("dx10", "plain"))
        _, ft8 = store.read_settings(store.profile_path("dx10", "ft8"))
        _, tune = store.read_settings(store.profile_path("dx10", "tune"))
        assert not set(VFO) & set(plain)
        assert set(VFO) <= set(ft8) and "PC" in ft8
        assert set(tune) == set(VFO)
        text = store.profile_path("dx10", "tune").read_text()
        assert "# VFO-B frequency: 7.074 MHz" in text and "# Split: OFF" in text
        assert "(@vfo)" in text

        r.state.update({"SH0": "008", "MD0": "1", "FB": "014074000", "PC": "050", "NA0": "1"})
        r.writes.clear()
        main(["apply", "ft8"])
        # front panel first, then mode, narrow, width, VFO-B: the radio's order
        assert [k for k, _ in r.writes] == ["PC", "MD0", "NA0", "SH0", "FB"]
        assert main(["diff", "ft8"]) == 0
    finally:
        r.close()


def mem(freq, mode="2", tag=""):
    """An MT value: frequency, no clarifier, MODE, simplex, TAG."""
    return f"{freq}+000000{mode}000000{tag:<12}"


def test_memory_channels(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RIGCONF_HOME", str(tmp_path))
    r = FakeRadio({**MENUS, **CORE})
    (tmp_path / "config.toml").write_text(f'[rigs.dx10]\nradio = "ftdx10"\nport = "{r.port}"\ntimeout = 0.1\n')
    try:
        main(["discover"])
        assert "none answered" in capsys.readouterr().err
        assert not any(k.startswith("MT") for k in store.load_items("dx10"))

        r.memories.update({"MT001": mem("014074000", "C", "FT8 20"), "MTP1L": mem("007000000")})
        main(["discover"])
        assert "+ 117 memory channels (2 in use)" in capsys.readouterr().out
        items = store.load_items("dx10")
        assert items["MT001"] == "Memory 001" and items["MTP9U"] == "PMS P9U"

        main(["capture", "plain"])
        main(["capture", "chans", "--only", "@memories"])
        _, plain = store.read_settings(store.profile_path("dx10", "plain"))
        _, chans = store.read_settings(store.profile_path("dx10", "chans"))
        assert not any(k.startswith("MT") for k in plain)
        assert chans == {"MT001": mem("014074000", "C", "FT8 20"), "MTP1L": mem("007000000")}  # empties left out
        text = store.profile_path("dx10", "chans").read_text()
        assert '# Memory 001: 14.074 MHz DATA-U "FT8 20"' in text and "(@memories)" in text
        main(["capture", "all", "--with-memories"])
        _, every = store.read_settings(store.profile_path("dx10", "all"))
        assert "MT001" in every and "PC" in every

        # a cleared channel is filled again, a changed one put back
        del r.memories["MT001"]
        r.memories["MTP1L"] = mem("007074000")
        r.writes.clear()
        capsys.readouterr()
        assert main(["apply", "chans"]) == 0
        out = capsys.readouterr().out
        assert '(empty) -> 14.074 MHz DATA-U "FT8 20"' in out
        assert sorted(k for k, _ in r.writes) == ["MT001", "MTP1L"]
        assert main(["diff", "chans"]) == 0

        # undo can put MTP1L back but can't empty MT001 again
        assert main(["undo"]) == 0
        assert "can't be erased" in capsys.readouterr().err
        assert r.memories["MTP1L"] == mem("007074000") and "MT001" in r.memories
    finally:
        r.close()


def test_open_survives_junk_in_radio_buffer(tmp_path, monkeypatch):
    """A stray byte on the line at port open must not swallow the first command
    (seen on a real FT-891: setup found it, then every scan timed out)."""
    monkeypatch.setenv("RIGCONF_HOME", str(tmp_path))
    r = FakeRadio({**MENUS, **CORE}, rid="0761", junk="\x00", ai="1")
    (tmp_path / "config.toml").write_text(
        f'[rigs.dx10]\nradio = "ftdx10"\nport = "{r.port}"\ntimeout = 0.1\n'
    )
    try:
        assert main(["discover"]) == 0
        assert r.state["AI"] == "1"
    finally:
        r.close()

