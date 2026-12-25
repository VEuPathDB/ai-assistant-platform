"""Consecutive deltas of one part reach the log as one row."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest

from assistant_core.conversation import event_writer
from assistant_core.conversation.delta_batch import DeltaBatch, merged_delta
from assistant_core.conversation.event_writer import ChatEventWriter

_LONG_WINDOW = 60.0


def _text(delta: str, part_id: str = "t1") -> dict[str, Any]:
    return {"type": "text-delta", "id": part_id, "delta": delta}


class _Clock:
    def __init__(self) -> None:
        self.at = 0.0

    def __call__(self) -> float:
        return self.at


def test_two_deltas_of_one_part_merge_into_one() -> None:
    assert merged_delta(_text("hel"), _text("lo")) == _text("hello")


def test_reasoning_deltas_merge_as_text_deltas_do() -> None:
    first = {"type": "reasoning-delta", "id": "r1", "delta": "a"}
    second = {"type": "reasoning-delta", "id": "r1", "delta": "b"}

    assert merged_delta(first, second) == {
        "type": "reasoning-delta",
        "id": "r1",
        "delta": "ab",
    }


def test_deltas_of_two_parts_do_not_merge() -> None:
    assert merged_delta(_text("a", "t1"), _text("b", "t2")) is None


def test_a_text_delta_and_a_reasoning_delta_do_not_merge() -> None:
    reasoning = {"type": "reasoning-delta", "id": "t1", "delta": "b"}

    assert merged_delta(_text("a"), reasoning) is None


def test_deltas_whose_other_fields_differ_do_not_merge() -> None:
    marked = {**_text("b"), "providerMetadata": {"host": {"k": 1}}}

    assert merged_delta(_text("a"), marked) is None


def test_tool_input_deltas_of_one_call_merge_into_one() -> None:
    clock = _Clock()
    batch = DeltaBatch(window_seconds=_LONG_WINDOW, now=clock)
    first = {"type": "tool-input-delta", "toolCallId": "c1", "inputTextDelta": "{"}
    second = {
        "type": "tool-input-delta",
        "toolCallId": "c1",
        "inputTextDelta": '"a":1}',
    }
    other = {"type": "tool-input-delta", "toolCallId": "c2", "inputTextDelta": "{"}

    assert batch.hold(first) is True
    assert batch.absorb(other) is False
    assert batch.absorb(second) is True
    assert batch.held == {
        "type": "tool-input-delta",
        "toolCallId": "c1",
        "inputTextDelta": '{"a":1}',
    }


def test_a_delta_inside_the_window_joins_the_held_one() -> None:
    clock = _Clock()
    batch = DeltaBatch(window_seconds=0.1, now=clock)
    batch.hold(_text("a"))
    clock.at = 0.05

    assert batch.absorb(_text("b")) is True
    assert batch.held == _text("ab")


def test_a_delta_after_the_window_starts_a_new_row() -> None:
    clock = _Clock()
    batch = DeltaBatch(window_seconds=0.1, now=clock)
    batch.hold(_text("a"))
    clock.at = 0.1

    assert batch.absorb(_text("b")) is False
    assert batch.held == _text("a")


@pytest.fixture
def logged(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every chunk the writer appended, with the database taken out."""
    rows: list[dict[str, Any]] = []

    async def _append(**kwargs: Any) -> int:
        rows.append(kwargs["chunk"])
        return len(rows)

    monkeypatch.setattr(event_writer, "append_chunk", _append)
    return rows


def _writer(window: float = _LONG_WINDOW) -> ChatEventWriter:
    return ChatEventWriter(
        conversation_id=uuid4(),
        turn_id=uuid4(),
        delta_window_seconds=window,
    )


async def test_the_writer_holds_deltas_until_another_chunk_arrives(
    logged: list[dict[str, Any]],
) -> None:
    writer = _writer()
    for chunk in (
        {"type": "text-start", "id": "t1"},
        _text("hel"),
        _text("lo"),
        {"type": "text-end", "id": "t1"},
    ):
        await writer.write(chunk)

    assert logged == [
        {"type": "text-start", "id": "t1"},
        _text("hello"),
        {"type": "text-end", "id": "t1"},
    ]


async def test_a_delta_of_another_part_writes_the_held_one_first(
    logged: list[dict[str, Any]],
) -> None:
    writer = _writer()
    for chunk in (_text("a", "t1"), _text("b", "t2"), _text("c", "t2")):
        await writer.write(chunk)
    await writer.flush()

    assert logged == [_text("a", "t1"), _text("bc", "t2")]


async def test_a_held_delta_returns_the_id_of_the_row_before_it(
    logged: list[dict[str, Any]],
) -> None:
    writer = _writer()
    start_id = await writer.write({"type": "start", "messageId": "m"})

    assert await writer.write(_text("a")) == start_id
    assert await writer.flush() == start_id + 1
    assert len(logged) == 2


async def test_leaving_the_writer_writes_the_held_delta(
    logged: list[dict[str, Any]],
) -> None:
    async with _writer() as writer:
        await writer.write(_text("a"))
        assert logged == []

    assert logged == [_text("a")]


async def test_the_held_delta_is_written_when_the_window_elapses(
    logged: list[dict[str, Any]],
) -> None:
    writer = _writer(window=0.01)
    await writer.write(_text("a"))
    await asyncio.sleep(0.2)

    assert logged == [_text("a")]


async def test_a_cancelled_turn_still_writes_its_held_delta(
    logged: list[dict[str, Any]],
) -> None:
    stalled = asyncio.Event()

    async def _turn() -> None:
        async with _writer() as writer:
            await writer.write(_text("partial"))
            stalled.set()
            await asyncio.Event().wait()

    turn = asyncio.create_task(_turn())
    await stalled.wait()
    turn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn

    assert logged == [_text("partial")]


async def test_a_write_cancelled_while_it_appends_still_lands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows: list[dict[str, Any]] = []
    entered = asyncio.Event()
    release = asyncio.Event()

    async def _slow_append(**kwargs: Any) -> int:
        entered.set()
        await release.wait()
        rows.append(kwargs["chunk"])
        return len(rows)

    monkeypatch.setattr(event_writer, "append_chunk", _slow_append)
    writer = _writer()
    await writer.write(_text("held"))
    write = asyncio.create_task(writer.write({"type": "text-end", "id": "t1"}))
    await entered.wait()
    write.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await write

    assert rows == [_text("held")]
    assert await writer.flush() == 1
