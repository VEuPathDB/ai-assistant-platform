from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any, Protocol, Self
from uuid import UUID

from sqlalchemy import select, text

from assistant_core.conversation.delta_batch import DeltaBatch
from assistant_core.conversation.empty_parts import EmptyPartGate
from assistant_core.conversation.ui_message_reducer import (
    USER_MESSAGE_CHUNK_TYPE,
    user_message_chunk,
)
from assistant_core.persistence.models import ConversationEvent
from assistant_core.platform.db import async_session_factory
from assistant_core.platform.logging import get_logger
from assistant_core.platform.metrics import TurnTimeline

logger = get_logger(__name__)

DELTA_WINDOW_SECONDS = 0.1


async def append_chunk(
    *,
    conversation_id: UUID,
    chunk: dict[str, Any],
    turn_id: UUID | None = None,
) -> int:
    """Append one chunk to a thread's log and broadcast its cursor.

    A chunk that belongs to no turn, such as a durable task's progress
    between turns, carries no ``turn_id``.
    """
    channel = f"conversation_events:{conversation_id}"
    async with async_session_factory() as session:
        row = ConversationEvent(
            conversation_id=conversation_id,
            turn_id=turn_id,
            chunk=chunk,
        )
        session.add(row)
        await session.flush()
        event_id = row.id
        await session.execute(
            text("SELECT pg_notify(:channel, :payload)"),
            {"channel": channel, "payload": str(event_id)},
        )
        await session.commit()
        return event_id


async def append_user_message_once(
    *,
    conversation_id: UUID,
    turn_id: UUID,
    message_id: UUID,
    parts: list[dict[str, Any]],
) -> int | None:
    """Append the user's envelope unless the log already carries that id.

    A client rebuilds its thread from the log, so one id names one message.
    A turn that replays a logged message adds nothing and returns ``None``.
    """
    async with async_session_factory() as session:
        logged = await session.scalar(
            select(ConversationEvent.id)
            .where(
                ConversationEvent.conversation_id == conversation_id,
                ConversationEvent.chunk["type"].astext == USER_MESSAGE_CHUNK_TYPE,
                ConversationEvent.chunk["message"]["id"].astext == str(message_id),
            )
            .limit(1),
        )
    if logged is not None:
        return None
    return await append_chunk(
        conversation_id=conversation_id,
        chunk=user_message_chunk(message_id=str(message_id), parts=parts),
        turn_id=turn_id,
    )


class ChatWriter(Protocol):
    """The chunk-sink contract ``run_turn`` drives. ``ChatEventWriter``
    persists to Postgres; devtools supply a console implementation."""

    conversation_id: UUID
    turn_id: UUID

    async def write(self, chunk: dict[str, Any]) -> int: ...


async def _uncancelled(write: Coroutine[Any, Any, None]) -> None:
    """Run the write to its end, even when the caller is cancelled meanwhile."""
    landing = asyncio.ensure_future(write)
    try:
        await asyncio.shield(landing)
    except asyncio.CancelledError:
        await asyncio.wait({landing})
        raise


class ChatEventWriter:
    """Persists each chunk of one turn as a row and broadcasts ``NOTIFY``.

    Deltas of one part inside ``delta_window_seconds`` share one row, and
    ``async with`` writes the held delta however the turn ends.
    """

    def __init__(
        self,
        *,
        conversation_id: UUID,
        turn_id: UUID,
        delta_window_seconds: float = DELTA_WINDOW_SECONDS,
    ) -> None:
        self.conversation_id = conversation_id
        self.turn_id = turn_id
        self.timeline = TurnTimeline()
        self._gate = EmptyPartGate()
        self._batch = DeltaBatch(window_seconds=delta_window_seconds)
        self._lock = asyncio.Lock()
        self._due: asyncio.Task[None] | None = None
        self._last_event_id = 0

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.flush()

    async def write(self, chunk: dict[str, Any]) -> int:
        """Append the chunk and return the event id of the last row written.

        A start chunk the gate holds, or a delta the writer holds, returns the
        id of the row before it.
        """
        async with self._lock:
            for admitted in self._gate.admit(chunk):
                self.timeline.observe(admitted)
                if self._batch.absorb(admitted):
                    continue
                await self._write_held()
                if self._batch.hold(admitted):
                    self._due = asyncio.create_task(self._flush_when_due())
                    continue
                await _uncancelled(self._land(admitted))
        return self._last_event_id

    async def flush(self) -> int:
        """Write the held delta, if any, and return the id of the last row written."""
        async with self._lock:
            await self._write_held()
        return self._last_event_id

    async def _flush_when_due(self) -> None:
        await asyncio.sleep(self._batch.window_seconds)
        self._due = None
        try:
            await self.flush()
        except Exception:
            logger.exception(
                "A held delta was not written; the next write retries it",
                conversation_id=str(self.conversation_id),
            )

    async def _write_held(self) -> None:
        held = self._batch.held
        if held is None:
            return
        if self._due is not None:
            self._due.cancel()
            self._due = None
        await _uncancelled(self._land_held(held))

    async def _land_held(self, held: dict[str, Any]) -> None:
        await self._land(held)
        self._batch.clear()

    async def _land(self, chunk: dict[str, Any]) -> None:
        self._last_event_id = await append_chunk(
            conversation_id=self.conversation_id,
            chunk=chunk,
            turn_id=self.turn_id,
        )
