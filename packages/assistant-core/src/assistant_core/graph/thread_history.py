"""The thread's own messages, carried from one turn to the next.

The checkpoint holds them as JSON, the way a parked approval holds the run it
resumes. A thread carries whole exchanges: it ends on an answer, because
pydantic-ai refuses a new prompt over a history whose tool calls have no
results.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from pydantic_ai import ModelRequestNode, RunContext
from pydantic_ai.capabilities import AbstractCapability, AgentNode, NodeResult
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelRequestPart,
    ModelResponse,
    ModelResponsePart,
    RetryPromptPart,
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


def settled_history(messages: list[ModelMessage]) -> list[ModelMessage]:
    """``messages`` up to the last answer that left no call outstanding."""
    kept = list(messages)
    while kept and not _settled(kept):
        kept.pop()
    return kept


def dump_thread_history(messages: list[ModelMessage]) -> str:
    return ModelMessagesTypeAdapter.dump_json(settled_history(messages)).decode()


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
        case RetryPromptPart(tool_name=str(name)) if name not in offered:
            return UserPromptPart(
                content=f"{name} was refused: {part.model_response()}"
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


__all__ = [
    "RunMessagesTap",
    "dump_thread_history",
    "settled_history",
    "thread_history",
    "with_foreign_calls_as_text",
]
