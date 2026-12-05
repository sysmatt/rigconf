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
