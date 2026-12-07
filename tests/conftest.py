import pytest

from rigconf import engine


@pytest.fixture(autouse=True)
def quick_tuner_watch(monkeypatch):
    """The real 2 s wait for the tuner to hold would make the tests slow."""
    monkeypatch.setattr(engine, "TUNER_STABLE", 0.5)
