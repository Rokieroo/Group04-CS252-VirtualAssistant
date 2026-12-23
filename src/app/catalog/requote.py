"""Carry a learner's work from one version of their file to the next (#626).

Stage links hang on a file's stored pages, and answers, removals and review cards on its
stored exercises. A new version therefore continues the rows it can instead of replacing
them all: pages are matched by their words, questions by theirs, wherever they are printed
now. Pure functions; the backend stores the result.
"""

import re
import unicodedata
from bisect import bisect_right
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

_NUMBER = re.compile(r"(?i)\d+(?:\.\d+)*[a-z]?")
_MARKER = re.compile(r"(?<!\w)[A-H][.)]")


def page_key(text: str) -> str:
    """What makes two pages the same: their words, not their line breaks or how accents
    are encoded, both of which change when a file is exported again."""
    return " ".join(unicodedata.normalize("NFC", text or "").split())


def match_pages(old: Sequence[str], new: Sequence[str]) -> dict[int, int]:
    """Index of each new page -> index of the old page it continues; each old page once.

    Pages with the same words are paired first, also when they moved. A page whose words
    changed (or that has none, such as a scan) then continues the old page in the same
    place between its neighbours, so its stage links stay.
    """
    places = defaultdict(list)
    for index in reversed(range(len(old))):
        places[page_key(old[index])].append(index)
    found = {}
    for index, text in enumerate(new):
        if (key := page_key(text)) and places.get(key):
            found[index] = places[key].pop()
    upper, bound = {}, len(old)
    for index in reversed(range(len(new))):
        bound = upper[index] = found.get(index, bound)
    free, lower = sorted(set(range(len(old))) - set(found.values())), -1
    for index in range(len(new)):
        if index not in found:
            place = bisect_right(free, lower)
            if place == len(free) or free[place] >= upper[index]:
                continue
            found[index] = free.pop(place)
        lower = found[index]
    return found


def once_per_page(items: Sequence[Mapping]) -> list[Mapping]:
    """The questions of a file; one printed twice on the same page is one exercise."""
    first = {}
    for item in items:
        first.setdefault((item["source_id"], item["quote_hash"]), item)
    return list(first.values())


@dataclass
class Requoted:
    """Stored exercises next to what the file prints now, as indexes into the two lists."""

    same: list[tuple[int, int]] = field(default_factory=list)  # word for word as before
    reread: list[tuple[int, int]] = field(default_factory=list)  # other options or answer
    new: list[int] = field(default_factory=list)
    gone: list[int] = field(default_factory=list)  # stored, but no longer printed


def match_quotes(stored: Sequence[Mapping], items: Sequence[Mapping]) -> Requoted:
    """Which stored exercise each question the file prints now continues.

    Both sides carry the columns of ``exercises`` (``source_id``, ``source_hash``,
    ``quote_start``, ``quote_hash``, ``location``, ``prompt``, ``choices``), in reading
    order. A question is looked up by its exact words, on its own page and then anywhere in
    the file (text added before it moves it). One that keeps its number and wording but has
    another answer, or options that are read better, continues its row too: it is still the
    question the learner answered.
    """
    result = Requoted()
    before = [_keys(exercise) for exercise in stored]
    after = [_keys(item) for item in items]
    free, left = dict.fromkeys(range(len(stored))), dict.fromkeys(range(len(items)))

    def pair(into, key):
        waiting = defaultdict(deque)
        for old in free:
            waiting[key(before[old])].append(old)
        for index in list(left):
            if candidates := waiting.get(key(after[index])):
                old = candidates.popleft()
                into.append((old, index))
                del free[old], left[index]

    # On its own page first, or another copy of a question would take its row.
    pair(result.same, lambda e: (e["page"], e["hash"]))
    # The same place in the same text: only the way it is read has changed.
    pair(result.reread, lambda e: e["place"])
    pair(result.reread, lambda e: (e["page"], e["number"], e["words"]))
    pair(result.same, lambda e: e["hash"])
    pair(result.reread, lambda e: (e["number"], e["words"]))
    result.new, result.gone = list(left), list(free)
    return result


def _keys(exercise: Mapping) -> dict:
    label = _NUMBER.search(exercise["location"] or "")
    # All that is printed but the spacing, however the options were split: 7 - 3 is not 7 + 3.
    text = " ".join([exercise["prompt"] or "", *(exercise["choices"] or [])])
    text = unicodedata.normalize("NFC", _MARKER.sub(" ", text)).casefold()
    return {
        "page": exercise["source_id"],
        "place": (exercise["source_id"], exercise["source_hash"], exercise["quote_start"]),
        "hash": exercise["quote_hash"],
        "number": label.group().lower() if label else "",
        "words": "".join(text.split()),
    }
