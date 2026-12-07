"""The thread's own messages, carried from one turn to the next.

The checkpoint holds them as JSON, the way a parked approval holds the run it
resumes. A thread carries whole exchanges: it ends on an answer, because
pydantic-ai refuses a new prompt over a history whose tool calls have no
results.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from pydantic import BaseModel, ConfigDict
from pydantic_ai import ModelRequestNode, RunContext
from pydantic_ai.capabilities import AbstractCapability, AgentNode, NodeResult
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelRequestPart,
    ModelResponse,
    ModelResponsePart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestContext


def _ends_an_exchange(message: ModelMessage) -> bool:
    """True when pydantic-ai accepts a new prompt over ``message`` as the tail.

    ``UserPromptNode`` refuses two tails: a response holding tool calls, and a
    response the provider paused.
    """
    return (
        isinstance(message, ModelResponse)
        and not message.tool_calls
        and message.state != "suspended"
    )


def _returns_every_call(response: ModelMessage, results: ModelMessage) -> bool:
    if not isinstance(response, ModelResponse) or not isinstance(results, ModelRequest):
        return False
    returned = {
        part.tool_call_id for part in results.parts if isinstance(part, ToolReturnPart)
    }
    called = {call.tool_call_id for call in response.tool_calls}
    return bool(called) and called <= returned


def _settled(messages: list[ModelMessage]) -> bool:
    return _ends_an_exchange(messages[-1]) or (
        len(messages) > 1 and _returns_every_call(messages[-2], messages[-1])
    )


def _the_prompt(dropped: list[ModelMessage]) -> list[ModelMessage]:
    for message in dropped:
        if isinstance(message, ModelRequest):
            asked = [part for part in message.parts if isinstance(part, UserPromptPart)]
            if asked:
                return [replace(message, parts=asked)]
    return []


def settled_history(
    messages: list[ModelMessage], *, stopped: bool = False
) -> list[ModelMessage]:
    """``messages`` up to the last answer that left no call outstanding. A
    stopped turn that settled nothing keeps its prompt."""
    kept = list(messages)
    while kept and not _settled(kept):
        kept.pop()
    if not stopped:
        return kept
    return [*kept, *_the_prompt(messages[len(kept) :])]


def dump_thread_history(
    messages: list[ModelMessage], *, stopped: bool = False, note: str | None = None
) -> str:
    kept = settled_history(messages, stopped=stopped)
    noted = kept if note is None else [*kept, ModelResponse(parts=[TextPart(note)])]
    return ModelMessagesTypeAdapter.dump_json(noted).decode()


def thread_history(messages_json: str) -> list[ModelMessage] | None:
    """The thread's prior messages, and nothing on its first turn."""
    if not messages_json:
        return None
    return ModelMessagesTypeAdapter.validate_json(messages_json) or None


@dataclass
class RunMessagesTap(AbstractCapability[Any]):
    messages: list[ModelMessage] = field(default_factory=list)

    async def after_model_request(
        self,
        ctx: RunContext[Any],
        *,
        request_context: ModelRequestContext,
        response: ModelResponse,
    ) -> ModelResponse:
        self.messages = list(ctx.messages)
        return response

    async def after_node_run(
        self,
        ctx: RunContext[Any],
        *,
        node: AgentNode[Any],
        result: NodeResult[Any],
    ) -> NodeResult[Any]:
        match result:
            case ModelRequestNode(request=request):
                self.messages = [*ctx.messages, request]
            case _:
                self.messages = list(ctx.messages)
        return result


def _call_as_text(
    part: ModelResponsePart, offered: frozenset[str]
) -> ModelResponsePart:
    match part:
        case ToolCallPart(tool_name=name) if name not in offered:
            return TextPart(content=f"Called {name} with {part.args_as_json_str()}.")
        case _:
            return part


def _result_as_text(
    part: ModelRequestPart, offered: frozenset[str]
) -> ModelRequestPart:
    match part:
        case ToolReturnPart(tool_name=name, outcome="retried") if name not in offered:
            return UserPromptPart(
                content=f"{name} was refused: "
                f"{part.model_response_str(wrap_if_error=False)}"
            )
        case ToolReturnPart(tool_name=name) if name not in offered:
            return UserPromptPart(
                content=f"{name} returned: {part.model_response_str()}"
            )
        case _:
            return part


def _message_as_text(message: ModelMessage, offered: frozenset[str]) -> ModelMessage:
    match message:
        case ModelResponse():
            return replace(
                message, parts=[_call_as_text(part, offered) for part in message.parts]
            )
        case ModelRequest():
            return replace(
                message,
                parts=[_result_as_text(part, offered) for part in message.parts],
            )


def with_foreign_calls_as_text(
    messages: list[ModelMessage], offered: frozenset[str]
) -> list[ModelMessage]:
    return [_message_as_text(message, offered) for message in messages]


@dataclass
class ForeignCallsAsText(AbstractCapability[Any]):
    async def before_model_request(
        self, ctx: RunContext[Any], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        parameters = request_context.model_request_parameters
        offered = frozenset(
            tool.name for tool in [*parameters.function_tools, *parameters.output_tools]
        )
        return replace(
            request_context,
            messages=with_foreign_calls_as_text(request_context.messages, offered),
        )


class _ThreadWrites(BaseModel):
    model_config = ConfigDict(extra="ignore")

    thread_messages_json: str | None = None


def _noted(messages_json: str | None, note: str | None) -> str | None:
    if note is None:
        return messages_json
    return dump_thread_history(
        thread_history(messages_json or "") or [], stopped=True, note=note
    )


async def keep_the_stopped_history(
    graph: CompiledStateGraph[Any, Any, Any, Any],
    config: RunnableConfig,
    note: str | None = None,
) -> None:
    stopped = await graph.aget_state(config)
    kept = [
        (task.name, messages)
        for task in stopped.tasks
        if (
            messages := _ThreadWrites.model_validate(
                task.result or {}
            ).thread_messages_json
        )
        is not None
    ]
    if not kept and note is None:
        return
    held = _ThreadWrites.model_validate(stopped.values).thread_messages_json
    writer, messages = (
        kept[0] if kept else (next((task.name for task in stopped.tasks), None), held)
    )
    await graph.aupdate_state(
        config, {"thread_messages_json": _noted(messages, note)}, as_node=writer
    )


__all__ = [
    "ForeignCallsAsText",
    "RunMessagesTap",
    "dump_thread_history",
    "keep_the_stopped_history",
    "settled_history",
    "thread_history",
    "with_foreign_calls_as_text",
]
