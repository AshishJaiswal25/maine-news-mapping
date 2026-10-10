"""Geotag story groups with Claude, verified by the gazetteer.

Claude reads each group's canonical copy - full text where it extracted, the
headline otherwise - and names the Maine places the story is about. It never
produces a GEOID. Every name goes through :class:`src.geo.Gazetteer`, which
refuses ambiguous and unknown names, so the map can only ever show a real
subdivision; anything the gazetteer rejects is kept in ``unresolved`` for
review rather than silently dropped.

Two ways to run, same request body:

* **Batch** (default). One Message Batch for the whole window at half the
  per-token price. Results usually arrive within the hour; the batch id is
  saved, so an interrupted wait resumes instead of resubmitting and paying
  twice.
* **Direct** (``sample``). A handful of synchronous calls to judge quality
  before committing to a full batch. These carry the server-side refusal
  fallback, which the Batch API does not accept.

The same call classifies each story by topic, so a story is read once for
both. :class:`StoryTagger` holds everything the two jobs share - estimates,
budget fitting, batches - and :class:`src.news.topics.TopicTagger` reuses it
for the topics-only backfill of stories tagged before topics existed.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from src.geo import Gazetteer
from src.geo.gazetteer import COUNTY_NAME_TO_FIPS, MAINE_COUNTIES
from src.geo.schemas import Municipality
from src.models.llm_client import pricing_for
from src.news.outlets import outlet_for
from src.news.store import NewsStore, now_iso
from src.prompts.geotag_prompts import geotag_system, geotag_user, output_schema
from src.prompts.topic_prompts import clean_topics
from src.utils.config import MAINE_STATE_FIPS, settings
from src.utils.logger import get_logger

log = get_logger(__name__)

# Adaptive thinking counts against max_tokens; the JSON itself is small.
MAX_TOKENS = 8_000
BATCH_DISCOUNT = 0.5
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# Planning figures for the pre-run estimate, per story: output (thinking plus
# JSON) at medium effort, low and high. Replaced by measured usage after a
# sample run - see ``estimate``.
OUTPUT_TOKENS_LOW = 400
OUTPUT_TOKENS_HIGH = 1_600
CHARS_PER_TOKEN = 3.8


def _client() -> Any:
    import anthropic

    if not settings.anthropic_api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set; geotagging needs it.")
    return anthropic.Anthropic(api_key=settings.anthropic_api_key)


@dataclass(frozen=True)
class PreparedRequest:
    group_id: str
    custom_id: str
    params: dict[str, Any]
    basis: str
    user_chars: int


def _county_fips(name: str | None) -> str | None:
    key = (name or "").lower().replace("county", "").strip()
    return COUNTY_NAME_TO_FIPS.get(key)


def resolve_tags(
    parsed: dict[str, Any], gazetteer: Gazetteer, group_id: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Turn the model's places into GEOID rows; return (tags, unresolved).

    A place resolves only if the gazetteer finds exactly one subdivision *and*
    that subdivision is in the county the model named. The second check is what
    makes the county field load-bearing: a model that wrote "Lincoln, Oxford"
    meant the plantation, and must not be credited to the Penobscot town.
    """
    tags: dict[str, dict[str, Any]] = {}
    unresolved: list[dict[str, Any]] = []

    def keep(geoid: str, role: str, name: str, evidence: str) -> None:
        current = tags.get(geoid)
        if current is None or (current["role"] == "mentioned" and role == "primary"):
            tags[geoid] = {
                "group_id": group_id,
                "geoid": geoid,
                "role": role,
                "name": name,
                "evidence": evidence[:300],
            }

    for place in parsed.get("places", []):
        name, county = place.get("name", ""), place.get("county", "")
        fips = _county_fips(county)
        match = gazetteer.resolve(name, county_fips=fips)
        municipality = gazetteer.get(match.geoid) if match.geoid else None
        if municipality is None:
            unresolved.append({"name": name, "county": county, "why": match.outcome})
            continue
        if fips and municipality.county_fips != fips:
            unresolved.append({"name": name, "county": county, "why": "county_mismatch"})
            continue
        keep(municipality.geoid, place["role"], name, place.get("evidence", ""))

    for entry in parsed.get("counties", []):
        fips = _county_fips(entry.get("county"))
        if fips is None:
            unresolved.append({"name": entry.get("county", ""), "why": "unknown_county"})
            continue
        keep(
            f"{MAINE_STATE_FIPS}{fips}",
            entry["role"],
            f"{MAINE_COUNTIES[fips]} County",
            entry.get("evidence", ""),
        )

    return list(tags.values()), unresolved


def _cost(usage: Any, model: str, *, batch: bool) -> tuple[float, int, int, int]:
    price = pricing_for(model)
    input_tokens = getattr(usage, "input_tokens", 0) or 0
    output_tokens = getattr(usage, "output_tokens", 0) or 0
    cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
    cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
    # Writes are priced by TTL: 1.25x for five minutes, 2x for an hour. The
    # usage breakdown says which; without it, every write here is the 1-hour
    # kind, because that is the only TTL these requests ask for.
    creation = getattr(usage, "cache_creation", None)
    write_5m = getattr(creation, "ephemeral_5m_input_tokens", None) if creation else None
    write_1h = getattr(creation, "ephemeral_1h_input_tokens", None) if creation else None
    if write_5m is None and write_1h is None:
        write_5m, write_1h = 0, cache_write
    cost = (
        input_tokens * price.input_per_mtok
        + output_tokens * price.output_per_mtok
        + cache_read * price.cache_read_per_mtok
        + (write_5m or 0) * price.cache_write_per_mtok
        + (write_1h or 0) * price.cache_write_1h_per_mtok
    ) / 1_000_000
    if batch:
        cost *= BATCH_DISCOUNT
    return cost, input_tokens + cache_write, output_tokens, cache_read


class StoryTagger:
    """One structured-output call per story group, run direct or as a batch.

    Subclasses say which groups need the call, what the system prompt and
    schema are, and how to save an answer. ``kind`` prefixes every meta key,
    so a geotag batch and a topics batch can be pending at once without
    overwriting each other's state.
    """

    kind = "geotag"

    def __init__(self, store: NewsStore, system_text: str) -> None:
        self.store = store
        self.model = settings.news_geotag_model
        self.system_text = system_text

    def _key(self, name: str) -> str:
        return f"{self.kind}_{name}"

    # --- what subclasses provide -------------------------------------------------

    def _schema(self) -> dict[str, Any]:
        raise NotImplementedError

    def _pending_groups(self) -> set[str]:
        raise NotImplementedError

    def _save_answer(self, base: dict[str, Any], parsed: dict[str, Any]) -> None:
        raise NotImplementedError

    def _save_failure(self, base: dict[str, Any], status: str, raw: str | None) -> None:
        raise NotImplementedError

    def _runs(self) -> dict[str, dict[str, Any]]:
        raise NotImplementedError

    # --- request building ------------------------------------------------------

    def _params(self, user: str) -> dict[str, Any]:
        return {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "system": [
                {
                    "type": "text",
                    "text": self.system_text,
                    # An hour, because a batch can take that long to work
                    # through a window and every request shares this prefix.
                    "cache_control": {"type": "ephemeral", "ttl": "1h"},
                }
            ],
            "messages": [{"role": "user", "content": user}],
            "thinking": {"type": "adaptive"},
            "output_config": {
                "effort": settings.news_geotag_effort.value,
                "format": {"type": "json_schema", "schema": self._schema()},
            },
        }

    def prepare(self, limit: int | None = None) -> list[PreparedRequest]:
        pending = self._pending_groups()
        texts = self.store.texts()
        prepared: list[PreparedRequest] = []
        for group in self.store.groups():
            if group["group_id"] not in pending:
                continue
            story = group["canonical"]
            text_row = texts.get(story["id"], {})
            text = text_row.get("text") if text_row.get("status") == "ok" else None
            outlet = outlet_for(story["domain"])
            user, basis = geotag_user(
                title=story["title"],
                outlet=story["domain"],
                outlet_home=outlet.home_town if outlet else None,
                published_at=story["published_at"],
                text=text,
            )
            prepared.append(
                PreparedRequest(
                    group_id=group["group_id"],
                    custom_id=f"g{len(prepared)}",
                    params=self._params(user),
                    basis=basis,
                    user_chars=len(user),
                )
            )
            if limit is not None and len(prepared) >= limit:
                break
        return prepared

    # --- estimate ----------------------------------------------------------------

    def estimate(self, requests: list[PreparedRequest], *, batch: bool = True) -> dict[str, Any]:
        """A low/high cost range for ``requests``, before spending anything.

        System tokens are counted exactly (``count_tokens`` is free). Article
        tokens are approximated from characters. Output is the uncertain part:
        if a sample run has completed, its measured average replaces the
        planning range.
        """
        price = pricing_for(self.model)
        system_tokens = self.system_tokens()
        chars_per_token = (
            self.store.get_meta(self._key("measured_chars_per_token")) or CHARS_PER_TOKEN
        )
        user_tokens = sum(r.user_chars for r in requests) / chars_per_token
        n = len(requests)

        measured = self.store.get_meta(self._key("measured_output_tokens"))
        low_out, high_out = (
            (measured * 0.8, measured * 1.3)
            if measured
            else (OUTPUT_TOKENS_LOW, OUTPUT_TOKENS_HIGH)
        )
        discount = BATCH_DISCOUNT if batch else 1.0

        def total(output_per: float, cached: bool) -> float:
            # Best case: the prompt is written to the cache once and read by
            # every other request. Worst case: every request misses and writes
            # it again, at the 1-hour write price. Batches do not guarantee
            # cache hits, so the worst case is a real outcome, not a bound.
            system_cost = (
                system_tokens * price.cache_write_1h_per_mtok
                + (n - 1) * system_tokens * price.cache_read_per_mtok
                if cached
                else n * system_tokens * price.cache_write_1h_per_mtok
            )
            return (
                (
                    system_cost
                    + user_tokens * price.input_per_mtok
                    + n * output_per * price.output_per_mtok
                )
                / 1_000_000
                * discount
            )

        return {
            "requests": n,
            "model": self.model,
            "effort": settings.news_geotag_effort.value,
            "batch": batch,
            "system_tokens": system_tokens,
            "article_tokens_approx": int(user_tokens),
            "headline_only": sum(1 for r in requests if r.basis == "headline_only"),
            "output_basis": "measured from sample" if measured else "planning range",
            "low_usd": round(total(low_out, cached=True), 2),
            "high_usd": round(total(high_out, cached=False), 2),
        }

    def system_tokens(self) -> int:
        cached = self.store.get_meta(self._key("system_tokens"))
        if cached and cached.get("chars") == len(self.system_text):
            return int(cached["tokens"])
        result = _client().messages.count_tokens(
            model=self.model,
            system=self.system_text,
            messages=[{"role": "user", "content": "x"}],
        )
        tokens = int(result.input_tokens)
        self.store.set_meta(
            self._key("system_tokens"), {"chars": len(self.system_text), "tokens": tokens}
        )
        return tokens

    def fit_to_budget(
        self, requests: list[PreparedRequest], remaining_usd: float
    ) -> list[PreparedRequest]:
        """The largest leading slice of ``requests`` whose worst case fits the budget.

        Worst case per story is the estimate's high bound: every request
        missing the cache and writing the prompt again, output at 1.3x the
        measured mean. A cheaper measured cost from an earlier batch is not
        used: that batch's cache hits are no promise for this one, and trusting
        it once let a batch run at six times its plan.
        """
        if not requests or remaining_usd <= 0:
            return []
        per_story = self.estimate(requests, batch=True)["high_usd"] / len(requests)
        if per_story <= 0:
            return requests
        return requests[: int(remaining_usd // per_story)]

    def warm_cache(self, request: PreparedRequest) -> str:
        """Send one request on its own, so the prompt is in the cache for the batch.

        A batch's requests run in parallel and may all miss a cold cache, each
        paying to write the prompt. One synchronous request first writes it
        once; it has the same parameters as the batch's, so they share the
        cache entry. Its answer is kept like any other.
        """
        message = _client().messages.create(**request.params)
        return self._record(request, message, batch_id=None)

    def cache_hit_share(self, batch_id: str) -> float | None:
        """Share of a batch's requests that read the prompt from the cache."""
        runs = [r for r in self._runs().values() if r["batch_id"] == batch_id]
        if not runs:
            return None
        return sum(1 for r in runs if (r.get("cache_read_tokens") or 0) > 0) / len(runs)

    # --- results -------------------------------------------------------------------

    def _record(
        self,
        request: PreparedRequest,
        message: Any,
        *,
        batch_id: str | None,
    ) -> str:
        cost, input_tokens, output_tokens, cache_read = _cost(
            message.usage, self.model, batch=batch_id is not None
        )
        self.store.add_spend(cost)
        base = {
            "group_id": request.group_id,
            "model": getattr(message, "model", self.model),
            "input_basis": request.basis,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_tokens": cache_read,
            "cost_usd": cost,
            "batch_id": batch_id,
            "tagged_at": now_iso(),
        }
        if message.stop_reason == "refusal":
            self._save_failure(base, "refused", None)
            return "refused"

        text = next((b.text for b in message.content if b.type == "text"), "")
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            self._save_failure(base, "errored", text[:4000])
            return "errored"

        self._save_answer(base, parsed)
        return "ok"

    def _remember_output(self, output_tokens: list[int]) -> None:
        if output_tokens:
            self.store.set_meta(
                self._key("measured_output_tokens"), sum(output_tokens) / len(output_tokens)
            )

    # --- direct ------------------------------------------------------------------

    def run_direct(self, requests: list[PreparedRequest], *, workers: int = 4) -> dict[str, int]:
        client = _client()
        outcomes: dict[str, int] = {}
        outputs: list[int] = []
        chars = tokens = 0

        def call(request: PreparedRequest) -> tuple[PreparedRequest, Any]:
            message = client.beta.messages.create(
                **request.params, betas=[FALLBACK_BETA], fallbacks="default"
            )
            return request, message

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for request, message in pool.map(call, requests):
                outcome = self._record(request, message, batch_id=None)
                outcomes[outcome] = outcomes.get(outcome, 0) + 1
                outputs.append(message.usage.output_tokens or 0)
                # Uncached input is the per-story message alone: the system
                # prompt is a cache read or write, counted separately.
                chars += request.user_chars
                tokens += message.usage.input_tokens or 0
        self._remember_output(outputs)
        if tokens:
            self.store.set_meta(self._key("measured_chars_per_token"), chars / tokens)
        return outcomes

    # --- batch -------------------------------------------------------------------

    def submit_batch(self, requests: list[PreparedRequest]) -> str:
        from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
        from anthropic.types.messages.batch_create_params import Request

        batch = _client().messages.batches.create(
            requests=[
                Request(custom_id=r.custom_id, params=MessageCreateParamsNonStreaming(**r.params))
                for r in requests
            ]
        )
        # Enough to rebuild the mapping after a restart without resubmitting.
        self.store.set_meta(
            self._key("batch"),
            {
                "id": batch.id,
                "submitted_at": now_iso(),
                "requests": {r.custom_id: [r.group_id, r.basis] for r in requests},
            },
        )
        log.info(f"{self.kind}.batch_submitted", batch_id=batch.id, requests=len(requests))
        return batch.id

    def pending_batch(self) -> dict[str, Any] | None:
        return self.store.get_meta(self._key("batch"))

    def wait_and_collect(
        self,
        *,
        poll_s: float = 30.0,
        on_poll: Callable[[Any], None] | None = None,
    ) -> dict[str, int]:
        pending = self.pending_batch()
        if not pending:
            raise RuntimeError(f"No {self.kind} batch has been submitted.")
        client = _client()
        batch_id = pending["id"]

        while True:
            batch = client.messages.batches.retrieve(batch_id)
            if on_poll is not None:
                on_poll(batch)
            if batch.processing_status == "ended":
                break
            time.sleep(poll_s)

        mapping = pending["requests"]
        outcomes: dict[str, int] = {}
        outputs: list[int] = []
        for result in client.messages.batches.results(batch_id):
            group_id, basis = mapping.get(result.custom_id, (None, None))
            if group_id is None:
                continue
            request = PreparedRequest(group_id, result.custom_id, {}, basis, 0)
            if result.result.type == "succeeded":
                message = result.result.message
                outcome = self._record(request, message, batch_id=batch_id)
                outputs.append(message.usage.output_tokens or 0)
            else:
                # Errored or expired requests stay pending and are picked up by
                # the next run; nothing is saved for them.
                outcome = result.result.type
            outcomes[outcome] = outcomes.get(outcome, 0) + 1

        self._remember_output(outputs)
        runs = [r for r in self._runs().values() if r["batch_id"] == batch_id]
        if runs:
            self.store.set_meta(
                self._key("batch_cost_per_story"), sum(r["cost_usd"] for r in runs) / len(runs)
            )
        self.store.set_meta(self._key("batch"), None)
        self.store.set_meta(self._key("last_batch"), {"id": batch_id, "outcomes": outcomes})
        return outcomes


class Geotagger(StoryTagger):
    """Places and topics for groups not yet geotagged, in one call each."""

    kind = "geotag"

    def __init__(self, store: NewsStore, municipalities: list[Municipality]) -> None:
        super().__init__(store, geotag_system(municipalities))
        self.gazetteer = Gazetteer(municipalities)

    def _schema(self) -> dict[str, Any]:
        return output_schema()

    def _pending_groups(self) -> set[str]:
        return set(self.store.groups_needing_geotag())

    def _runs(self) -> dict[str, dict[str, Any]]:
        return self.store.geotag_runs()

    def _save_failure(self, base: dict[str, Any], status: str, raw: str | None) -> None:
        self.store.save_geotag(
            {**base, "status": status, "scope": None, "raw": raw, "unresolved": None}, []
        )

    def _save_answer(self, base: dict[str, Any], parsed: dict[str, Any]) -> None:
        tags, unresolved = resolve_tags(parsed, self.gazetteer, base["group_id"])
        raw = json.dumps(parsed)
        self.store.save_geotag(
            {
                **base,
                "status": "ok",
                "scope": parsed.get("scope"),
                "raw": raw,
                "unresolved": json.dumps(unresolved) if unresolved else None,
            },
            tags,
        )
        topics = clean_topics(parsed)
        # The call's cost is already on the geotag run; recording it again here
        # would count it twice against the cap.
        self.store.save_topics(
            {
                **base,
                "status": "ok" if topics else "errored",
                "via": "geotag",
                "raw": raw,
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cost_usd": 0.0,
            },
            *(topics or (None, [])),
        )
