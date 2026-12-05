import os
import subprocess

import pytest

from rigconf import detect, store
from rigconf.cli import main

from .fake_radio import FakeRadio

SERIAL = "usb-Silicon_Labs_CP2105_Dual_USB_to_UART_Bridge_Controller_{}-if00-port0"


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """A fake /dev/serial/by-id; plug(radio, usb_serial) connects a FakeRadio to it."""
    monkeypatch.setenv("RIGCONF_HOME", str(tmp_path))
    by_id = tmp_path / "by-id"
    by_id.mkdir()
    monkeypatch.setattr(detect, "BY_ID", str(by_id))
    monkeypatch.setattr(detect, "PROBE_TIMEOUT", 0.1)
    radios = []

    def plug(usb_serial, **kw):
        r = FakeRadio({"PC": "100", "AC": "000"}, **kw)
        link = by_id / SERIAL.format(usb_serial)
        link.symlink_to(r.port)
        r.link = str(link)
        radios.append(r)
        return r

    yield plug
    for r in radios:
        r.close()


def config():
    return store.load_config()


def test_setup_finds_two_rigs_and_their_bauds(bench, capsys):
    dx10 = bench("01A2B3C4", rid="0761", baud=38400)
    ft891 = bench("05E6F7A8", rid="0650", baud=9600)
    assert main(["setup"]) == 0
    rigs = config()["rigs"]
    assert rigs["ft-dx10"] == {"radio": "ftdx10", "port": dx10.link, "baud": 38400}
    assert rigs["ft-891"] == {"radio": "ft891", "port": ft891.link, "baud": 9600}
    out = capsys.readouterr().out
    assert "Found 2 radios" in out and "rigconf -r ft-dx10 discover" in out

    # Two connected: refuse to guess. Unplug one: the other is used without -r.
    with pytest.raises(SystemExit, match="2 rigs connected: ft-dx10, ft-891"):
        main(["raw", "ID"])
    assert main(["-r", "FT-891", "raw", "ID"]) == 0  # -r ignores case
    assert "ID0650;" in capsys.readouterr().out
    os.unlink(dx10.link)
    assert main(["raw", "ID"]) == 0
    assert "ID0650;" in capsys.readouterr().out


def test_twins_are_named_by_usb_serial(bench, capsys):
    bench("0000C3F5", rid="0650")
    bench("0000A1B2", rid="0650")
    main(["setup"])
    assert set(config()["rigs"]) == {"ft-891-c3f5", "ft-891-a1b2"}
    out = capsys.readouterr().out
    assert "More than one FT-891" in out and "ft-891-a1b2" in out and "Rename them" in out


def test_rerun_keeps_edits_and_follows_baud_change(bench, capsys):
    dx10 = bench("01A2B3C4", rid="0761", baud=38400)
    main(["setup"])
    path = store.config_path()
    path.write_text(path.read_text().replace("[rigs.ft-dx10]", "# my main rig\n[rigs.ft-dx10]") + "timeout = 0.3\n")

    main(["setup"])
    assert "up to date" in capsys.readouterr().out

    dx10.baud = 19200  # someone changed CAT RATE on the radio
    bench("05E6F7A8", rid="0670")  # and a new radio appeared
    main(["setup"])
    text = path.read_text()
    assert "# my main rig" in text and "timeout = 0.3" in text
    rigs = config()["rigs"]
    assert rigs["ft-dx10"]["baud"] == 19200 and rigs["ft-dx10"]["timeout"] == 0.3
    assert rigs["ft-991a"]["radio"] == "ft991a"
    assert "baud 38400 -> 19200" in capsys.readouterr().out


def test_existing_name_gets_a_suffix_for_a_second_radio(bench, capsys):
    first = bench("0000AAAA", rid="0650")
    main(["setup"])
    os.unlink(first.link)  # the first one is unplugged...
    bench("0000BBBB", rid="0650")  # ...and a second FT-891 shows up
    main(["setup"])
    assert set(config()["rigs"]) == {"ft-891", "ft-891-bbbb"}
    out = capsys.readouterr().out
    assert "Not connected (kept in config): ft-891" in out


def test_port_without_radio_asks_the_radio(bench, capsys):
    r = bench("01A2B3C4", rid="0650", baud=19200)
    assert main(["--port", r.link, "raw", "PC"]) == 0
    assert "PC100;" in capsys.readouterr().out


def test_busy_port_is_skipped_and_refused(bench, capsys):
    r = bench("01A2B3C4", rid="0761")
    holder = subprocess.Popen(["sleep", "10"], stdin=open(r.link))
    try:
        main(["setup"])
        assert "in use by sleep" in capsys.readouterr().out
        with pytest.raises(SystemExit, match="in use by sleep"):
            main(["--port", r.link, "--radio", "ftdx10", "raw", "ID"])
    finally:
        holder.kill()
        holder.wait()
