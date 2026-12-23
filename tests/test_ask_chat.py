"""The Ask conversation: its memory, its answer cache, its progress words, and
the prompt caching under them.

No test here calls the Anthropic API. The prompt-caching tests read the request
the client would send, built offline.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from src.agent import executor
from src.models.llm_client import UsageTracker
from src.query import memory, progress
from src.query.answer_cache import AnswerCache, cacheable, normalize_question
from src.query.schemas import Answer, FetchRecord, HistoryTurn, MapSpec, SurveyNote


def _turns(*pairs: tuple[str, str, dict[str, Any] | None]) -> list[HistoryTurn]:
    turns: list[HistoryTurn] = []
    for question, answer, fetch in pairs:
        turns.append(HistoryTurn(role="user", content=question))
        fetches = [fetch] if fetch else []
        turns.append(
            HistoryTurn.model_validate({"role": "assistant", "content": answer, "fetches": fetches})
        )
    return turns


def _answer(fetch: str = "news_stories") -> Answer:
    return Answer(
        text="Machias had four stories.",
        fetches=[FetchRecord(fetch=fetch, arguments={"place": "Machias"}, row_count=4)],
        survey_note=SurveyNote(
            completeness="partial",
            scopes_surveyed=[],
            last_surveyed_at=datetime.now(UTC),
            outlets_in_registry=0,
            pending_review=0,
            caveat="From the news window.",
        ),
        map_spec=MapSpec.none("No map."),
    )


class TestMemory:
    def test_earlier_exchanges_become_alternating_turns_with_their_fetches(self) -> None:
        history = _turns(
            (
                "What was the news in Machias?",
                "Four stories.",
                {"fetch": "news_stories", "arguments": {"place": "Machias"}},
            )
        )
        messages = memory.conversation_messages(history)

        assert [type(m) for m in messages] == [HumanMessage, AIMessage]
        assert messages[0].content == "What was the news in Machias?"
        assert "Four stories." in messages[1].text
        # The follow-up can see which place the last answer looked at.
        assert 'news_stories {"place": "Machias"}' in messages[1].text

    def test_a_failed_answer_drops_its_question_too(self) -> None:
        """An unanswered question would read as one still waiting."""
        history = [
            HistoryTurn(role="user", content="What was the news in Machias?"),
            HistoryTurn(role="assistant", content=""),
            HistoryTurn(role="user", content="Which towns had no story?"),
            HistoryTurn(role="assistant", content="Twelve towns."),
        ]
        pairs = memory.exchanges(history)
        assert [(q.content, a.content) for q, a in pairs] == [
            ("Which towns had no story?", "Twelve towns.")
        ]

    def test_keeps_only_the_most_recent_exchanges(self) -> None:
        history = _turns(*[(f"q{i}", f"a{i}", None) for i in range(10)])
        pairs = memory.exchanges(history)
        assert len(pairs) == memory.MEMORY_EXCHANGES
        assert pairs[-1][0].content == "q9"

    def test_rendering_is_stable_and_append_only(self) -> None:
        """What lets a follow-up read the earlier conversation from the cache:
        the earlier turns render the same bytes when one more is added."""
        first = _turns(("q1", "a1", {"fetch": "f", "arguments": {"b": 1, "a": 2}}))
        second = [*first, *_turns(("q2", "a2", None))]

        once = memory.conversation_messages(first)
        again = memory.conversation_messages(second)[: len(once)]
        assert [m.content for m in once] == [m.content for m in again]
        # Argument order does not change the bytes.
        reordered = _turns(("q1", "a1", {"fetch": "f", "arguments": {"a": 2, "b": 1}}))
        assert memory.fingerprint(first) == memory.fingerprint(reordered)

    def test_accepts_the_old_plain_shape(self) -> None:
        turns = memory.normalize([{"role": "user", "content": "q"}])
        assert turns == [HistoryTurn(role="user", content="q")]

    def test_long_answers_are_clipped(self) -> None:
        history = _turns(("q", "word " * 1000, None))
        assert len(memory.conversation_messages(history)[1].text) < memory.ASSISTANT_CHARS + 10


class TestAnswerCache:
    def test_question_matching_ignores_case_spacing_and_trailing_marks(self) -> None:
        assert normalize_question("What was the news in  Machias?") == normalize_question(
            "what was the news in machias"
        )
        assert normalize_question("Machias\u2019s news") == normalize_question("machias's news")

    def test_a_repeat_question_is_served_from_the_cache(self) -> None:
        cache = AnswerCache(max_entries=4, ttl_s=60)
        key = cache.key("What was the news in Machias?", [], version="v1")
        assert cache.get(key) is None
        assert cache.put(key, _answer())
        assert cache.key("what was the news in machias", [], version="v1") == key
        cached = cache.get(key)
        assert cached is not None and cached.text == "Machias had four stories."
        assert cache.hits == 1

    def test_new_data_is_a_different_key(self) -> None:
        cache = AnswerCache(max_entries=4, ttl_s=60)
        assert cache.key("q?", [], version="v1") != cache.key("q?", [], version="v2")

    def test_the_conversation_is_part_of_the_key(self) -> None:
        """'What about Lubec?' means different things after different questions."""
        a = _turns(("News in Machias?", "Four.", None))
        b = _turns(("Schools in Machias?", "Two.", None))
        assert AnswerCache.key("What about Lubec?", a, "v") != AnswerCache.key(
            "What about Lubec?", b, "v"
        )

    def test_entries_expire(self) -> None:
        cache = AnswerCache(max_entries=4, ttl_s=60)
        cache.put("k", _answer(), now=0.0)
        assert cache.get("k", now=59.0) is not None
        assert cache.get("k", now=61.0) is None
        assert len(cache) == 0

    def test_least_recently_used_is_evicted(self) -> None:
        cache = AnswerCache(max_entries=2, ttl_s=60)
        cache.put("a", _answer(), now=0)
        cache.put("b", _answer(), now=0)
        cache.get("a", now=1)
        cache.put("c", _answer(), now=2)
        assert cache.get("b", now=3) is None
        assert cache.get("a", now=3) is not None

    def test_answers_from_the_live_archive_are_not_kept(self) -> None:
        """Media Cloud's archive changes under a stored answer."""
        cache = AnswerCache(max_entries=4, ttl_s=60)
        live = _answer("search_maine_news")
        assert not cacheable(live)
        assert not cache.put("k", live)
        assert cache.get("k") is None


class TestProgress:
    @pytest.mark.parametrize(
        ("fetch", "arguments", "expected"),
        [
            ("news_stories", {"place": "Machias"}, "Finding stories about Machias"),
            (
                "news_stories",
                {"place": "Machias", "topic": "education"},
                "Finding stories about Machias on ",
            ),
            (
                "news_compare_places",
                {"regions": [{"places": ["Bangor"]}, {"places": ["Lewiston"]}]},
                "Comparing Bangor and Lewiston",
            ),
            (
                "news_compare_places",
                {
                    "regions": [
                        {"name": "Midcoast", "places": ["Knox County"]},
                        {"places": ["Maine"]},
                    ]
                },
                "Comparing Midcoast and Maine",
            ),
            ("news_place_ranking", {"order": "none"}, "Ranking towns with no story"),
            ("coverage_for_town", {"municipality": "Lubec"}, "Finding outlets that cover Lubec"),
            ("not_a_fetch", {}, "Looking something up"),
        ],
    )
    def test_labels_say_what_ran(
        self, fetch: str, arguments: dict[str, Any], expected: str
    ) -> None:
        assert progress.step_label(fetch, arguments).startswith(expected)


class _RecordingModel(BaseChatModel):
    """Answers at once and keeps what each call was sent."""

    calls: list[tuple[list[BaseMessage], dict[str, Any]]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "recording"

    def _generate(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> ChatResult:
        self.calls.append((list(messages), dict(kwargs)))
        reply = AIMessage(content="done", response_metadata={"stop_reason": "end_turn"})
        return ChatResult(generations=[ChatGeneration(message=reply)])


class TestPromptCaching:
    @pytest.mark.asyncio
    async def test_gather_marks_the_system_prompt_and_each_call(self) -> None:
        model = _RecordingModel(calls=[])
        history = memory.conversation_messages(_turns(("q1", "a1", None)))

        messages = await executor.gather(
            model,
            tools=[],
            system="SYSTEM",
            task="q2",
            tracker=UsageTracker(),
            history=history,
            cache_prompt=True,
        )

        sent, kwargs = model.calls[0]
        assert kwargs["cache_control"] == {"type": "ephemeral"}
        system = sent[0]
        assert isinstance(system, SystemMessage)
        assert system.content == [
            {"type": "text", "text": "SYSTEM", "cache_control": {"type": "ephemeral"}}
        ]
        # The earlier conversation sits between the system prompt and the question.
        assert [m.content for m in sent[1:]] == ["q1", "a1", "q2"]
        assert messages[-1].content == "done"

    @pytest.mark.asyncio
    async def test_off_by_default(self) -> None:
        model = _RecordingModel(calls=[])
        await executor.gather(model, tools=[], system="S", task="q", tracker=UsageTracker())
        sent, kwargs = model.calls[0]
        assert "cache_control" not in kwargs
        assert sent[0].content == "S"

    def test_the_marks_reach_the_request_claude_receives(self) -> None:
        """Pins the langchain-anthropic behaviour the caching relies on: a bound
        ``cache_control`` becomes the request's top-level automatic breakpoint,
        and the system block keeps its own. A library upgrade that dropped
        either would silently bring back full-price input."""
        from langchain_anthropic import ChatAnthropic

        model = ChatAnthropic(model="claude-opus-5-5", api_key="test", max_tokens=100)  # type: ignore[call-arg]
        payload = model._get_request_payload(
            [executor._system_message("SYSTEM", True), HumanMessage("q")],
            cache_control=executor.EPHEMERAL,
        )
        assert payload["cache_control"] == {"type": "ephemeral"}
        assert payload["system"][0]["cache_control"] == {"type": "ephemeral"}


class TestMaineGeography:
    """Reads the committed deploy snapshot, the same files the live site uses."""

    @pytest.fixture
    def geo(self) -> Any:
        from pathlib import Path

        from src.geo import GeoStore

        return GeoStore(Path(__file__).resolve().parents[1] / "deploy" / "snapshot" / "geo")

    def test_maine_has_sixteen_counties(self, geo: Any) -> None:
        from src.query.geo_fetches import maine_places

        rows, note = maine_places(geo=geo)
        assert len(rows) == 16
        assert note and note.startswith("Maine has 16 counties and 529 county subdivisions")
        assert "1 gore)" in note  # one, not "1 gores"

    def test_one_town_names_its_county_and_districts(self, geo: Any) -> None:
        from src.query.geo_fetches import maine_places

        rows, _ = maine_places(place="Machias", geo=geo)
        assert rows[0]["county"] == "Washington County"
        assert rows[0]["population"] > 0
        assert rows[0]["house_districts"].startswith("House District")

    def test_a_county_lists_its_places(self, geo: Any) -> None:
        from src.query.geo_fetches import maine_places

        rows, note = maine_places(county="Washington", kind="plantations", geo=geo)
        assert rows and all(row["kind"] == "plantation" for row in rows)
        assert note and note.startswith("Washington County has")

    def test_the_largest_cities_come_first(self, geo: Any) -> None:
        from src.query.geo_fetches import maine_places

        rows, _ = maine_places(unit="places", kind="cities", limit=3, geo=geo)
        populations = [row["population"] for row in rows]
        assert populations == sorted(populations, reverse=True)
        assert rows[0]["place"] == "Portland"

    def test_an_unknown_place_says_so(self, geo: Any) -> None:
        from src.query.geo_fetches import maine_places

        rows, note = maine_places(place="Atlantis", geo=geo)
        assert rows == [] and note

    @pytest.mark.parametrize(
        ("said", "kind"),
        [
            ("cities", "city"),
            ("townships", "township"),
            ("Unorganized territories", "unorganized"),
            ("town", "town"),
            ("tribal reservations", "reservation"),
            ("villages", None),
        ],
    )
    def test_kinds_are_read_as_people_say_them(self, said: str, kind: str | None) -> None:
        from src.query.geo_fetches import resolve_kind

        assert resolve_kind(said) == kind

    def test_the_agent_offers_it_and_its_note_is_not_about_coverage(self) -> None:
        from src.query.agent import QueryAgent

        agent = QueryAgent.__new__(QueryAgent)
        agent.store = None  # type: ignore[assignment]
        assert "maine_places" in {tool.name for tool in agent._build_tools([])}
        assert progress.step_label("maine_places", {}) == "Looking up Maine's counties"

    def test_a_geography_answer_carries_its_own_note(self, tmp_path: Any) -> None:
        """Not the registry's "nothing surveyed", which says nothing about counties."""
        from src.query.agent import QueryAgent
        from src.query.store import JsonlQueryStore

        agent = QueryAgent.__new__(QueryAgent)
        agent.store = JsonlQueryStore(tmp_path / "state.jsonl")
        note = agent._survey_note([FetchRecord(fetch="maine_places", row_count=16)])
        assert note.completeness == "scoped"
        assert "not their news coverage" in note.caveat


class TestGeneralKnowledge:
    def _agent(self, tmp_path: Any) -> Any:
        from src.query.agent import QueryAgent
        from src.query.store import JsonlQueryStore

        agent = QueryAgent.__new__(QueryAgent)
        agent.store = JsonlQueryStore(tmp_path / "state.jsonl")
        return agent

    def test_a_general_answer_travels_apart_from_the_data_text(self, tmp_path: Any) -> None:
        from src.query.agent import _ModelAnswer

        answer = self._agent(tmp_path)._assemble(
            _ModelAnswer(text="", general_knowledge="  Augusta is the capital of Maine. "),
            records=[],
            rows=[],
        )
        assert answer.text == ""
        assert answer.general_knowledge == "Augusta is the capital of Maine."
        assert not answer.is_grounded

    def test_no_general_knowledge_means_none_not_an_empty_tag(self, tmp_path: Any) -> None:
        from src.query.agent import _ModelAnswer

        answer = self._agent(tmp_path)._assemble(
            _ModelAnswer(text="Four stories.", general_knowledge="   "), records=[], rows=[]
        )
        assert answer.general_knowledge is None

    def test_the_model_is_told_to_keep_it_out_of_the_text(self) -> None:
        from src.query.agent import EXTRACT_INSTRUCTION, QUERY_SYSTEM, _ModelAnswer

        assert "GENERAL KNOWLEDGE, ALWAYS TAGGED" in QUERY_SYSTEM
        assert "never in the text" in EXTRACT_INSTRUCTION
        schema = _ModelAnswer.model_json_schema()["properties"]
        assert "General knowledge" in schema["general_knowledge"]["description"]
