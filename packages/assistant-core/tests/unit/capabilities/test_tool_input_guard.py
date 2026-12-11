"""Streaming tool-argument circuit breaker stops runaway deltas before storage."""

from __future__ import annotations

import hashlib
import json

from pydantic_ai.messages import (
    FunctionToolResultEvent,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    ToolCallPart,
    ToolCallPartDelta,
    ToolReturnPart,
)

from assistant_core.capabilities.tool_input_guard import ToolInputStreamGuard


def _start(
    index: int, call_id: str, name: str = "build_strategy", args: str = ""
) -> PartStartEvent:
    return PartStartEvent(
        index=index,
        part=ToolCallPart(tool_name=name, tool_call_id=call_id, args=args),
    )


def _delta(index: int, call_id: str | None, text: str) -> PartDeltaEvent:
    return PartDeltaEvent(
        index=index,
        delta=ToolCallPartDelta(tool_call_id=call_id, args_delta=text),
    )


def _end(index: int, call_id: str, name: str = "build_strategy") -> PartEndEvent:
    return PartEndEvent(
        index=index,
        part=ToolCallPart(tool_name=name, tool_call_id=call_id, args="{}"),
    )


def test_normal_8kb_json_tool_call_passes() -> None:
    guard = ToolInputStreamGuard()
    payload = json.dumps(
        {"steps": [{"id": f"s{i}", "param": f"value-{i}"} for i in range(250)]}
    )
    assert len(payload) > 8_000

    assert guard.check(_start(0, "c1")) is None
    for offset in range(0, len(payload), 200):
        assert guard.check(_delta(0, "c1", payload[offset : offset + 200])) is None
    assert guard.check(_end(0, "c1")) is None
    assert guard.breach is None


def test_exceeding_max_chars_breaches() -> None:
    guard = ToolInputStreamGuard()
    assert guard.check(_start(0, "c1", name="get_record_types")) is None

    breach = None
    for i in range(400):
        digest = "".join(
            hashlib.sha256(f"{i}-{j}".encode()).hexdigest() for j in range(4)
        )
        chunk = json.dumps({f"k{i}": digest})
        breach = guard.check(_delta(0, "c1", chunk))
        if breach is not None:
            break

    assert breach is not None
    assert breach.tool_call_id == "c1"
    assert breach.tool_name == "get_record_types"
    assert breach.reason == "max_chars"
    assert breach.char_count > guard.max_chars
    assert guard.breach == breach


def test_whitespace_flood_past_min_repeat_chars_breaches() -> None:
    guard = ToolInputStreamGuard()
    assert guard.check(_start(0, "c1", name="get_record_types")) is None
    assert guard.check(_delta(0, "c1", '{"reason":"x"} ' + ("abc " * 600))) is None
    assert guard.check(_delta(0, "c1", " " * 1_000)) is None

    breach = guard.check(_delta(0, "c1", " \n" * 600))

    assert breach is not None
    assert breach.tool_call_id == "c1"
    assert breach.reason == "whitespace_flood"
    assert breach.char_count >= guard.min_repeat_chars


def test_repeated_128_char_block_past_min_repeat_chars_breaches() -> None:
    guard = ToolInputStreamGuard()
    block = ("(Call.) (Do it.) (I will invoke the function now.) " * 4)[:128]
    assert len(block) == 128

    assert guard.check(_start(0, "c1", name="get_record_types")) is None
    breach = None
    for _ in range(40):
        breach = guard.check(_delta(0, "c1", block))
        if breach is not None:
            break

    assert breach is not None
    assert breach.tool_call_id == "c1"
    assert breach.reason == "repeated_block"
    assert breach.char_count >= guard.min_repeat_chars


def test_concurrent_calls_are_tracked_independently_and_cleared_on_end() -> None:
    guard = ToolInputStreamGuard(max_chars=500)
    assert guard.check(_start(0, "c1", name="tool_a")) is None
    assert guard.check(_start(1, "c2", name="tool_b")) is None
    assert guard.check(_delta(0, "c1", "a" * 300)) is None
    assert guard.check(_delta(1, "c2", "b" * 300)) is None

    assert guard.check(_end(0, "c1", name="tool_a")) is None
    assert (
        guard.check(
            FunctionToolResultEvent(
                part=ToolReturnPart(tool_name="tool_a", content="ok", tool_call_id="c1")
            )
        )
        is None
    )

    # Reuse index/call safely and breach only c2 when it crosses 500
    assert guard.check(_start(0, "c3", name="tool_a")) is None
    assert guard.check(_delta(0, "c3", "c" * 300)) is None
    breach = guard.check(_delta(1, None, "b" * 250))

    assert breach is not None
    assert breach.tool_call_id == "c2"
    assert breach.tool_name == "tool_b"
