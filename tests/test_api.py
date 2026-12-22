"""The HTTP layer.

These tests pin the two behaviours that matter at the transport boundary: that
missing geography fails with a remedy rather than a stack trace, and that the
survey note survives serialization. The note is the whole reason this project's
answers can be trusted, and it would be easy to lose it in a response model
without any test noticing.

No test here makes a model call. ``/ask`` is exercised against a stubbed agent.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from src.api.main import create_app
from src.query.schemas import Answer, FetchRecord, MapSpec, SurveyNote


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture
def grounded_answer() -> Answer:
    return Answer(
        text="Two outlets cover Machias.",
        fetches=[
            FetchRecord(
                fetch="coverage_for_town", arguments={"municipality": "Machias"}, row_count=2
            )
        ],
        rows=[{"outlet": "The Quoddy Tides"}, {"outlet": "Machias Valley News"}],
        survey_note=SurveyNote(
            completeness="partial",
            scopes_surveyed=["Washington County, Maine"],
            last_surveyed_at=datetime.now(UTC),
            outlets_in_registry=2,
            pending_review=0,
            caveat="Collection so far covers: Washington County, Maine.",
        ),
        map_spec=MapSpec.none("No map was produced for this answer."),
    )


class TestHealth:
    def test_reports_whether_geography_is_present(self, client: TestClient) -> None:
        body = client.get("/health").json()
        assert body["status"] == "ok"
        assert isinstance(body["geography_ingested"], bool)


class TestAsk:
    def test_survey_note_survives_serialization(
        self, client: TestClient, grounded_answer: Answer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The note is the one field that must never be dropped in transit."""

        async def fake_ask(self: Any, question: str, history: Any = None) -> Answer:
            return grounded_answer

        monkeypatch.setattr("src.query.agent.QueryAgent.ask", fake_ask)
        monkeypatch.setattr("src.query.agent.QueryAgent.__init__", lambda self: None)

        response = client.post("/ask", json={"question": "Who covers Machias?"})
        assert response.status_code == 200

        body = response.json()
        assert body["survey_note"]["completeness"] == "partial"
        assert body["survey_note"]["caveat"]
        assert body["survey_note"]["scopes_surveyed"] == ["Washington County, Maine"]
        assert body["map_spec"]["status"] == "unavailable"
        assert body["map_spec"]["reason"]

    def test_rejects_an_empty_question(self, client: TestClient) -> None:
        assert client.post("/ask", json={"question": "hi"}).status_code == 422

    def test_rejects_unknown_fields(self, client: TestClient) -> None:
        """AskRequest forbids extras, so a typo'd field fails loudly."""
        response = client.post("/ask", json={"question": "Who covers Machias?", "scope": "oops"})
        assert response.status_code == 422

    def test_missing_credentials_are_503_with_cors_headers_intact(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Agent construction reads the Anthropic key and raises if unset.

        It has to be caught inside the handler: an exception escaping a route
        bypasses the CORS middleware, so the browser reports a CORS failure and
        the real cause never reaches the console. Stubbing __init__ in the other
        tests hid this, and only running the app surfaced it.
        """
        monkeypatch.setattr("src.utils.config.settings.anthropic_api_key", "")

        response = client.post(
            "/ask",
            json={"question": "Who covers Machias?"},
            headers={"Origin": "http://localhost:5173"},
        )
        assert response.status_code == 503
        assert "ANTHROPIC_API_KEY" in response.json()["detail"]
        assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"

    def test_budget_exhaustion_is_429_not_500(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The request was well-formed and the service is healthy; it has only
        spent its allowance. A 500 would send the interface the wrong message."""
        from src.models.llm_client import BudgetExceededError

        async def broke(self: Any, question: str, history: Any = None) -> Answer:
            raise BudgetExceededError(5.0, 5.0)

        monkeypatch.setattr("src.query.agent.QueryAgent.ask", broke)
        monkeypatch.setattr("src.query.agent.QueryAgent.__init__", lambda self: None)

        response = client.post("/ask", json={"question": "Who covers Machias?"})
        assert response.status_code == 429
        assert "ceiling" in response.json()["detail"].lower()


def _events(body: str) -> list[tuple[str, Any]]:
    """Server-sent events as (name, data) pairs, keep-alive comments skipped."""
    import json

    events = []
    for block in body.strip().split("\n\n"):
        lines = [line for line in block.splitlines() if not line.startswith(":")]
        if not lines:
            continue
        name = next(line[7:] for line in lines if line.startswith("event: "))
        data = next(line[6:] for line in lines if line.startswith("data: "))
        events.append((name, json.loads(data)))
    return events


class TestAskStream:
    def test_steps_arrive_before_the_answer(
        self, client: TestClient, grounded_answer: Answer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def fake_ask(
            self: Any, question: str, history: Any = None, on_step: Any = None
        ) -> Answer:
            on_step("Finding outlets that cover Machias")
            on_step("Writing the answer")
            return grounded_answer

        monkeypatch.setattr("src.query.agent.QueryAgent.ask", fake_ask)
        monkeypatch.setattr("src.query.agent.QueryAgent.__init__", lambda self: None)

        response = client.post("/ask/stream", json={"question": "Who covers Machias?"})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")

        events = _events(response.text)
        assert events[:2] == [
            ("step", {"label": "Finding outlets that cover Machias"}),
            ("step", {"label": "Writing the answer"}),
        ]
        name, data = events[-1]
        assert name == "answer"
        assert data["cached"] is False
        # The note survives this transport too.
        assert data["answer"]["survey_note"]["caveat"]

    def test_a_failure_mid_answer_is_an_error_event(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from src.models.llm_client import BudgetExceededError

        async def broke(self: Any, question: str, history: Any = None, on_step: Any = None) -> Any:
            raise BudgetExceededError(5.0, 5.0)

        monkeypatch.setattr("src.query.agent.QueryAgent.ask", broke)
        monkeypatch.setattr("src.query.agent.QueryAgent.__init__", lambda self: None)

        events = _events(client.post("/ask/stream", json={"question": "Who covers Machias?"}).text)
        assert events[-1][0] == "error"
        assert events[-1][1]["status"] == 429

    def test_refusals_before_any_work_are_plain_http_errors(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("src.utils.config.settings.ask_enabled", False)
        response = client.post("/ask/stream", json={"question": "Who covers Machias?"})
        assert response.status_code == 503


class TestAnswerCache:
    def test_a_repeat_question_is_not_answered_twice(
        self, client: TestClient, grounded_answer: Answer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = 0

        async def fake_ask(self: Any, question: str, history: Any = None, **_: Any) -> Answer:
            nonlocal calls
            calls += 1
            return grounded_answer

        monkeypatch.setattr("src.query.agent.QueryAgent.ask", fake_ask)
        monkeypatch.setattr("src.query.agent.QueryAgent.__init__", lambda self: None)

        first = client.post("/ask", json={"question": "Who covers Machias?"})
        again = client.post("/ask", json={"question": "who covers machias"})
        streamed = _events(
            client.post("/ask/stream", json={"question": "Who covers Machias?"}).text
        )

        assert calls == 1
        assert first.headers.get("x-answer-cache") is None
        assert again.headers.get("x-answer-cache") == "hit"
        assert again.json()["text"] == first.json()["text"]
        assert streamed == [("answer", {"answer": first.json(), "cached": True})]

    def test_a_cached_answer_is_served_after_the_budget_is_spent(
        self, client: TestClient, grounded_answer: Answer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A cached answer costs nothing, so the spend limits do not apply."""
        from src.api.guard import AskRefusedError

        async def fake_ask(self: Any, question: str, history: Any = None, **_: Any) -> Answer:
            return grounded_answer

        monkeypatch.setattr("src.query.agent.QueryAgent.ask", fake_ask)
        monkeypatch.setattr("src.query.agent.QueryAgent.__init__", lambda self: None)
        assert client.post("/ask", json={"question": "Who covers Machias?"}).status_code == 200

        def refuse(_: str, now: float | None = None) -> None:
            raise AskRefusedError(429, "Today's budget is spent.")

        monkeypatch.setattr("src.api.routes.guard.check", refuse)
        assert client.post("/ask", json={"question": "Who covers Machias?"}).status_code == 200
        assert client.post("/ask", json={"question": "Who covers Lubec?"}).status_code == 429

    def test_a_follow_up_is_keyed_on_the_conversation(
        self, client: TestClient, grounded_answer: Answer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[Any] = []

        async def fake_ask(self: Any, question: str, history: Any = None, **_: Any) -> Answer:
            seen.append(history)
            return grounded_answer

        monkeypatch.setattr("src.query.agent.QueryAgent.ask", fake_ask)
        monkeypatch.setattr("src.query.agent.QueryAgent.__init__", lambda self: None)

        def ask(previous: str) -> None:
            client.post(
                "/ask",
                json={
                    "question": "What about Lubec?",
                    "history": [
                        {"role": "user", "content": previous},
                        {
                            "role": "assistant",
                            "content": "Four stories.",
                            "fetches": [{"fetch": "news_stories", "arguments": {"place": "x"}}],
                        },
                    ],
                },
            )

        ask("What was the news in Machias?")
        ask("What was the school news in Machias?")
        assert len(seen) == 2
        # The fetches travel with the history to the agent.
        assert seen[0][1].fetches[0].fetch == "news_stories"


class TestGeography:
    def test_missing_boundaries_explain_the_remedy(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """A 503 naming the command is the difference between a five-minute fix
        and an afternoon. This is the first error a new contributor hits."""
        monkeypatch.setattr("src.geo.store.DEFAULT_GEO_DIR", tmp_path / "empty")

        response = client.get("/boundaries")
        assert response.status_code == 503
        assert "geo fetch" in response.json()["detail"]

    def test_district_routes_name_their_remedy_and_keep_counties_apart(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr("src.geo.store.DEFAULT_GEO_DIR", tmp_path / "empty")
        for route in ("/districts", "/boundaries/house", "/boundaries/senate"):
            response = client.get(route)
            assert response.status_code == 503
            assert "geo districts" in response.json()["detail"]
        # The county route is declared first and is not taken for a chamber.
        assert "geo fetch" in client.get("/boundaries/county").json()["detail"]
        assert client.get("/boundaries/assembly").status_code == 422

    @pytest.mark.parametrize("geoid", ["H007", "S030", "23019", "2301904000"])
    def test_stories_accept_a_district_as_well_as_a_town_or_county(
        self, client: TestClient, geoid: str
    ) -> None:
        response = client.get("/news/stories", params={"geoid": geoid})
        assert response.status_code != 422

    @pytest.mark.parametrize("geoid", ["X007", "H07", "230190", "H0070"])
    def test_stories_refuse_an_id_that_is_none_of_those(
        self, client: TestClient, geoid: str
    ) -> None:
        assert client.get("/news/stories", params={"geoid": geoid}).status_code == 422

    @pytest.mark.parametrize("geoid", ["X007", "H07", "230190", "H0070"])
    def test_trend_takes_the_same_ids_as_stories(self, client: TestClient, geoid: str) -> None:
        assert client.get("/news/trend", params={"geoid": geoid}).status_code == 422
        # Left out, the trend is all of Maine's.
        assert client.get("/news/trend").status_code != 422

    def test_municipalities_carry_their_provenance(self, client: TestClient) -> None:
        """A published number must be traceable to a TIGER vintage, so the
        manifest travels with the rows rather than being fetched separately."""
        response = client.get("/municipalities")
        if response.status_code == 503:
            pytest.skip("boundary set not ingested in this environment")

        body = response.json()
        assert body["manifest"]["source"].startswith("https://tigerweb.geo.census.gov")
        assert len(body["municipalities"]) == body["manifest"]["municipality_count"]
        assert all(len(row["geoid"]) == 10 for row in body["municipalities"])

    @pytest.mark.parametrize(
        "route", ["/news/summary", "/news/coverage", "/news/stories", "/news/network"]
    )
    def test_a_date_range_that_runs_backwards_is_refused(
        self, client: TestClient, route: str
    ) -> None:
        params = {"start": "2026-10-12", "end": "2026-10-05", "geoid": "2301904000"}
        response = client.get(route, params=params)
        assert response.status_code == 422
        assert response.json()["detail"] == "The start date is after the end date."

    def test_a_date_that_is_not_a_date_is_refused(self, client: TestClient) -> None:
        assert client.get("/news/summary", params={"start": "10/05/2026"}).status_code == 422


class TestCORS:
    def test_dev_server_origin_is_allowed(self, client: TestClient) -> None:
        """Without this the frontend fails in a way that looks like the API
        being down, which is a genuinely expensive hour to debug."""
        response = client.post(
            "/ask",
            json={"question": "Who covers Machias?"},
            headers={"Origin": "http://localhost:5173"},
        )
        assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"

    def test_arbitrary_origins_are_not_allowed(self, client: TestClient) -> None:
        """Questions are billable, so any page must not be able to ask them."""
        response = client.options(
            "/ask",
            headers={
                "Origin": "https://not-ours.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert response.headers.get("access-control-allow-origin") is None


class TestAskGuard:
    def test_daily_budget_refuses_once_spent(self) -> None:
        from src.api.guard import AskGuard, AskRefusedError

        guard = AskGuard(daily_budget_usd=1.0, per_hour=0)
        guard.check("a")
        guard.record(1.2)
        with pytest.raises(AskRefusedError) as refused:
            guard.check("b")
        assert refused.value.status == 429

    def test_rate_limit_is_per_visitor_and_rolls_off(self) -> None:
        from src.api.guard import AskGuard, AskRefusedError

        guard = AskGuard(daily_budget_usd=None, per_hour=2)
        guard.check("a", now=0)
        guard.check("a", now=1)
        with pytest.raises(AskRefusedError):
            guard.check("a", now=2)
        guard.check("b", now=2)  # another visitor is unaffected
        guard.check("a", now=3700)  # an hour later the window has rolled

    def test_client_key_prefers_first_forwarded_hop(self) -> None:
        from src.api.guard import client_key

        assert client_key("203.0.113.9, 10.0.0.1", "10.0.0.1") == "203.0.113.9"
        assert client_key(None, "127.0.0.1") == "127.0.0.1"
