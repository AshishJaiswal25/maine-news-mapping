"""The model-calling layer: a tool loop and a structured-extraction step.

Written by hand rather than using a prebuilt agent because this project mixes
two kinds of tool that behave differently:

* **Anthropic server-side tools** (web search, web fetch) execute on
  Anthropic's infrastructure. Their results arrive as content blocks in the
  same response and they never appear in ``message.tool_calls``, so there is
  nothing for us to execute. A prebuilt ``ToolNode`` cannot even be
  constructed from their bare dict definitions.
* **MCP tools** from the ArcGIS Enterprise catalog are ordinary client-side
  tools that we must execute and feed back.

Mixing both through a prebuilt agent means fighting its ``bind_tools`` call.
The loop below is short, and it lets us handle ``pause_turn`` explicitly, which
prebuilt loops in this ecosystem have historically dropped - a paused turn that
is treated as finished yields a silently truncated answer with no error.

Collection is a two-phase operation:

    gather()   let the model search and read freely, tools bound
    extract()  one final call that may not use tools, with a JSON schema

Splitting them is deliberate. Structured output constrains the response format,
which fights against a model that still wants to make tool calls; asking for
both at once produces either a premature answer or a schema violation.
"""

from __future__ import annotations

from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.tools import BaseTool
from pydantic import BaseModel

from src.models.llm_client import UsageTracker
from src.utils.logger import get_logger

log = get_logger(__name__)

# Ceiling on client-side tool round trips per gather call. Reached only if the
# model loops on geocoding; without a cap that is an unbounded spend.
MAX_TOOL_ITERATIONS = 8
# Server-side tools can pause a long turn. Each restart resumes it.
MAX_PAUSE_RESTARTS = 3

# Five-minute prompt cache. Used twice per request when caching is on: once on
# the system prompt, which with the tools rendered before it is the prefix every
# caller shares, and once as the request's automatic breakpoint, which lands on
# the newest block so each call in a loop reads everything the previous one
# wrote. Two of the four breakpoints a request may carry.
EPHEMERAL = {"type": "ephemeral"}


class ToolLoopError(RuntimeError):
    """Raised when the loop cannot make progress."""


def _system_message(system: str, cache_prompt: bool) -> SystemMessage:
    if not cache_prompt:
        return SystemMessage(content=system)
    return SystemMessage(content=[{"type": "text", "text": system, "cache_control": EPHEMERAL}])


async def gather(
    model: BaseChatModel,
    *,
    tools: list[Any],
    system: str,
    task: str,
    tracker: UsageTracker,
    max_iterations: int = MAX_TOOL_ITERATIONS,
    history: list[BaseMessage] | None = None,
    cache_prompt: bool = False,
) -> list[BaseMessage]:
    """Let the model research freely, returning the full message history.

    ``tools`` may mix server-tool dicts and client-side ``BaseTool`` objects.
    Only the latter are executed here.

    ``history`` is earlier conversation, placed between the system prompt and
    ``task`` as real user and assistant turns. It must start with a user turn.

    ``cache_prompt`` marks the system prompt and each call's newest block for
    the prompt cache. Every iteration re-sends the whole conversation, so from
    the second call on, all but the newest tool result is read at a tenth of
    the input price. The system and tools must then be byte-identical from
    call to call; anything that varies belongs in ``task``.

    The returned history is fed to ``extract`` so the extraction call sees
    everything the model read, without paying to fetch it again.
    """
    tracker.check_budget()

    executable: dict[str, BaseTool] = {
        tool.name: tool for tool in tools if isinstance(tool, BaseTool)
    }
    bound: Any = model.bind_tools(tools) if tools else model
    if cache_prompt:
        bound = bound.bind(cache_control=EPHEMERAL)

    messages: list[BaseMessage] = [
        _system_message(system, cache_prompt),
        *(history or []),
        HumanMessage(content=task),
    ]
    pause_restarts = 0

    for iteration in range(max_iterations):
        response = await bound.ainvoke(messages)
        if not isinstance(response, AIMessage):  # pragma: no cover - defensive
            raise ToolLoopError(f"expected AIMessage, got {type(response).__name__}")

        tracker.record(response)
        messages.append(response)

        stop_reason = response.response_metadata.get("stop_reason")

        # A server-side tool hit its per-turn limit. Re-sending with the paused
        # turn appended resumes it; treating this as completion truncates the
        # answer with no error raised anywhere.
        if stop_reason == "pause_turn":
            pause_restarts += 1
            if pause_restarts > MAX_PAUSE_RESTARTS:
                log.warning("gather.pause_limit", restarts=pause_restarts)
                break
            log.debug("gather.resuming_paused_turn", restart=pause_restarts)
            continue

        if stop_reason == "refusal":
            details = response.response_metadata.get("stop_details") or {}
            raise ToolLoopError(f"model declined the request (category={details.get('category')})")

        client_calls = [call for call in response.tool_calls if call["name"] in executable]

        if not client_calls:
            # Either the model is done, or its only tool use was server-side
            # and already resolved within this response.
            log.debug(
                "gather.complete",
                iterations=iteration + 1,
                stop_reason=stop_reason,
                cost_usd=round(tracker.cost_usd, 4),
            )
            break

        tracker.check_budget()
        for call in client_calls:
            tool = executable[call["name"]]
            try:
                result = await tool.ainvoke(call)
            except Exception as exc:
                # Feed the failure back rather than aborting: the model can
                # often recover by trying a different query, and a geocode
                # failure should not lose a whole enrichment.
                log.warning("tool.failed", tool=call["name"], error=str(exc))
                from langchain_core.messages import ToolMessage

                result = ToolMessage(
                    content=f"Tool error: {type(exc).__name__}: {exc}",
                    tool_call_id=call["id"] or "",
                    name=call["name"],
                    status="error",
                )
            messages.append(result)
    else:
        log.warning("gather.iteration_limit", max_iterations=max_iterations)

    return messages


async def extract[SchemaT: BaseModel](
    model: BaseChatModel,
    schema: type[SchemaT],
    *,
    history: list[BaseMessage],
    instruction: str,
    tracker: UsageTracker,
    tools: list[Any] | None = None,
    cache_prompt: bool = False,
) -> SchemaT:
    """Turn a research history into one validated structured object.

    ``cache_prompt`` should match the ``gather`` call the history came from:
    with it, everything ``gather`` last sent is read back from the cache.

    The constraint rides on the API's ``output_config.format`` rather than on
    a synthetic tool call, which would collide with the server tools bound
    during ``gather``.

    ``tools`` must be the list ``gather`` ran with. The thinking blocks in the
    history are bound to the system prompt and tool set that produced them, and
    newer models reject a replay whose tool set changed ("bound to a different
    conversation"). So the same tools are sent again with ``tool_choice`` set
    to none: the model cannot call them, and the conversation stays the one it
    reasoned in. ``tool_choice`` and ``output_config`` sit outside that binding.

    The raw message is kept so this call's tokens are billed in our
    accounting; dropping it is how a run quietly overshoots its ceiling.
    """
    from langchain_anthropic.chat_models import _convert_to_anthropic_output_config_format
    from pydantic import ValidationError

    tracker.check_budget()

    llm: Any = model.bind_tools(tools, tool_choice={"type": "none"}) if tools else model
    llm = llm.bind(output_config={"format": _convert_to_anthropic_output_config_format(schema)})
    if cache_prompt:
        llm = llm.bind(cache_control=EPHEMERAL)
    raw = await llm.ainvoke([*history, HumanMessage(content=instruction)])
    if not isinstance(raw, AIMessage):  # pragma: no cover - defensive
        raise ToolLoopError(f"expected AIMessage from extraction, got {type(raw).__name__}")
    tracker.record(raw)

    if raw.response_metadata.get("stop_reason") == "refusal":
        details = raw.response_metadata.get("stop_details") or {}
        raise ToolLoopError(f"model declined the request (category={details.get('category')})")
    try:
        return schema.model_validate_json(raw.text)
    except ValidationError as exc:
        raise ToolLoopError(f"structured output failed validation: {exc}") from exc
