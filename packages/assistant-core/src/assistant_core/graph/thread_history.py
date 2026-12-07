"""The thread's own messages, carried from one turn to the next.

The checkpoint holds them as JSON, the way a parked approval holds the run it
resumes. Every call in a thread is followed by its result, because pydantic-ai
refuses a new prompt over a history whose tool calls have no results.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Final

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

from assistant_core.graph.turn_state import ParkedCall, TurnPrompt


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


def _dumped(kept: list[ModelMessage], note: str | None) -> str:
    noted = kept if note is None else [*kept, ModelResponse(parts=[TextPart(note)])]
    return ModelMessagesTypeAdapter.dump_json(noted).decode()


def dump_thread_history(
    messages: list[ModelMessage], *, stopped: bool = False, note: str | None = None
) -> str:
    return _dumped(settled_history(messages, stopped=stopped), note)


def thread_history(messages_json: str) -> list[ModelMessage] | None:
    """The thread's prior messages, and nothing on its first turn."""
    if not messages_json:
        return None
    return ModelMessagesTypeAdapter.validate_json(messages_json) or None


_TASK_FINISHED: Final[str] = "The task from an earlier message finished."


def _makes_the_call(message: ModelMessage, call_id: str) -> bool:
    match message:
        case ModelResponse(tool_calls=calls):
            return call_id in {call.tool_call_id for call in calls}
        case _:
            return False


def _from_the_parked_call(messages: list[ModelMessage], call_id: str) -> int:
    return next(
        (
            index
            for index in range(len(messages) - 1, -1, -1)
            if _makes_the_call(messages[index], call_id)
        ),
        0,
    )


def advanced_history(
    stored_json: str,
    messages: list[ModelMessage],
    *,
    resumed: ParkedCall | None,
    stopped: bool,
    note: str | None = None,
) -> str:
    if resumed is None:
        return dump_thread_history(messages, stopped=stopped, note=note)
    run = messages[_from_the_parked_call(messages, resumed.tool_call_id) :]
    held = thread_history(stored_json) or []
    added = _unheld(settled_history(run, stopped=stopped), held)
    return _dumped([*held, *_told_the_task_finished(held, added), *added], note)


def _is_held(message: ModelMessage, held: list[ModelMessage]) -> bool:
    match message:
        case ModelRequest(parts=parts):
            asked = [part for request in held for part in request.parts]
            return all(part in asked for part in parts)
        case ModelResponse():
            return message in held


def _unheld(run: list[ModelMessage], held: list[ModelMessage]) -> list[ModelMessage]:
    return [message for message in run if not _is_held(message, held)]


def _told_the_task_finished(
    held: list[ModelMessage], added: list[ModelMessage]
) -> list[ModelMessage]:
    match held[-1:], added[:1]:
        case [ModelResponse()], [ModelResponse()]:
            return [ModelRequest(parts=[UserPromptPart(content=_TASK_FINISHED)])]
        case _:
            return []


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


class _StoppedTurn(TurnPrompt):
    thread_messages_json: str = ""

    def unkept_prompt(self, before: _StoppedTurn | None) -> list[ModelMessage]:
        if (
            before is None
            or before.thread_messages_json != self.thread_messages_json
            or before.user_message_id == self.user_message_id
            or not (self.user_prompt or self.user_parts)
        ):
            return []
        return [ModelRequest(parts=[UserPromptPart(content=self.user_content)])]


class _Checkpoint(BaseModel):
    source: str | None = None


async def _before_the_turn(
    graph: CompiledStateGraph[Any, Any, Any, Any], config: RunnableConfig
) -> _StoppedTurn | None:
    async for snapshot in graph.aget_state_history(config):
        if _Checkpoint.model_validate(snapshot.metadata or {}).source == "input":
            return _StoppedTurn.model_validate(snapshot.values)
    return None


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
    writer: str | None
    if kept:
        writer, messages = kept[0]
        held = thread_history(messages) or []
    else:
        turn = _StoppedTurn.model_validate(stopped.values)
        asked = turn.unkept_prompt(await _before_the_turn(graph, config))
        if not asked and note is None:
            return
        writer = next((task.name for task in stopped.tasks), None)
        held = [*(thread_history(turn.thread_messages_json) or []), *asked]
    await graph.aupdate_state(
        config, {"thread_messages_json": _dumped(held, note)}, as_node=writer
    )


__all__ = [
    "ForeignCallsAsText",
    "RunMessagesTap",
    "advanced_history",
    "dump_thread_history",
    "keep_the_stopped_history",
    "settled_history",
    "thread_history",
    "with_foreign_calls_as_text",
]
