import pytest

from rigconf import engine


@pytest.fixture(autouse=True)
def quick_tuner_watch(monkeypatch):
    """The real 2 s wait for the tuner to hold would make the tests slow."""
    monkeypatch.setattr(engine, "TUNER_STABLE", 0.5)


@pytest.fixture(autouse=True)
def quick_deaf_waits(monkeypatch):
    """The FT-891's real ~1 s deafness after an error would make the tests slow;
    tests that model it set their own short times."""
    import dataclasses

    from rigconf import cat, detect, radios
    monkeypatch.setattr(detect, "DEAF", 0.01)
    monkeypatch.setattr(cat, "RETRY_WAIT", 0.01)
    for key, radio in radios.RADIOS.items():
        if radio.holdoff:
            monkeypatch.setitem(radios.RADIOS, key, dataclasses.replace(radio, holdoff=0.0))
