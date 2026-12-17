"""Emoji search, without Qt."""

from rigconf import emoji


def chars(query, **kw):
    return [e.char for e in emoji.search(query, **kw)]


def test_names_and_keywords_are_searched_by_word_start():
    assert chars("sat", limit=2) == ["🛰️", "📡"]  # names first, shorter first
    assert "📻" in chars("radio")
    assert "📡" in chars("dish")  # a CLDR keyword, not in the name
    assert chars("satellite_ant") == chars("satellite ant") == ["📡"]
    assert "🇺🇸" in chars("flag united")
    assert "🇷🇪" not in chars("flag uni")  # "Réunion" is one word
    assert chars("") == [] and chars(":") == []


def test_data_covers_sequences_but_not_skin_tones():
    every = {e.char for e in emoji.all_emoji()}
    assert {"👨‍🔧", "🇺🇸", "1️⃣", "👍"} <= every
    assert "👍🏽" not in every
    assert len(emoji.groups()) == 9 and all(0 <= e.group < 9 for e in emoji.all_emoji())
