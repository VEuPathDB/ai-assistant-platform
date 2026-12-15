"""One durable tool, declared once.

The decorator that defers the call, the job the worker consumes and the body
that runs on the worker all read one declaration, so the three names cannot
drift apart.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from assistant_core.graph.durable import (
    DURABLE_TOOLS,
    ChunkBuilder,
    DurableToolSpec,
    register_durable_tool,
)
from assistant_core.graph.tool_summary import truncate_summary
from assistant_core.tasks.names import durable_job_name

type DurableToolImpl = Callable[..., Awaitable[Any]]
type LabelBuilder = Callable[[Mapping[str, Any]], str | None]


@dataclass(frozen=True, kw_only=True)
class DurableTool:
    """A durable tool's name, its budget and the chunks its result carries.

    A host-started tool is started by the host with ``start_host_task``, never
    by a model call, so no turn waits on it and the thread never hears of it.
    """

    tool_name: str
    estimated_duration_seconds: int
    chunks_from_result: ChunkBuilder | None = None
    label_from_args: LabelBuilder | None = None
    host_started: bool = False
    max_concurrent_per_thread: int = 1

    def __post_init__(self) -> None:
        if self.max_concurrent_per_thread < 1:
            msg = "max_concurrent_per_thread must be at least 1"
            raise ValueError(msg)

    @property
    def job_name(self) -> str:
        """The procrastinate job this tool defers."""
        return durable_job_name(self.tool_name)


class UndeclaredDurableToolError(LookupError):
    """A registration names a tool ``declare_durable_tool`` did not return."""

    def __init__(self, tool_name: str, declared: tuple[str, ...]) -> None:
        super().__init__(
            f"durable tool {tool_name!r} is not declared here: pass the value "
            "declare_durable_tool() returned, so the decorator, the job and "
            f"the worker share one name; declared: {list(declared)}",
        )
        self.tool_name = tool_name
        self.declared = declared


class DuplicateDurableToolError(ValueError):
    """Two declarations claim one tool name."""

    def __init__(self, tool_name: str) -> None:
        super().__init__(f"durable tool already declared: {tool_name}")
        self.tool_name = tool_name


_DECLARED: dict[str, DurableTool] = {}
_IMPLS: dict[str, DurableToolImpl] = {}


def declare_durable_tool(
    *,
    tool_name: str,
    estimated_duration_seconds: int,
    chunks_from_result: ChunkBuilder | None = None,
    label_from_args: LabelBuilder | None = None,
    host_started: bool = False,
    max_concurrent_per_thread: int = 1,
) -> DurableTool:
    """Declare one durable tool and return the value everything else reads.

    ``chunks_from_result`` builds the chat-visible chunks the tool's result
    carries. It runs on the turn that delivers the worker's answer.
    """
    if tool_name in _DECLARED:
        raise DuplicateDurableToolError(tool_name)
    tool = DurableTool(
        tool_name=tool_name,
        estimated_duration_seconds=estimated_duration_seconds,
        chunks_from_result=chunks_from_result,
        label_from_args=label_from_args,
        host_started=host_started,
        max_concurrent_per_thread=max_concurrent_per_thread,
    )
    _DECLARED[tool_name] = tool
    register_durable_tool(
        DurableToolSpec(
            tool_name=tool.tool_name,
            estimated_duration_seconds=tool.estimated_duration_seconds,
            chunks_from_result=tool.chunks_from_result,
        ),
    )
    return tool


class _StoredArgs(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    call_kwargs: dict[str, Any] = Field(alias="kwargs", default_factory=dict)


def task_label(tool_name: str, stored_args: Mapping[str, Any]) -> str | None:
    """Normalized per-task label derived from a durable call's stored kwargs."""
    tool = _DECLARED.get(tool_name)
    if tool is None or tool.label_from_args is None:
        return None
    call_kwargs = _StoredArgs.model_validate(stored_args).call_kwargs
    raw = tool.label_from_args(call_kwargs)
    if raw is None:
        return None
    cleaned = truncate_summary(raw)
    return cleaned or None


def require_declared(tool: DurableTool) -> DurableTool:
    """The declaration this value names. Raises when it names none."""
    if _DECLARED.get(tool.tool_name) != tool:
        raise UndeclaredDurableToolError(tool.tool_name, tuple(_DECLARED))
    return tool


def register_durable_impl(tool: DurableTool, impl: DurableToolImpl) -> None:
    """Bind the worker-side body of a declared durable tool."""
    require_declared(tool)
    _IMPLS[tool.tool_name] = impl


def durable_impl(tool_name: str) -> DurableToolImpl | None:
    """The worker-side body registered for a tool name in this process."""
    return _IMPLS.get(tool_name)


def is_host_started(tool_name: str) -> bool:
    """Whether the tool of this name is declared here as host-started."""
    found = _DECLARED.get(tool_name)
    return found is not None and found.host_started


def declared_durable_tools() -> tuple[DurableTool, ...]:
    """Every durable tool declared in this process."""
    return tuple(_DECLARED.values())


@contextmanager
def empty_durable_tools() -> Iterator[None]:
    """Declare into an empty registry, and put back what was declared."""
    declared = dict(_DECLARED)
    impls = dict(_IMPLS)
    specs = dict(DURABLE_TOOLS)
    _restore({}, {}, {})
    try:
        yield
    finally:
        _restore(declared, impls, specs)


def _restore(
    declared: dict[str, DurableTool],
    impls: dict[str, DurableToolImpl],
    specs: dict[str, DurableToolSpec],
) -> None:
    _DECLARED.clear()
    _DECLARED.update(declared)
    _IMPLS.clear()
    _IMPLS.update(impls)
    DURABLE_TOOLS.clear()
    DURABLE_TOOLS.update(specs)


__all__ = [
    "DuplicateDurableToolError",
    "DurableTool",
    "DurableToolImpl",
    "LabelBuilder",
    "UndeclaredDurableToolError",
    "declare_durable_tool",
    "declared_durable_tools",
    "durable_impl",
    "empty_durable_tools",
    "is_host_started",
    "register_durable_impl",
    "require_declared",
    "task_label",
]
