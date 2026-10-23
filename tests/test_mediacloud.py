"""The Media Cloud connector and its fetches.

The risk this guards against is not a crash. It is an answer that presents an
external keyword index as though it were our reviewed registry. Media Cloud is
large and real, which makes it far more dangerous than an empty registry: a
confident number from a source that under-indexes small weeklies would look
authoritative while being wrong in the direction that matters most to this
project.

So most of these tests check labelling and refusal, not data flow. No test
makes a network call.
"""

from __future__ import annotations

from typing import Any

import pytest

from src.query import fetches
from src.query.store import JsonlQueryStore
from src.sources import mediacloud


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.utils.config.settings.mediacloud_api_key", "test-key")


@pytest.fixture
def store() -> JsonlQueryStore:
    return JsonlQueryStore()


class TestConfiguration:
    def test_not_configured_without_a_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("src.utils.config.settings.mediacloud_api_key", "")
        assert mediacloud.is_configured() is False

    def test_missing_key_error_names_the_signup_page(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("src.utils.config.settings.mediacloud_api_key", "")
        with pytest.raises(
            mediacloud.MediaCloudNotConfiguredError, match=r"search\.mediacloud\.org"
        ):
            mediacloud._require_key()

    def test_window_is_clamped(self) -> None:
        start, end = mediacloud._window(999_999)
        assert (end - start).days == mediacloud.MAX_WINDOW_DAYS
        start, end = mediacloud._window(0)
        assert (end - start).days == 1


class TestProvenanceLabelling:
    """Every row and every note must say where it came from."""

    def test_story_rows_carry_their_origin(self) -> None:
        row = mediacloud.StoryRow(
            title="Selectboard approves budget",
            source="machiasnews.com",
            published="2026-09-01",
            url="https://machiasnews.com/x",
        ).as_dict()
        assert row["from"] == mediacloud.PROVENANCE
        assert "Media Cloud" in row["from"]

    def test_search_note_states_it_is_not_our_registry(
        self, configured: None, store: JsonlQueryStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            mediacloud,
            "search_stories",
            lambda *a, **k: [
                mediacloud.StoryRow("T", "machiasnews.com", "2026-09-01", "https://x.test")
            ],
        )
        monkeypatch.setattr(mediacloud, "count_stories", lambda *a, **k: 1)

        rows, note = fetches.search_maine_news(store, "budget")
        assert note is not None
        assert "NOT our reviewed registry" in note
        assert rows[0]["from"] == mediacloud.PROVENANCE

    def test_empty_result_still_carries_the_caveat(
        self, configured: None, store: JsonlQueryStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A zero count from an index that may not cover the outlet is the most
        misreadable result of all, so the caveat matters most here."""
        monkeypatch.setattr(mediacloud, "search_stories", lambda *a, **k: [])
        monkeypatch.setattr(mediacloud, "count_stories", lambda *a, **k: 0)

        rows, note = fetches.search_maine_news(store, "nothing matches this")
        assert rows == []
        assert note is not None
        assert "not evidence of low coverage" in note


class TestHomonymRefusal:
    def test_refuses_to_count_a_nonlocal_homonym(
        self, configured: None, store: JsonlQueryStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Maine has towns called China, Mexico, Norway, Paris and Belfast. A
        keyword count cannot separate the town from the country, and reporting
        the total as local coverage would be a fabricated finding."""
        called = False

        def should_not_run(*a: Any, **k: Any) -> int:
            nonlocal called
            called = True
            return 999

        monkeypatch.setattr(mediacloud, "count_stories", should_not_run)

        rows, note = fetches.town_mention_counts(store, "China")
        assert rows == []
        assert note is not None
        assert "confidently wrong" in note
        assert called is False, "must not spend a request on a name it cannot measure"

    def test_counts_an_unambiguous_town(
        self, configured: None, store: JsonlQueryStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(mediacloud, "count_stories", lambda *a, **k: 47)

        rows, note = fetches.town_mention_counts(store, "Eastport")
        assert rows[0]["stories_mentioning"] == 47
        assert rows[0]["from"] == mediacloud.PROVENANCE
        assert note is not None and "Media Cloud" in note


class TestFailureHandling:
    def test_unconfigured_fetch_explains_how_to_fix_it(
        self, store: JsonlQueryStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("src.utils.config.settings.mediacloud_api_key", "")
        rows, note = fetches.search_maine_news(store, "budget")
        assert rows == []
        assert note is not None and "MNEM_MEDIACLOUD_API_KEY" in note

    def test_rate_limit_is_reported_as_a_wait_not_a_failure(
        self, configured: None, store: JsonlQueryStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Two requests per minute is easy to hit in conversation. The user
        needs to know to wait, not that something broke."""

        def rate_limited(*a: Any, **k: Any) -> None:
            raise mediacloud.MediaCloudError("429 Too Many Requests")

        monkeypatch.setattr(mediacloud, "search_stories", rate_limited)

        rows, note = fetches.search_maine_news(store, "budget")
        assert rows == []
        assert note is not None and "two requests per minute" in note

    def test_other_errors_surface_their_reason(
        self, configured: None, store: JsonlQueryStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken(*a: Any, **k: Any) -> None:
            raise mediacloud.MediaCloudError("archive unreachable")

        monkeypatch.setattr(mediacloud, "search_stories", broken)
        rows, note = fetches.search_maine_news(store, "budget")
        assert rows == []
        assert note is not None and "unreachable" in note


class TestWindowListingRetries:
    """The daily run lists a whole day at once; one slow reply must not end it."""

    def _api(self, failures: list[Exception]) -> Any:
        class FakeApi:
            calls = 0

            def story_list(self, *a: Any, **k: Any) -> tuple[list[dict[str, Any]], None]:
                FakeApi.calls += 1
                if failures:
                    raise failures.pop(0)
                return [{"id": "s1"}], None

        return FakeApi()

    def test_a_timeout_is_waited_out_and_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import datetime as dt

        api = self._api([TimeoutError("Read timed out. (read timeout=60)")])
        monkeypatch.setattr(mediacloud, "_search_api", lambda: api)
        slept: list[float] = []
        monkeypatch.setattr("time.sleep", slept.append)
        stories = list(mediacloud.iter_window(dt.date(2026, 10, 22), dt.date(2026, 10, 22)))
        assert stories == [{"id": "s1"}]
        assert type(api).calls == 2 and slept == [mediacloud.RATE_LIMIT_BACKOFF_S[0]]

    def test_a_real_error_still_fails_at_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import datetime as dt

        api = self._api([ValueError("403 Forbidden: key lacks access")])
        monkeypatch.setattr(mediacloud, "_search_api", lambda: api)
        monkeypatch.setattr("time.sleep", lambda s: None)
        with pytest.raises(mediacloud.MediaCloudError, match="403"):
            list(mediacloud.iter_window(dt.date(2026, 10, 22), dt.date(2026, 10, 22)))
        assert type(api).calls == 1


class TestMaineScoping:
    def test_queries_are_scoped_to_the_maine_collection(self) -> None:
        """A national paper mentioning a Maine town is not evidence the town has
        local news, so nothing outside Maine's own outlets may enter a result."""
        assert mediacloud._collection() == mediacloud.DEFAULT_MAINE_COLLECTION

    def test_collection_is_configurable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("src.utils.config.settings.mediacloud_collection_id", 12345)
        assert mediacloud._collection() == 12345
