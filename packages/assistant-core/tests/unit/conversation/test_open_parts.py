"""A turn that ends early closes every part it left open."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from assistant_core.conversation.open_parts import OpenParts, close_open_parts

_STOPPED = "Stopped by the user."


def _seen(*chunks: dict[str, Any]) -> OpenParts:
    parts = OpenParts()
    for chunk in chunks:
        parts.observe(chunk)
    return parts


def test_an_open_text_part_is_closed_with_its_end() -> None:
    parts = _seen(
        {"type": "text-start", "id": "t1"},
        {"type": "text-delta", "id": "t1", "delta": "half"},
    )

    assert parts.closing_chunks(_STOPPED) == [{"type": "text-end", "id": "t1"}]


def test_an_open_reasoning_part_is_closed_with_its_end() -> None:
    parts = _seen({"type": "reasoning-start", "id": "r1"})

    assert parts.closing_chunks(_STOPPED) == [{"type": "reasoning-end", "id": "r1"}]


def test_an_open_tool_call_is_closed_with_an_error() -> None:
    parts = _seen({"type": "tool-input-start", "toolCallId": "c1", "toolName": "x"})

    assert parts.closing_chunks(_STOPPED) == [
        {"type": "tool-output-error", "toolCallId": "c1", "errorText": _STOPPED},
    ]


def test_closed_parts_need_no_closing() -> None:
    parts = _seen(
        {"type": "text-start", "id": "t1"},
        {"type": "text-end", "id": "t1"},
        {"type": "reasoning-start", "id": "r1"},
        {"type": "reasoning-end", "id": "r1"},
        {"type": "tool-input-available", "toolCallId": "c1", "toolName": "x"},
        {"type": "tool-output-available", "toolCallId": "c1", "output": 1},
        {"type": "tool-input-start", "toolCallId": "c2", "toolName": "x"},
        {"type": "tool-approval-request", "toolCallId": "c2", "approvalId": "a"},
    )

    assert parts.closing_chunks(_STOPPED) == []


def test_parts_are_closed_in_the_order_they_opened() -> None:
    parts = _seen(
        {"type": "reasoning-start", "id": "r1"},
        {"type": "tool-input-start", "toolCallId": "c1", "toolName": "x"},
        {"type": "text-start", "id": "t1"},
    )

    assert [chunk["type"] for chunk in parts.closing_chunks(_STOPPED)] == [
        "reasoning-end",
        "tool-output-error",
        "text-end",
    ]


def test_a_text_part_and_a_call_may_share_an_id() -> None:
    parts = _seen(
        {"type": "text-start", "id": "same"},
        {"type": "tool-input-start", "toolCallId": "same", "toolName": "x"},
        {"type": "tool-output-available", "toolCallId": "same", "output": 1},
    )

    assert parts.closing_chunks(_STOPPED) == [{"type": "text-end", "id": "same"}]


class _Recorder:
    def __init__(self) -> None:
        self.conversation_id = uuid4()
        self.turn_id = uuid4()
        self.chunks: list[dict[str, Any]] = []

    async def write(self, chunk: dict[str, Any]) -> int:
        self.chunks.append(chunk)
        return len(self.chunks)


async def test_closing_writes_each_closing_chunk_once() -> None:
    parts = _seen(
        {"type": "text-start", "id": "t1"},
        {"type": "tool-input-start", "toolCallId": "c1", "toolName": "x"},
    )
    writer = _Recorder()

    await close_open_parts(writer, parts, _STOPPED)
    await close_open_parts(writer, parts, _STOPPED)

    assert writer.chunks == [
        {"type": "text-end", "id": "t1"},
        {"type": "tool-output-error", "toolCallId": "c1", "errorText": _STOPPED},
    ]
