"""The FT-891's CAT quirks, as measured on a real radio with tools/catdebug.py:

- it answers a bare ";" (an empty command) with "?;", then ignores
  everything for 0.8-1 s; garbage from a probe at the wrong baud does the same;
- ordinary errors ("?;" for an unknown key or an empty memory channel) are
  harmless: the next command is answered at once.
"""

import pytest

from rigconf import cat, detect
from rigconf.cat import CatTimeout, Rig, Unsupported

from .fake_radio import FakeRadio

DEAF = 0.2


@pytest.fixture
def ft891():
    r = FakeRadio({"FA": "014074000", "PC": "100", "EX0101": "0300"}, rid="0650", deaf=DEAF)
    yield r
    r.close()


def test_probe_finds_it_after_wrong_bauds(monkeypatch):
    monkeypatch.setattr(detect, "DEAF", DEAF * 1.5)
    r = FakeRadio({}, rid="0650", baud=9600, deaf=DEAF)
    try:
        assert detect.probe(r.port, timeout=0.1) == (9600, "0650")
    finally:
        r.close()


def test_probe_asks_again_after_junk(monkeypatch):
    monkeypatch.setattr(detect, "DEAF", DEAF * 1.5)
    r = FakeRadio({}, rid="0650", junk="x")  # glued onto the first ID;, which draws "?;"
    try:
        assert detect.probe(r.port, bauds=[38400], timeout=0.1) == (38400, "0650")
    finally:
        r.close()


def test_ordinary_errors_dont_stall(ft891):
    with Rig(ft891.port, timeout=0.1) as r:
        with pytest.raises(Unsupported):
            r.query("MT099")
        assert r.query("ID") == "0650"


def test_bare_semicolon_makes_it_deaf(ft891):
    """Why rigconf must never send one."""
    with Rig(ft891.port, timeout=0.1) as r:
        r._send(";")
        with pytest.raises(Unsupported):
            r.query("ID")  # the "?;" answering the ";"
        with pytest.raises(CatTimeout):
            r.query("ID")  # and the radio isn't listening


def test_open_retries_past_junk(monkeypatch):
    monkeypatch.setattr(cat, "RETRY_WAIT", DEAF * 1.5)
    r = FakeRadio({}, rid="0650", junk="x")  # junk + "AI;" draws "?;"
    try:
        with Rig(r.port, timeout=0.1) as rig:
            assert rig.query("ID") == "0650"
    finally:
        r.close()
