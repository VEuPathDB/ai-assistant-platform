"""Streaming circuit breaker for runaway tool-call argument deltas."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic_ai.messages import (
    FunctionToolResultEvent,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    ToolCallPart,
    ToolCallPartDelta,
)

type ToolInputBreachReason = Literal["max_chars", "whitespace_flood", "repeated_block"]


@dataclass(frozen=True)
class ToolInputBreach:
    """Details of a tool-argument stream halted before storage."""

    tool_call_id: str
    tool_name: str
    reason: ToolInputBreachReason
    char_count: int

    @property
    def message(self) -> str:
        return (
            f"Stopped {self.tool_name}: tool arguments tripped {self.reason} "
            f"at {self.char_count} characters."
        )

    @property
    def user_reply(self) -> str:
        return (
            f"I stopped this turn: {self.tool_name} produced runaway tool "
            "arguments before the call could run. Send your message again to retry."
        )


def _as_text(args: str | dict[str, Any] | None) -> str:
    if args is None:
        return ""
    return args if isinstance(args, str) else json.dumps(args)


_COMPACT_CHUNKS = 32


@dataclass
class _CallBuffer:
    tool_call_id: str
    tool_name: str
    chunks: list[str] = field(default_factory=list)
    length: int = 0

    def append(self, fragment: str) -> str:
        if not fragment:
            return ""
        self.chunks.append(fragment)
        self.length += len(fragment)
        if len(self.chunks) > _COMPACT_CHUNKS:
            self.chunks = ["".join(self.chunks)]
        return self.chunks[0] if len(self.chunks) == 1 else "".join(self.chunks)


@dataclass
class ToolInputStreamGuard:
    """Inspects streaming tool-argument deltas and stops runaway calls early."""

    max_chars: int = 32_768
    min_repeat_chars: int = 4_096
    whitespace_run_limit: int = 2_048
    repeat_window: int = 128
    repeat_threshold: int = 4
    _by_id: dict[str, _CallBuffer] = field(default_factory=dict, init=False, repr=False)
    _index_to_id: dict[int, str] = field(default_factory=dict, init=False, repr=False)
    _breach: ToolInputBreach | None = field(default=None, init=False, repr=False)

    @property
    def breach(self) -> ToolInputBreach | None:
        return self._breach

    def check(self, event: object) -> ToolInputBreach | None:
        """Inspect one stream event; return the breach once triggered, else ``None``."""
        if self._breach is not None:
            return self._breach
        match event:
            case PartStartEvent(index=index, part=ToolCallPart() as part):
                started = self._start_call(
                    index, part.tool_call_id, part.tool_name or ""
                )
                return self._feed(started, _as_text(part.args))
            case PartDeltaEvent(index=index, delta=ToolCallPartDelta() as delta):
                resolved = self._resolve_call(index, delta.tool_call_id)
                return (
                    None
                    if resolved is None
                    else self._feed(resolved, _as_text(delta.args_delta))
                )
            case PartEndEvent(index=index, part=ToolCallPart() as part):
                self._clear_call(part.tool_call_id, index=index)
            case FunctionToolResultEvent() as result_event:
                self._clear_call(result_event.tool_call_id)
            case _:
                pass
        return None

    def _start_call(self, index: int, call_id: str, tool_name: str) -> _CallBuffer:
        buf = self._by_id.get(call_id)
        if buf is None:
            buf = _CallBuffer(tool_call_id=call_id, tool_name=tool_name)
            self._by_id[call_id] = buf
        elif tool_name and not buf.tool_name:
            buf.tool_name = tool_name
        self._index_to_id[index] = call_id
        return buf

    def _resolve_call(self, index: int, call_id: str | None) -> _CallBuffer | None:
        resolved_id = call_id or self._index_to_id.get(index)
        if not resolved_id:
            return None
        return self._start_call(index, resolved_id, "")

    def _clear_call(self, call_id: str, *, index: int | None = None) -> None:
        self._by_id.pop(call_id, None)
        if index is not None and self._index_to_id.get(index) == call_id:
            self._index_to_id.pop(index, None)
        else:
            stale = [idx for idx, cid in self._index_to_id.items() if cid == call_id]
            for idx in stale:
                self._index_to_id.pop(idx, None)

    def _feed(self, buf: _CallBuffer, fragment: str) -> ToolInputBreach | None:
        if not fragment:
            return None
        text = buf.append(fragment)
        reason = self._classify(text, buf.length)
        if reason is None:
            return None
        self._breach = ToolInputBreach(
            tool_call_id=buf.tool_call_id,
            tool_name=buf.tool_name or "tool_call",
            reason=reason,
            char_count=buf.length,
        )
        return self._breach

    def _classify(self, text: str, length: int) -> ToolInputBreachReason | None:
        if length > self.max_chars:
            return "max_chars"
        if length < self.min_repeat_chars:
            return None
        if (
            self.whitespace_run_limit > 0
            and length >= self.whitespace_run_limit
            and not text[-self.whitespace_run_limit :].strip()
        ):
            return "whitespace_flood"
        tail = text[-self.min_repeat_chars :]
        if self.repeat_window > 0 and len(tail) >= self.repeat_window:
            needle = tail[-self.repeat_window :]
            if tail.count(needle) >= self.repeat_threshold:
                return "repeated_block"
        return None


__all__ = ["ToolInputBreach", "ToolInputBreachReason", "ToolInputStreamGuard"]
