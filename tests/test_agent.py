"""Dedupe, repository behaviour, routing, and graph construction.

No test here calls the Anthropic API. The nodes that would are exercised
through routing functions and injected fakes, so the suite runs offline and
costs nothing.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.agent.graph import build_graph
from src.agent.memory import DedupeIndex, candidate_identity, normalize_name
from src.agent.nodes import route_after_dedupe, route_after_enrich
from src.agent.repository import JsonlRepository
from src.agent.schemas import ReviewDecision
from src.agent.state import initial_state
from src.models.llm_client import (
    BudgetExceededError,
    UsageTracker,
    estimate_cost_usd,
    pricing_for,
)
from src.vocab import RunStatus, RunType


class TestNormalizeName:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("The Ellsworth American", "ellsworth american"),
            ("Ellsworth American, Inc.", "ellsworth american"),
            ("Ellsworth American Newspaper", "ellsworth american"),
            ("THE  Ellsworth   American   Media Group", "ellsworth american"),
            ("Bangor Daily News", "bangor daily"),
        ],
    )
    def test_reduces_to_comparable_core(self, raw: str, expected: str) -> None:
        assert normalize_name(raw) == expected


class TestDedupeIndex:
    def test_exact_domain_match(self, make_candidate) -> None:
        index = DedupeIndex()
        fresh, dupes = index.filter_new(
            [
                make_candidate("The Ellsworth American", "https://www.ellsworthamerican.com"),
                make_candidate("Ellsworth American", "https://ellsworthamerican.com/subscribe"),
            ]
        )
        assert len(fresh) == 1
        assert dupes[0][1] == "ellsworthamerican.com"

    def test_fuzzy_name_match_across_different_domains(self, make_candidate) -> None:
        """Catches the same outlet found under a mirror or aggregator URL."""
        index = DedupeIndex()
        fresh, dupes = index.filter_new(
            [
                make_candidate("The Ellsworth American", "https://ellsworthamerican.com"),
                make_candidate("Ellsworth American Newspaper", "https://mirror.test"),
            ]
        )
        assert len(fresh) == 1
        assert len(dupes) == 1

    def test_short_names_do_not_collide(self, make_candidate) -> None:
        """ "wabi" and "wcsh" must stay distinct; short forms are not distinctive."""
        index = DedupeIndex()
        fresh, dupes = index.filter_new(
            [
                make_candidate("WABI", "https://wabi.test"),
                make_candidate("WCSH", "https://wcsh.test"),
            ]
        )
        assert len(fresh) == 2
        assert dupes == []

    def test_seeded_registry_keys_are_excluded(self, make_candidate) -> None:
        index = DedupeIndex({"bangordailynews.com"})
        fresh, dupes = index.filter_new(
            [make_candidate("Bangor Daily News", "https://bangordailynews.com")]
        )
        assert fresh == []
        assert len(dupes) == 1

    def test_keys_property_exposes_state(self, make_candidate) -> None:
        index = DedupeIndex()
        index.filter_new([make_candidate("Quoddy Tides", "https://quoddytides.test")])
        assert "quoddytides.test" in index.keys

    def test_candidate_identity_matches_model(self, make_candidate) -> None:
        candidate = make_candidate("Cape POD", "https://facebook.com/groups/capepod")
        assert candidate_identity("Cape POD", "https://facebook.com/groups/capepod") == (
            candidate.dedupe_key
        )


class TestInMemoryRepository:
    def test_staging_is_idempotent(self, memory_repo, make_candidate) -> None:
        run_id = memory_repo.start_run(RunType.DISCOVERY, "test-model", {})
        candidates = [make_candidate("Quoddy Tides", "https://quoddytides.test")]
        assert memory_repo.stage_candidates(run_id, candidates) == 1
        assert memory_repo.stage_candidates(run_id, candidates) == 0

    def test_approved_candidate_joins_the_registry(self, memory_repo, make_candidate) -> None:
        """So the next run does not rediscover what a human already accepted."""
        run_id = memory_repo.start_run(RunType.DISCOVERY, "test-model", {})
        memory_repo.stage_candidates(
            run_id, [make_candidate("Quoddy Tides", "https://quoddytides.test")]
        )
        memory_repo.record_review(
            ReviewDecision(dedupe_key="quoddytides.test", approved=True, reviewer="tester")
        )
        assert "quoddytides.test" in memory_repo.known_dedupe_keys()
        assert memory_repo.pending_candidates() == []

    def test_rejected_candidate_leaves_review_queue(self, memory_repo, make_candidate) -> None:
        run_id = memory_repo.start_run(RunType.DISCOVERY, "test-model", {})
        memory_repo.stage_candidates(run_id, [make_candidate("Dead Blog", "https://dead.test")])
        memory_repo.record_review(
            ReviewDecision(dedupe_key="dead.test", approved=False, reviewer="tester")
        )
        assert memory_repo.pending_candidates() == []

    def test_enrichment_attaches_to_staged_candidate(
        self, memory_repo, make_candidate, make_enriched
    ) -> None:
        run_id = memory_repo.start_run(RunType.DISCOVERY, "test-model", {})
        memory_repo.stage_candidates(run_id, [make_candidate("Quoddy Tides", "https://q.test")])
        memory_repo.attach_enrichment("q.test", make_enriched("Quoddy Tides"))
        assert memory_repo.pending_candidates()[0].enriched is not None

    def test_run_records_cost(self, memory_repo) -> None:
        run_id = memory_repo.start_run(RunType.DISCOVERY, "claude-opus-5", {"scope": "x"})
        memory_repo.finish_run(run_id, RunStatus.SUCCEEDED, cost_usd=1.2345, candidates_found=7)
        record = memory_repo.get_run(run_id)
        assert record is not None
        assert record.status is RunStatus.SUCCEEDED
        assert record.cost_usd == pytest.approx(1.2345)
        assert record.finished_at is not None


class TestJsonlRepository:
    def test_state_survives_a_restart(self, tmp_path: Path, make_candidate) -> None:
        """A review interrupt can outlive the process, so state must persist."""
        path = tmp_path / "state.jsonl"
        first = JsonlRepository(path)
        run_id = first.start_run(RunType.DISCOVERY, "test-model", {"scope": "Hancock"})
        first.stage_candidates(run_id, [make_candidate("Quoddy Tides", "https://quoddytides.test")])

        reopened = JsonlRepository(path)
        assert "quoddytides.test" in {c.dedupe_key for c in reopened.pending_candidates()}
        assert reopened.get_run(run_id) is not None

    def test_review_decision_persists(self, tmp_path: Path, make_candidate) -> None:
        path = tmp_path / "state.jsonl"
        repo = JsonlRepository(path)
        run_id = repo.start_run(RunType.DISCOVERY, "test-model", {})
        repo.stage_candidates(run_id, [make_candidate("Quoddy Tides", "https://q.test")])
        repo.record_review(
            ReviewDecision(dedupe_key="q.test", approved=True, reviewer="tester", note="ok")
        )

        reopened = JsonlRepository(path)
        assert "q.test" in reopened.known_dedupe_keys()
        assert reopened.pending_candidates() == []

    def test_truncated_final_line_does_not_prevent_startup(self, tmp_path: Path) -> None:
        """A hard kill mid-write must not brick the store."""
        path = tmp_path / "state.jsonl"
        path.write_text(
            '{"kind": "run", "run_id": "a", "run_type": "discovery", '
            '"status": "running", "model": "m", "parameters": {}, '
            '"started_at": "2026-01-01T00:00:00+00:00"}\n{"kind": "cand',
            encoding="utf-8",
        )
        repo = JsonlRepository(path)
        assert repo.get_run("a") is not None


class TestRouting:
    def test_fans_out_one_branch_per_fresh_candidate(self, make_candidate) -> None:
        state = initial_state(scope="Hancock County")
        state["run_id"] = "run-1"
        state["fresh"] = [
            make_candidate("Alpha Weekly", "https://a.test"),
            make_candidate("Beta Weekly", "https://b.test"),
        ]
        sends = route_after_dedupe(state)
        assert isinstance(sends, list)
        assert [send.node for send in sends] == ["enrich_one", "enrich_one"]

    def test_skips_enrichment_when_nothing_new(self) -> None:
        state = initial_state(scope="Hancock County")
        state["fresh"] = []
        assert route_after_dedupe(state) == "sweep_gate"

    def test_sweeps_again_when_scope_not_exhausted(self, make_candidate) -> None:
        state = initial_state(scope="x", max_sweeps=3)
        state.update(
            sweeps=1, exhausted=False, fresh=[make_candidate("Alpha Weekly", "https://a.test")]
        )
        assert route_after_enrich(state) == "discover"

    def test_stops_when_model_reports_exhausted(self, make_candidate) -> None:
        state = initial_state(scope="x", max_sweeps=3)
        state.update(
            sweeps=1, exhausted=True, fresh=[make_candidate("Alpha Weekly", "https://a.test")]
        )
        assert route_after_enrich(state) == "review"

    def test_stops_at_sweep_limit(self, make_candidate) -> None:
        state = initial_state(scope="x", max_sweeps=2)
        state.update(
            sweeps=2, exhausted=False, fresh=[make_candidate("Alpha Weekly", "https://a.test")]
        )
        assert route_after_enrich(state) == "review"

    def test_stops_when_a_sweep_finds_nothing_new(self) -> None:
        """Without this, a saturated scope loops until the budget is gone."""
        state = initial_state(scope="x", max_sweeps=5)
        state.update(sweeps=1, exhausted=False, fresh=[])
        assert route_after_enrich(state) == "review"

    def test_budget_abort_short_circuits_to_review(self, make_candidate) -> None:
        state = initial_state(scope="x", max_sweeps=5)
        state.update(
            sweeps=1,
            exhausted=False,
            fresh=[make_candidate("Alpha Weekly", "https://a.test")],
            status=RunStatus.ABORTED_BUDGET.value,
        )
        assert route_after_enrich(state) == "review"


class TestUsageTracker:
    def test_opus_pricing_is_five_and_twentyfive(self) -> None:
        price = pricing_for("claude-opus-5")
        assert (price.input_per_mtok, price.output_per_mtok) == (5.00, 25.00)

    def test_unknown_model_uses_most_expensive_tier(self) -> None:
        """Over-estimating stops a run early; under-estimating overspends."""
        assert pricing_for("claude-not-a-real-model").output_per_mtok == 50.00

    def test_cost_arithmetic(self) -> None:
        cost = estimate_cost_usd("claude-opus-5", input_tokens=1_000_000, output_tokens=1_000_000)
        assert cost == pytest.approx(30.00)

    def test_cache_reads_are_discounted(self) -> None:
        full = estimate_cost_usd("claude-opus-5", input_tokens=1_000_000)
        cached = estimate_cost_usd("claude-opus-5", cache_read_tokens=1_000_000)
        assert cached == pytest.approx(full * 0.1)

    def test_budget_guard_trips_at_the_ceiling(self) -> None:
        tracker = UsageTracker(ceiling_usd=0.10)
        tracker.check_budget()
        tracker.cost_usd = 0.10
        with pytest.raises(BudgetExceededError, match="ceiling"):
            tracker.check_budget()

    def test_records_usage_from_a_message(self) -> None:
        from langchain_core.messages import AIMessage

        message = AIMessage(
            content="ok",
            usage_metadata={
                "input_tokens": 1000,
                "output_tokens": 500,
                "total_tokens": 1500,
                "input_token_details": {"cache_read": 800},
            },
            response_metadata={"model_name": "claude-opus-5"},
        )
        tracker = UsageTracker(ceiling_usd=100.0)
        tracker.record(message)
        # Cached tokens must not be billed at the full input rate.
        assert tracker.input_tokens == 200
        assert tracker.cache_read_tokens == 800
        assert tracker.output_tokens == 500
        assert tracker.calls == 1


class TestGraph:
    def test_compiles_with_expected_nodes(self, memory_repo) -> None:
        graph = build_graph(memory_repo)
        nodes = {n for n in graph.get_graph().nodes if not n.startswith("__")}
        assert nodes == {
            "plan",
            "discover",
            "dedupe",
            "enrich_one",
            "sweep_gate",
            "review",
            "finalize",
        }

    def test_initial_state_populates_every_accumulator(self) -> None:
        """Unset reducer channels are a subtle source of None-vs-list bugs."""
        state = initial_state(scope="Knox County")
        for channel in (
            "discovered",
            "sweep_candidates",
            "fresh",
            "enriched",
            "enrichment_failures",
            "review_decisions",
            "unavailable",
        ):
            assert state[channel] == [], channel
