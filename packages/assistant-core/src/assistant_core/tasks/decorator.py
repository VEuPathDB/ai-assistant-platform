"""The decorator that turns an agent tool into a deferred call on a worker.

Calling a durable tool writes its row, defers its job and raises
``CallDeferred``. The run ends with the call unanswered, the turn closes, and
the worker's completion opens a new turn carrying the result.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import wraps
from typing import Any, ParamSpec, Protocol, TypeVar, cast
from uuid import UUID

from langgraph.config import get_stream_writer
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    model_validator,
)
from pydantic_ai.exceptions import CallDeferred
from pydantic_ai.tools import RunContext

from assistant_core.graph.stream_events import background_task_started_event
from assistant_core.graph.turn_state import DurableDeferral
from assistant_core.tasks.declaration import DurableTool, require_declared, task_label
from assistant_core.tasks.service import (
    create_background_task,
    defer_durable_job,
)

P = ParamSpec("P")
R = TypeVar("R")


class DurableOutcome(BaseModel):
    """The payload a durable tool is answered with."""

    model_config = ConfigDict(extra="ignore")

    status: str = ""
    result: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _mapping_only(cls, raw: object) -> object:
        return raw if isinstance(raw, dict) else {}

    @property
    def succeeded(self) -> bool:
        """Whether the worker reported a result to describe."""
        return self.status == "success"


class HostStartedDurableToolError(ValueError):
    """An agent tool names a declaration only a host starts."""

    def __init__(self, tool_name: str) -> None:
        super().__init__(
            f"durable tool {tool_name!r} is host-started: start it with "
            "start_host_task(), not from an agent tool",
        )
        self.tool_name = tool_name


class DurableIdentity(Protocol):
    """What a durable dispatch needs from an agent's deps."""

    @property
    def conversation_id(self) -> UUID | None: ...
    @property
    def user_id(self) -> UUID | None: ...
    @property
    def durable_deferrals(self) -> dict[str, DurableDeferral]: ...


def durable_tool(
    tool: DurableTool,
) -> Callable[
    [Callable[P, Awaitable[R]]],
    Callable[P, Awaitable[R]],
]:
    """Mark an agent-side pydantic-ai tool as durable.

    ``tool`` is the value ``declare_durable_tool`` returned, so this call, the
    job the worker consumes and the registered body carry one name.
    """
    if require_declared(tool).host_started:
        raise HostStartedDurableToolError(tool.tool_name)

    def decorator(
        fn: Callable[P, Awaitable[R]],
    ) -> Callable[P, Awaitable[R]]:
        @wraps(fn)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            call = _parse_invocation(args, kwargs)
            tool_args = call.tool_args
            deps = _require_durable_deps(call.ctx.deps)

            task_id = await create_background_task(
                conversation_id=deps.conversation_id,
                user_id=deps.user_id,
                tool_name=tool.tool_name,
                args=tool_args,
                tool_call_id=call.tool_call_id,
                estimated_duration_seconds=tool.estimated_duration_seconds,
            )
            # Bounded concurrency lets a multi-call batch spread across fixed
            # per-thread slot locks while preserving thread-level exclusivity by
            # default.
            lock = _lock_for_call(
                tool,
                conversation_id=deps.conversation_id,
                deferred_count=len(call.ctx.deps.durable_deferrals),
            )
            await defer_durable_job(
                tool,
                task_id=task_id,
                thread_id=deps.conversation_id,
                args=tool_args,
                lock=lock,
            )
            call.ctx.deps.durable_deferrals[call.tool_call_id] = DurableDeferral(
                task_id=task_id,
                tool_name=tool.tool_name,
            )
            label = task_label(tool.tool_name, tool_args)
            writer = get_stream_writer()
            writer(
                {
                    "chunk": background_task_started_event(
                        task_id=task_id,
                        tool_name=tool.tool_name,
                        estimated_duration_seconds=tool.estimated_duration_seconds,
                        label=label,
                    ).model_dump(by_alias=True, mode="json", exclude_none=True),
                },
            )
            raise CallDeferred

        return wrapper

    return decorator


@dataclass(frozen=True)
class _DurableDeps:
    """The identity a durable dispatch resolved."""

    conversation_id: UUID
    user_id: UUID


def _require_durable_deps(deps: DurableIdentity) -> _DurableDeps:
    if deps.conversation_id is None:
        msg = "durable_tool requires conversation_id on the agent's deps"
        raise RuntimeError(msg)
    if deps.user_id is None:
        msg = "durable_tool requires user_id on the agent's deps"
        raise RuntimeError(msg)
    return _DurableDeps(conversation_id=deps.conversation_id, user_id=deps.user_id)


@dataclass(frozen=True)
class _Invocation:
    """The call a durable tool hands to the worker."""

    ctx: RunContext[DurableIdentity]
    tool_call_id: str
    tool_args: dict[str, Any]


def _lock_for_call(
    tool: DurableTool,
    *,
    conversation_id: UUID,
    deferred_count: int,
) -> str:
    if tool.max_concurrent_per_thread <= 1:
        return str(conversation_id)
    slot = deferred_count % tool.max_concurrent_per_thread
    return f"{conversation_id}:slot:{slot}"


def _parse_invocation(
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> _Invocation:
    if not args:
        msg = "durable_tool requires RunContext[DurableIdentity] as first argument"
        raise RuntimeError(msg)
    ctx = cast("RunContext[DurableIdentity]", args[0])
    tool_call_id = ctx.tool_call_id
    if not tool_call_id:
        msg = "durable_tool requires a tool_call_id to be answered on"
        raise RuntimeError(msg)
    return _Invocation(
        ctx=ctx,
        tool_call_id=tool_call_id,
        tool_args={
            "args": [_to_jsonable(v) for v in args[1:]],
            "kwargs": {k: _to_jsonable(v) for k, v in kwargs.items()},
        },
    )


_ANY_JSON: TypeAdapter[Any] = TypeAdapter(Any)


def _to_jsonable(value: Any) -> Any:
    return _ANY_JSON.dump_python(value, mode="json")


__all__ = [
    "DurableIdentity",
    "DurableOutcome",
    "HostStartedDurableToolError",
    "durable_tool",
]
