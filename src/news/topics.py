"""Topics-only classification, for story groups geotagged before topics existed.

New groups never come through here: the geotag call classifies them while it
reads them for places (:class:`src.news.geotag.Geotagger`). This is the
backfill, and it reads exactly what that call reads - the same story envelope,
model and effort - so a story's topic does not depend on which path labelled
it. Only the system prompt differs: it drops the subdivision list, which
topics do not need.
"""

from __future__ import annotations

import json
from typing import Any

from src.news.geotag import StoryTagger
from src.news.store import NewsStore
from src.prompts.topic_prompts import clean_topics, topics_schema, topics_system


class TopicTagger(StoryTagger):
    kind = "topics"

    def __init__(self, store: NewsStore) -> None:
        super().__init__(store, topics_system())

    def _schema(self) -> dict[str, Any]:
        return topics_schema()

    def _pending_groups(self) -> set[str]:
        return set(self.store.groups_needing_topics())

    def _runs(self) -> dict[str, dict[str, Any]]:
        return {
            group_id: run
            for group_id, run in self.store.topic_runs().items()
            if run["via"] == "topics"
        }

    def _save_failure(self, base: dict[str, Any], status: str, raw: str | None) -> None:
        self.store.save_topics({**base, "status": status, "via": "topics", "raw": raw}, None, [])

    def _save_answer(self, base: dict[str, Any], parsed: dict[str, Any]) -> None:
        topics = clean_topics(parsed)
        self.store.save_topics(
            {
                **base,
                "status": "ok" if topics else "errored",
                "via": "topics",
                "raw": json.dumps(parsed),
            },
            *(topics or (None, [])),
        )
