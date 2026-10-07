"""Per-run task messages.

Everything here varies between calls, so it goes *after* the cached system
prefix. Keeping volatile content out of the system prompt is what makes prompt
caching work across a sweep of hundreds of outlets.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

# Annotation-only. A runtime import here closes a cycle - src.agent imports
# src.prompts - so importing src.prompts before src.agent used to fail.
if TYPE_CHECKING:
    from src.agent.schemas import DiscoveredOutlet


def discovery_task(
    *,
    scope: str,
    known_names: Sequence[str] = (),
    previous_notes: str = "",
    target_count: int = 12,
) -> str:
    """Message for one discovery sweep.

    ``known_names`` is sent so the model does not spend effort re-finding what
    the registry already holds. It is truncated rather than sent in full - a
    500-name list would dominate the context and push out the search results
    that actually matter.
    """
    parts = [
        f"Find information producers in this scope: {scope}",
        "",
        f"Aim for up to {target_count} candidates this sweep. Quality over volume - "
        "returning four well-sourced candidates beats twelve speculative ones.",
    ]

    if known_names:
        shown = list(known_names)[:60]
        parts += [
            "",
            "Already in the registry, so do not return these (nor an alternate name "
            "for the same outlet):",
            *(f"  - {name}" for name in shown),
        ]
        if len(known_names) > len(shown):
            parts.append(f"  ... and {len(known_names) - len(shown)} more")

    if previous_notes:
        parts += [
            "",
            "An earlier sweep of this scope reported:",
            previous_notes.strip(),
            "",
            "Do not repeat searches it already exhausted. Try angles it missed.",
        ]

    return "\n".join(parts)


def enrichment_task(candidate: DiscoveredOutlet) -> str:
    """Message for enriching one discovered outlet."""
    lines = [
        "Establish the full Layer A record for this outlet.",
        "",
        f"Name: {candidate.name}",
    ]
    if candidate.website_url:
        lines.append(f"Website: {candidate.website_url}")
    if candidate.home_town:
        lines.append(f"Reported base: {candidate.home_town}, Maine")
    lines.append(f"Medium suggested during discovery: {candidate.likely_medium.value}")
    lines += [
        "",
        "Context from discovery:",
        candidate.why_relevant,
        "",
        "Sources already found:",
        *(f"  - {item.url}" for item in candidate.evidence),
        "",
        "Treat the suggested medium as a hypothesis, not a given - discovery saw "
        "less than you will. Correct it if the outlet's own pages disagree.",
        "",
        "Confirm first whether this outlet still operates, by finding the date of its "
        "most recent published item. If it has closed, say so and record the year; a "
        "documented closure is one of the most valuable records in this dataset.",
    ]
    return "\n".join(lines)


def review_summary(candidates: Sequence[DiscoveredOutlet]) -> str:
    """Human-readable digest of staged candidates, shown at the review interrupt."""
    if not candidates:
        return "No candidates staged for review."

    lines = [f"{len(candidates)} candidate(s) awaiting review:", ""]
    for index, candidate in enumerate(candidates, start=1):
        lines.append(f"{index}. {candidate.name}  [{candidate.likely_medium.value}]")
        if candidate.website_url:
            lines.append(f"   url:        {candidate.website_url}")
        if candidate.home_town:
            lines.append(f"   base:       {candidate.home_town}")
        lines.append(f"   confidence: {candidate.confidence:.2f}")
        lines.append(f"   key:        {candidate.dedupe_key}")
        lines.append(f"   rationale:  {candidate.why_relevant}")
        for item in candidate.evidence[:3]:
            lines.append(f"   evidence:   {item.url}")
        lines.append("")
    return "\n".join(lines)
