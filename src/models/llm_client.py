"""Claude client construction and spend accounting.

One place builds chat models, so model choice, thinking configuration, and
retry behaviour are consistent across every graph node. One place tallies
tokens, so a run can be stopped before it outspends its budget - the agent
sweeps hundreds of outlets and an unbounded loop is a real way to lose money.

Verified against langchain-anthropic 1.6: ``thinking`` takes the adaptive dict
and ``reasoning_effort`` is a typed field, so neither needs ``model_kwargs``.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage

from src.utils.config import Effort, settings
from src.utils.logger import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class ModelPricing:
    """USD per million tokens."""

    input_per_mtok: float
    output_per_mtok: float
    # Set where a model's cache-read rate departs from the usual tenth.
    cache_read_override: float | None = None

    @property
    def cache_read_per_mtok(self) -> float:
        """Cache reads bill at roughly a tenth of the input rate."""
        if self.cache_read_override is not None:
            return self.cache_read_override
        return self.input_per_mtok * 0.1

    @property
    def cache_write_per_mtok(self) -> float:
        """Five-minute cache writes bill at 1.25x the input rate."""
        return self.input_per_mtok * 1.25

    @property
    def cache_write_1h_per_mtok(self) -> float:
        """One-hour cache writes bill at 2x the input rate."""
        return self.input_per_mtok * 2.0


# Rates as of the model table current at build time. Costs shown to users are
# estimates; the authoritative figure is the Anthropic Console.
PRICING: dict[str, ModelPricing] = {
    "claude-fable-5": ModelPricing(10.00, 50.00),
    "claude-opus-5-5": ModelPricing(4.00, 20.00, cache_read_override=0.20),
    "claude-sonnet-5-5": ModelPricing(2.00, 10.00, cache_read_override=0.20),
    "claude-opus-5": ModelPricing(5.00, 25.00),
    "claude-opus-4-8": ModelPricing(5.00, 25.00),
    "claude-opus-4-7": ModelPricing(5.00, 25.00),
    "claude-sonnet-5": ModelPricing(3.00, 15.00),
    "claude-sonnet-4-6": ModelPricing(3.00, 15.00),
    "claude-haiku-4-5": ModelPricing(1.00, 5.00),
}

# Used when a model id is not in the table. Deliberately the most expensive
# tier: over-estimating stops a run early, under-estimating overspends.
FALLBACK_PRICING = ModelPricing(10.00, 50.00)


def pricing_for(model: str) -> ModelPricing:
    """Pricing for ``model``, falling back to the most expensive tier."""
    if model in PRICING:
        return PRICING[model]
    log.warning("pricing.unknown_model", model=model, using="fallback")
    return FALLBACK_PRICING


def estimate_cost_usd(
    model: str,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float:
    """Estimated USD for one call's token usage."""
    price = pricing_for(model)
    return (
        input_tokens * price.input_per_mtok
        + output_tokens * price.output_per_mtok
        + cache_read_tokens * price.cache_read_per_mtok
        + cache_write_tokens * price.cache_write_per_mtok
    ) / 1_000_000


class BudgetExceededError(RuntimeError):
    """Raised when a run's spend ceiling is reached.

    The graph catches this and closes the run as ``aborted_budget`` rather than
    letting it propagate, so partial results are still persisted.
    """

    def __init__(self, spent: float, ceiling: float) -> None:
        super().__init__(
            f"run spend ${spent:.4f} reached the ${ceiling:.2f} ceiling (MNEM_RUN_COST_CEILING_USD)"
        )
        self.spent = spent
        self.ceiling = ceiling


@dataclass
class UsageTracker:
    """Thread-safe token and cost tally for a single run.

    Nodes call ``record`` with each LLM response and ``check_budget`` before
    starting expensive work. Locked because enrichment fans out concurrently
    across candidates.
    """

    ceiling_usd: float = field(default_factory=lambda: settings.run_cost_ceiling_usd)
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    calls: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def record(self, message: AIMessage, model: str | None = None) -> float:
        """Add one response's usage to the tally and return its cost.

        Reads ``usage_metadata``, langchain-core's normalized usage field.
        Anthropic's cache counters arrive under ``input_token_details``.
        """
        # Copied into plain dicts: usage_metadata is a TypedDict whose optional
        # keys vary by provider, and indexing it directly does not type-check.
        usage: dict[str, Any] = dict(message.usage_metadata or {})
        details: dict[str, Any] = dict(usage.get("input_token_details") or {})

        cache_read = int(details.get("cache_read", 0) or 0)
        cache_write = int(details.get("cache_creation", 0) or 0)
        # langchain reports input_tokens inclusive of cached tokens; separating
        # them avoids billing cache reads at the full input rate.
        total_input = int(usage.get("input_tokens", 0) or 0)
        uncached_input = max(total_input - cache_read - cache_write, 0)
        output = int(usage.get("output_tokens", 0) or 0)

        model_id = model or message.response_metadata.get("model_name") or settings.llm_model
        cost = estimate_cost_usd(
            model_id,
            input_tokens=uncached_input,
            output_tokens=output,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
        )

        with self._lock:
            self.input_tokens += uncached_input
            self.output_tokens += output
            self.cache_read_tokens += cache_read
            self.cache_write_tokens += cache_write
            self.cost_usd += cost
            self.calls += 1
            running_total = self.cost_usd

        log.debug(
            "llm.usage",
            model=model_id,
            input_tokens=uncached_input,
            output_tokens=output,
            cache_read=cache_read,
            call_cost_usd=round(cost, 5),
            run_cost_usd=round(running_total, 4),
        )
        return cost

    def check_budget(self) -> None:
        """Raise ``BudgetExceededError`` if the ceiling has been reached."""
        with self._lock:
            spent, ceiling = self.cost_usd, self.ceiling_usd
        if spent >= ceiling:
            raise BudgetExceededError(spent, ceiling)

    def remaining_usd(self) -> float:
        with self._lock:
            return max(self.ceiling_usd - self.cost_usd, 0.0)

    def summary(self) -> dict[str, Any]:
        with self._lock:
            return {
                "calls": self.calls,
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "cache_read_tokens": self.cache_read_tokens,
                "cache_write_tokens": self.cache_write_tokens,
                "cost_usd": round(self.cost_usd, 4),
                "ceiling_usd": self.ceiling_usd,
            }


def build_chat_model(
    *,
    model: str | None = None,
    effort: Effort | None = None,
    max_tokens: int | None = None,
    thinking: bool = True,
    max_retries: int = 3,
    timeout: float = 300.0,
) -> ChatAnthropic:
    """Construct a configured Claude client.

    Adaptive thinking is on by default. Depth is controlled with
    ``reasoning_effort`` rather than a token budget, which is the current API;
    ``budget_tokens`` is rejected outright on Claude Opus 5.

    ``thinking=False`` exists only for trivial mechanical calls. Prefer a lower
    effort instead: with thinking disabled, Opus 5 will occasionally write a
    tool call into visible text instead of emitting a tool_use block, which
    fails silently inside an agent loop.
    """
    resolved_model = model or settings.llm_model
    resolved_effort = effort or settings.llm_effort

    kwargs: dict[str, Any] = {
        "model": resolved_model,
        "max_tokens": max_tokens or settings.llm_max_tokens,
        "api_key": settings.require_anthropic_key(),
        "reasoning_effort": resolved_effort.value,
        "max_retries": max_retries,
        "default_request_timeout": timeout,
        # Usage metadata is needed for cost accounting on every call.
        "stream_usage": True,
    }
    if thinking:
        kwargs["thinking"] = {"type": "adaptive"}

    log.debug(
        "llm.build",
        model=resolved_model,
        effort=resolved_effort.value,
        thinking=thinking,
    )
    return ChatAnthropic(**kwargs)
