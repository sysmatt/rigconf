"""Emoji by name: the data behind the GUI's ":" search and emoji picker.

    search("sat")      -> 📡 satellite antenna, 🛰️ satellite, ...
    search("radio")    -> 📻 radio, ... (CLDR keywords count too)

A query matches when each of its words starts a word of the emoji's name or
keywords. Names come first, then shorter names, then Unicode's order.
"""

import re
from dataclasses import dataclass
from functools import lru_cache

from .emoji_data import DATA, GROUPS

WORD = re.compile(r"[^\W_]+")


@dataclass(frozen=True)
class Emoji:
    char: str
    version: float  # Emoji version it came in (fonts lag behind)
    group: int  # index into GROUPS
    name: str
    keywords: str

    @property
    def name_words(self):
        return _words(self.name)

    @property
    def words(self):
        return _words(self.name + " " + self.keywords)


@lru_cache(maxsize=None)
def _words(text):
    return tuple(WORD.findall(text.lower()))


@lru_cache(maxsize=None)
def all_emoji():
    out = []
    for line in DATA.splitlines():
        char, version, group, name, keywords = line.split("\t")
        out.append(Emoji(char, float(version), int(group), name, keywords))
    return tuple(out)


def groups():
    return GROUPS


def search(query, items=None, limit=None):
    """Emoji matching QUERY (words, "_" or spaces between them), best first."""
    q = WORD.findall(query.lower().replace("_", " "))
    if not q:
        return []
    items = all_emoji() if items is None else items
    hits = []
    for i, e in enumerate(items):
        words = e.words
        if all(any(w.startswith(p) for w in words) for p in q):
            in_name = all(any(w.startswith(p) for w in e.name_words) for p in q)
            hits.append(((not in_name, not e.name.lower().startswith(q[0]), len(e.name), i), e))
    hits.sort(key=lambda h: h[0])
    out = [e for _, e in hits]
    return out[:limit] if limit else out
