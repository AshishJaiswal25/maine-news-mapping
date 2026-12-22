"""Conversation memory for the Ask agent.

Each question is answered by a fresh agent, so all it knows of the conversation
is what the interface sends back with the question. This turns those turns into
real user and assistant messages, placed between the system prompt and the new
question, and attaches to each earlier answer the fetches it ran. A follow-up
such as "and for schools?" then sees that the last answer looked up Machias,
instead of having to infer the place from prose.

Rendering is deterministic and append-only: a turn renders the same bytes every
time it is sent, and a new exchange only adds to the end. That is what lets a
follow-up read the earlier conversation from the prompt cache, since the
previous request already wrote exactly this prefix.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from src.query.schemas import HistoryFetch, HistoryTurn

# Question-and-answer pairs kept. Older ones fall out of the window; the
# interface keeps the whole conversation, so nothing is lost to the reader.
MEMORY_EXCHANGES = 6
USER_CHARS = 1000
ASSISTANT_CHARS = 1500
ARGUMENT_CHARS = 300


def normalize(history: Iterable[HistoryTurn | dict[str, Any]] | None) -> list[HistoryTurn]:
    """History as validated turns, whether it arrived as models or plain dicts."""
    return [
        turn if isinstance(turn, HistoryTurn) else HistoryTurn.model_validate(turn)
        for turn in history or []
    ]


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit].rstrip() + " …"


def _fetch_line(fetch: HistoryFetch) -> str:
    # Sorted keys: the same arguments must render the same bytes every time.
    arguments = json.dumps(fetch.arguments, sort_keys=True, ensure_ascii=False, default=str)
    return f"- {fetch.fetch} {_clip(arguments, ARGUMENT_CHARS)}"


def exchanges(history: Iterable[HistoryTurn]) -> list[tuple[HistoryTurn, HistoryTurn]]:
    """The question-and-answer pairs that completed, most recent last.

    A question whose answer failed arrives with an empty assistant turn; it is
    dropped along with its answer, since the model never answered it and an
    unanswered question would read as one still waiting.
    """
    pairs: list[tuple[HistoryTurn, HistoryTurn]] = []
    question: HistoryTurn | None = None
    for turn in history:
        if turn.role == "user":
            question = turn if turn.content.strip() else None
        elif question is not None:
            if turn.content.strip():
                pairs.append((question, turn))
            question = None
    return pairs[-MEMORY_EXCHANGES:]


def _rendered(history: Iterable[HistoryTurn]) -> list[tuple[str, str]]:
    rendered: list[tuple[str, str]] = []
    for question, answer in exchanges(history):
        text = _clip(answer.content, ASSISTANT_CHARS)
        if answer.fetches:
            lines = "\n".join(_fetch_line(fetch) for fetch in answer.fetches)
            text += f"\n\n(Fetches behind this answer:\n{lines})"
        rendered.append((_clip(question.content, USER_CHARS), text))
    return rendered


def conversation_messages(history: Iterable[HistoryTurn]) -> list[BaseMessage]:
    """Earlier exchanges as alternating user and assistant messages."""
    messages: list[BaseMessage] = []
    for question, answer in _rendered(history):
        messages.append(HumanMessage(content=question))
        messages.append(AIMessage(content=answer))
    return messages


def fingerprint(history: Iterable[HistoryTurn]) -> str:
    """The conversation exactly as the model would see it, for a cache key.

    Built from the rendering rather than the raw turns, so two histories that
    would put the same words in front of the model are the same conversation.
    """
    return json.dumps(_rendered(history), ensure_ascii=False)
