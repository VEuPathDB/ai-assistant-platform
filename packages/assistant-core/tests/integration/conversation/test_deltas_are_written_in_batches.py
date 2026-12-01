"""A streamed reply reaches the log as a few rows, whole and in order."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic_ai.ui.vercel_ai.response_types import (
    DataChunk,
    DoneChunk,
    StartChunk,
    TextDeltaChunk,
    TextEndChunk,
    TextStartChunk,
)
from sqlalchemy import select
from tests.conftest import seed_thread
from tests.synthetic import dump_chunk

from assistant_core.conversation.event_stream import fetch_snapshot_chunks
from assistant_core.conversation.event_writer import ChatEventWriter
from assistant_core.conversation.ui_message_reducer import reduce_chunks
from assistant_core.persistence.models import ConversationEvent
from assistant_core.platform.db import async_session_factory

pytestmark = pytest.mark.usefixtures("patch_app_db_engine", "db_cleaner")

_LONG_WINDOW = 60.0
_TOKENS = [f"tok{index} " for index in range(400)]


async def _thread() -> UUID:
    thread = uuid4()
    await seed_thread(conversation_id=thread, user_id=uuid4(), site_id="plasmodb")
    return thread


async def _logged(thread: UUID) -> list[dict[str, Any]]:
    async with async_session_factory() as session:
        rows = await session.scalars(
            select(ConversationEvent.chunk)
            .where(ConversationEvent.conversation_id == thread)
            .order_by(ConversationEvent.id),
        )
        return list(rows.all())


def _writer(thread: UUID) -> ChatEventWriter:
    return ChatEventWriter(
        conversation_id=thread,
        turn_id=uuid4(),
        delta_window_seconds=_LONG_WINDOW,
    )


async def test_a_streamed_reply_is_one_delta_row_with_its_whole_text() -> None:
    thread = await _thread()
    async with _writer(thread) as writer:
        await writer.write(dump_chunk(StartChunk(message_id="m1")))
        await writer.write(dump_chunk(TextStartChunk(id="t1")))
        for token in _TOKENS:
            await writer.write(dump_chunk(TextDeltaChunk(id="t1", delta=token)))
        await writer.write(dump_chunk(TextEndChunk(id="t1")))
        await writer.write(dump_chunk(DoneChunk()))

    rows = await _logged(thread)
    assert [row["type"] for row in rows] == [
        "start",
        "text-start",
        "text-delta",
        "text-end",
        "done",
    ]
    assert rows[2]["delta"] == "".join(_TOKENS)


async def test_a_data_chunk_between_deltas_keeps_its_place() -> None:
    thread = await _thread()
    async with _writer(thread) as writer:
        await writer.write(dump_chunk(TextStartChunk(id="t1")))
        await writer.write(dump_chunk(TextDeltaChunk(id="t1", delta="one ")))
        await writer.write(dump_chunk(TextDeltaChunk(id="t1", delta="two ")))
        await writer.write(
            dump_chunk(DataChunk(type="data-turn-status", data={"label": "x"})),
        )
        await writer.write(dump_chunk(TextDeltaChunk(id="t1", delta="three")))
        await writer.write(dump_chunk(TextEndChunk(id="t1")))

    rows = await _logged(thread)
    assert [(row["type"], row.get("delta")) for row in rows] == [
        ("text-start", None),
        ("text-delta", "one two "),
        ("data-turn-status", None),
        ("text-delta", "three"),
        ("text-end", None),
    ]


async def test_the_snapshot_rebuilds_the_same_text_from_batched_rows() -> None:
    thread = await _thread()
    async with _writer(thread) as writer:
        await writer.write(dump_chunk(StartChunk(message_id="m1")))
        await writer.write(dump_chunk(TextStartChunk(id="t1")))
        for token in _TOKENS:
            await writer.write(dump_chunk(TextDeltaChunk(id="t1", delta=token)))
        await writer.write(dump_chunk(TextEndChunk(id="t1")))
        await writer.write(dump_chunk(DoneChunk()))

    snapshot = await fetch_snapshot_chunks(thread)
    message = reduce_chunks(snapshot.chunks, default_message_id="m1")
    assert [part["text"] for part in message["parts"]] == ["".join(_TOKENS)]


async def test_closing_the_writer_writes_the_held_delta() -> None:
    thread = await _thread()
    async with _writer(thread) as writer:
        await writer.write(dump_chunk(TextStartChunk(id="t1")))
        await writer.write(dump_chunk(TextDeltaChunk(id="t1", delta="cut ")))
        await writer.write(dump_chunk(TextDeltaChunk(id="t1", delta="short")))
        assert [row["type"] for row in await _logged(thread)] == ["text-start"]

    rows = await _logged(thread)
    assert [(row["type"], row.get("delta")) for row in rows] == [
        ("text-start", None),
        ("text-delta", "cut short"),
    ]


async def test_a_cancelled_turn_writes_the_delta_it_held() -> None:
    thread = await _thread()
    stalled = asyncio.Event()

    async def _turn() -> None:
        async with _writer(thread) as writer:
            await writer.write(dump_chunk(TextStartChunk(id="t1")))
            await writer.write(dump_chunk(TextDeltaChunk(id="t1", delta="stopped")))
            stalled.set()
            await asyncio.Event().wait()

    turn = asyncio.create_task(_turn())
    await stalled.wait()
    turn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn

    rows = await _logged(thread)
    assert [(row["type"], row.get("delta")) for row in rows] == [
        ("text-start", None),
        ("text-delta", "stopped"),
    ]


async def test_a_delta_is_written_when_its_window_elapses() -> None:
    thread = await _thread()
    writer = ChatEventWriter(
        conversation_id=thread,
        turn_id=uuid4(),
        delta_window_seconds=0.05,
    )
    await writer.write(dump_chunk(TextStartChunk(id="t1")))
    await writer.write(dump_chunk(TextDeltaChunk(id="t1", delta="idle")))
    await asyncio.sleep(1.0)

    rows = await _logged(thread)
    assert [(row["type"], row.get("delta")) for row in rows] == [
        ("text-start", None),
        ("text-delta", "idle"),
    ]


async def test_a_text_end_s_mark_survives_the_snapshot() -> None:
    thread = await _thread()
    mark = {"host": {"withdrawn": True}}
    async with _writer(thread) as writer:
        await writer.write(dump_chunk(StartChunk(message_id="m1")))
        await writer.write(dump_chunk(TextStartChunk(id="t1")))
        await writer.write(dump_chunk(TextDeltaChunk(id="t1", delta="draft")))
        await writer.write(
            dump_chunk(TextEndChunk(id="t1", provider_metadata=mark)),
        )
        await writer.write(dump_chunk(DoneChunk()))

    snapshot = await fetch_snapshot_chunks(thread)
    message = reduce_chunks(snapshot.chunks, default_message_id="m1")
    assert message["parts"] == [
        {"type": "text", "text": "draft", "providerMetadata": mark, "state": "done"},
    ]
