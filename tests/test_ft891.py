"""The FT-891's CAT quirks, as seen on a real radio:

- it answers a bare ";" (an empty command) with "?;";
- after any error it ignores everything for 0.5-1 s;
- garbage (a probe at the wrong baud) counts as an error.
"""

import pytest

from rigconf import cat, detect
from rigconf.cat import CatError, CatTimeout, Rig, Unsupported

from .fake_radio import FakeRadio

DEAF = 0.2


@pytest.fixture
def ft891():
    r = FakeRadio({"FA": "014074000", "PC": "100", "EX0101": "0300"}, rid="0650", deaf=DEAF, readonly={"EX0101"})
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
    r = FakeRadio({}, rid="0650", junk="x", deaf=DEAF)
    try:
        assert detect.probe(r.port, bauds=[38400], timeout=0.1) == (38400, "0650")
    finally:
        r.close()


def test_holdoff_waits_out_the_deafness(ft891):
    with Rig(ft891.port, timeout=0.1, holdoff=DEAF * 1.5) as r:
        with pytest.raises(Unsupported):
            r.query("XX")
        assert r.query("ID") == "0650"


def test_without_holdoff_the_next_query_is_lost(ft891):
    with Rig(ft891.port, timeout=0.1) as r:
        with pytest.raises(Unsupported):
            r.query("XX")
        with pytest.raises(CatTimeout):
            r.query("ID")


def test_rejected_write_is_reported_not_a_timeout(ft891):
    with Rig(ft891.port, timeout=0.1, holdoff=DEAF * 1.5) as r:
        with pytest.raises(CatError, match="rejected EX01010500 .still '0300'"):
            r.set("EX0101", "0500")
        assert r.query("PC") == "100"


def test_open_retries_past_junk(monkeypatch):
    monkeypatch.setattr(cat, "RETRY_WAIT", DEAF * 1.5)
    r = FakeRadio({}, rid="0650", junk="x", deaf=DEAF)
    try:
        with Rig(r.port, timeout=0.1, holdoff=DEAF * 1.5) as rig:
            assert rig.query("ID") == "0650"
    finally:
        r.close()
