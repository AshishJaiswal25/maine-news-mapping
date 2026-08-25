"""Embedding client - not implemented, and not needed for Layer A.

Anthropic does not offer an embeddings endpoint, so this cannot simply wrap the
Claude client. Rather than ship a fake implementation, this module documents
what embeddings would be for and what to plug in when that time comes.

Where the project will want them:

* **Fuzzy outlet dedupe.** ``DiscoveredOutlet.dedupe_key`` matches on domain or
  exact slug, which misses "The Ellsworth American" vs "Ellsworth American".
  Cosine similarity over name plus description would catch those. Until then
  near-duplicates surface in human review, which is acceptable at Layer A's
  scale (hundreds of outlets, not millions).

* **Layer D/F topic clustering.** Grouping community-forum posts into interest
  topics, and sentiment work over local Facebook and Reddit content.

Options when implementing, in rough order of fit:

1. **Voyage AI** (``voyageai``) - Anthropic's recommended embedding partner;
   ``voyage-3`` for general text. Hosted, so community-forum text leaves the
   building, which needs a look at the research ethics review first.
2. **sentence-transformers** locally - no data egress, no per-call cost, and
   good enough for name dedupe. Adds a torch dependency.
3. **pgvector** in the existing PostGIS database for storage and ANN search,
   pairing with either of the above.

Pick deliberately: option 1 is a data-governance decision, not just a
dependency choice.
"""

from __future__ import annotations

from collections.abc import Sequence


class EmbeddingsNotConfiguredError(NotImplementedError):
    """Raised on any attempt to embed text before a provider is chosen."""


def embed_texts(texts: Sequence[str]) -> list[list[float]]:
    """Embed ``texts``. Unimplemented by design - see the module docstring."""
    raise EmbeddingsNotConfiguredError(
        f"No embedding provider is configured (asked to embed {len(texts)} texts). "
        "Anthropic has no embeddings endpoint; see src/models/embeddings.py for the "
        "options and the data-governance question that comes with them."
    )
