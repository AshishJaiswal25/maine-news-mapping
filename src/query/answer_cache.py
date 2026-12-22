"""Finished answers, kept for repeat questions on the same data.

The front page offers example questions, and people click them: about a fifth
of logged questions were exact repeats. Each repeat cost a full answer, though
nothing it rested on could have changed, since the data updates once a day.

An answer is reused only when all three of these match:

* the question, compared without case, spacing or a trailing "?";
* the earlier conversation, as the model would have seen it;
* the data version: the news window's and the registry's files, unchanged
  since the answer was made.

Answers that read the live Media Cloud archive are not kept, because that
archive changes under them. Entries also expire after a fixed time, which is
what bounds staleness when the registry is read from ArcGIS, whose edits this
process cannot see.

State is in memory, like the spend guard's: a restart empties it.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Iterable
from pathlib import Path

from src.agent.repository import DEFAULT_STORE
from src.news.store import DEFAULT_NEWS_DB
from src.query import memory
from src.query.schemas import Answer, HistoryTurn
from src.utils.config import settings

# Fetches that query Media Cloud live rather than the stored window.
LIVE_FETCHES = frozenset({"search_maine_news", "town_mention_counts", "maine_news_sources"})

_SPACE = re.compile(r"\s+")
_TRAILING = re.compile(r"[\s?!.]+$")


def normalize_question(question: str) -> str:
    """The question as compared: "What was the news in Machias?" matches
    "what was the news in machias"."""
    text = question.replace("\u2019", "'").casefold()
    return _TRAILING.sub("", _SPACE.sub(" ", text).strip())


def _stamp(path: Path) -> str:
    # The write-ahead log too: SQLite can take a write there and leave the
    # main file's size and time unchanged until a checkpoint.
    parts = []
    for candidate in (path, path.with_name(path.name + "-wal")):
        try:
            stat = candidate.stat()
        except OSError:
            parts.append("-")
        else:
            parts.append(f"{stat.st_mtime_ns}:{stat.st_size}")
    return f"{path}={'/'.join(parts)}"


def data_version() -> str:
    """Changes whenever the stored data an answer could rest on changes."""
    news = settings.news_db_path or DEFAULT_NEWS_DB
    return "|".join((settings.read_source, _stamp(news), _stamp(DEFAULT_STORE)))


def cacheable(answer: Answer) -> bool:
    """Whether an answer rests only on stored data."""
    return not any(record.fetch in LIVE_FETCHES for record in answer.fetches)


class AnswerCache:
    """A bounded, expiring map from question to finished answer."""

    def __init__(self, max_entries: int, ttl_s: float) -> None:
        self.max_entries = max_entries
        self.ttl_s = ttl_s
        self.hits = 0
        self.misses = 0
        self._entries: OrderedDict[str, tuple[float, Answer]] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def key(
        question: str,
        history: Iterable[HistoryTurn] = (),
        version: str | None = None,
    ) -> str:
        parts = [
            version if version is not None else data_version(),
            normalize_question(question),
            memory.fingerprint(history),
        ]
        return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()

    def get(self, key: str, now: float | None = None) -> Answer | None:
        now = time.monotonic() if now is None else now
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or now - entry[0] > self.ttl_s:
                if entry is not None:
                    del self._entries[key]
                self.misses += 1
                return None
            self._entries.move_to_end(key)
            self.hits += 1
            return entry[1]

    def put(self, key: str, answer: Answer, now: float | None = None) -> bool:
        """Keep ``answer``; False when it may not be kept."""
        if self.max_entries <= 0 or not cacheable(answer):
            return False
        now = time.monotonic() if now is None else now
        with self._lock:
            self._entries[key] = (now, answer)
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)
        return True

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)
