"""Prompt templates.

``system_prompts`` holds the stable, cacheable instructions that define how the
agent reasons about Maine's information ecosystem. ``agent_prompts`` holds the
per-task messages that vary by run.

The split is not cosmetic: the system text is a prompt-cache prefix, so any
change to it invalidates the cache for every subsequent call. Volatile content
(town lists, run parameters, retrieved pages) belongs in ``agent_prompts``.
"""

from src.prompts.agent_prompts import (
    discovery_task,
    enrichment_task,
    review_summary,
)
from src.prompts.system_prompts import (
    DISCOVERY_SYSTEM,
    ENRICHMENT_SYSTEM,
    SHARED_CONTEXT,
)

__all__ = [
    "DISCOVERY_SYSTEM",
    "ENRICHMENT_SYSTEM",
    "SHARED_CONTEXT",
    "discovery_task",
    "enrichment_task",
    "review_summary",
]
