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
    extract()  one final call with no tools and a JSON schema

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


class ToolLoopError(RuntimeError):
    """Raised when the loop cannot make progress."""


async def gather(
    model: BaseChatModel,
    *,
    tools: list[Any],
    system: str,
    task: str,
    tracker: UsageTracker,
    max_iterations: int = MAX_TOOL_ITERATIONS,
) -> list[BaseMessage]:
    """Let the model research freely, returning the full message history.

    ``tools`` may mix server-tool dicts and client-side ``BaseTool`` objects.
    Only the latter are executed here.

    The returned history is fed to ``extract`` so the extraction call sees
    everything the model read, without paying to fetch it again.
    """
    tracker.check_budget()

    executable: dict[str, BaseTool] = {
        tool.name: tool for tool in tools if isinstance(tool, BaseTool)
    }
    bound = model.bind_tools(tools) if tools else model

    messages: list[BaseMessage] = [SystemMessage(content=system), HumanMessage(content=task)]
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
) -> SchemaT:
    """Turn a research history into one validated structured object.

    Uses ``method="json_schema"`` so the constraint rides on the API's
    ``output_config.format`` rather than on a synthetic tool call. Tool-call
    based structured output would collide with the server tools bound during
    ``gather``.

    ``include_raw=True`` is required, not cosmetic: without the raw message
    there is no ``usage_metadata`` and this call's tokens go unbilled in our
    accounting, which is how a run quietly overshoots its ceiling.
    """
    tracker.check_budget()

    structured = model.with_structured_output(schema, method="json_schema", include_raw=True)
    messages = [*history, HumanMessage(content=instruction)]

    result = await structured.ainvoke(messages)

    raw = result.get("raw") if isinstance(result, dict) else None
    if isinstance(raw, AIMessage):
        tracker.record(raw)

    if isinstance(result, dict):
        if result.get("parsing_error"):
            raise ToolLoopError(f"structured output failed validation: {result['parsing_error']}")
        parsed = result.get("parsed")
    else:  # pragma: no cover - include_raw=True always yields a dict
        parsed = result

    if not isinstance(parsed, schema):
        raise ToolLoopError(
            f"expected {schema.__name__} from extraction, got {type(parsed).__name__}"
        )
    return parsed
