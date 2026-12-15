"""Turn cancellation for a thread.

Stop writes a request row that the worker running the turn polls. A worker
silent longer than the dead-heartbeat window reads nothing, so the job it
holds is released too.
"""

import asyncio
import time
from collections.abc import Sequence
from uuid import UUID

from pydantic_ai.ui.vercel_ai.response_types import (
    DoneChunk,
    FinishChunk,
    StartChunk,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from assistant_core.conversation.authz import get_visible_conversation
from assistant_core.conversation.event_writer import ChatEventWriter, append_chunk
from assistant_core.errors import TurnStillRunningError
from assistant_core.graph.stream_events import (
    task_completed_event,
    turn_stopped_event,
)
from assistant_core.persistence.models import ConversationEvent
from assistant_core.persistence.repositories.background_tasks import (
    STOPPED_BY_USER,
    BackgroundTaskRepository,
)
from assistant_core.persistence.repositories.chat_turn_cancellations import (
    ChatTurnCancellationRepository,
)
from assistant_core.persistence.repositories.conversation import ConversationRepository
from assistant_core.platform.db import async_session_factory
from assistant_core.tasks.maintenance import close_queued_turn, release_dead_turn

STOP_POLL_INTERVAL_SECONDS = 0.05
STOP_WAIT_TIMEOUT_SECONDS = 30.0


async def _open_turns(conversation_ids: Sequence[UUID]) -> dict[UUID, UUID]:
    """The turn each of these threads is still writing, keyed by thread.

    A thread whose newest chunk closes the stream is left out.
    """
    if not conversation_ids:
        return {}
    newest = (
        select(ConversationEvent)
        .where(
            ConversationEvent.conversation_id.in_(conversation_ids),
            ConversationEvent.task_id.is_(None),
        )
        .distinct(ConversationEvent.conversation_id)
        .order_by(ConversationEvent.conversation_id, ConversationEvent.id.desc())
    )
    async with async_session_factory() as session:
        rows = (await session.scalars(newest)).all()
    return {
        row.conversation_id: row.turn_id
        for row in rows
        if row.turn_id is not None and row.chunk.get("type") != "done"
    }


async def _last_start_turn(conversation_id: UUID) -> tuple[UUID, str] | None:
    """The turn id and message id of the newest turn that wrote a ``start`` chunk."""
    async with async_session_factory() as session:
        row = await session.scalar(
            select(ConversationEvent)
            .where(
                ConversationEvent.conversation_id == conversation_id,
                ConversationEvent.task_id.is_(None),
                ConversationEvent.turn_id.is_not(None),
                ConversationEvent.chunk["type"].astext == "start",
            )
            .order_by(ConversationEvent.id.desc())
            .limit(1),
        )
    if row is None or row.turn_id is None:
        return None
    message_id = row.chunk.get("messageId")
    resolved_id = (
        message_id if isinstance(message_id, str) and message_id else str(row.turn_id)
    )
    return row.turn_id, resolved_id


async def _close_stopped_durable_turn(conversation_id: UUID) -> None:
    """Close the parked assistant message after stopping its durable tasks."""
    target = await _last_start_turn(conversation_id)
    if target is None:
        return
    turn_id, message_id = target
    writer = ChatEventWriter(conversation_id=conversation_id, turn_id=turn_id)
    for chunk in (
        StartChunk(message_id=message_id),
        turn_stopped_event(),
        FinishChunk(finish_reason="stop"),
        DoneChunk(),
    ):
        await writer.write(
            chunk.model_dump(by_alias=True, mode="json", exclude_none=True),
        )


async def cancel_in_flight_turn(conversation_id: UUID) -> bool:
    """Ask the worker running the thread's newest turn to stop.

    When the turn already parked into durable background tasks, cancels all
    pending or running durable tasks for this thread and closes the open stream.
    Reports whether a turn or durable task was still in flight to cancel.
    """
    open_turns = await _open_turns([conversation_id])
    bg_repo = BackgroundTaskRepository(session_factory=async_session_factory)
    cancelled_tasks = await bg_repo.cancel_active_for_conversation(
        conversation_id=conversation_id,
    )
    for task in cancelled_tasks:
        await append_chunk(
            conversation_id=conversation_id,
            chunk=task_completed_event(
                task_id=task.id,
                status="failed",
                error=STOPPED_BY_USER,
            ).model_dump(by_alias=True, mode="json", exclude_none=True),
        )
    if conversation_id in open_turns:
        repo = ChatTurnCancellationRepository(session_factory=async_session_factory)
        await repo.request_cancel(
            conversation_id=conversation_id,
            turn_id=open_turns[conversation_id],
        )
        return True
    if not cancelled_tasks:
        return False
    await _close_stopped_durable_turn(conversation_id)
    return True


async def stop_turns_and_wait(
    conversation_ids: Sequence[UUID],
    *,
    timeout_seconds: float = STOP_WAIT_TIMEOUT_SECONDS,
) -> list[UUID]:
    """Stop every in-flight turn on these threads and wait for their workers.

    A worker appends to a thread until it reads the stop, so a caller that
    removes the thread waits for the closing chunk first. Reports the threads
    whose worker did not close its turn inside the window.
    """
    repo = ChatTurnCancellationRepository(session_factory=async_session_factory)
    open_turns = await _open_turns(conversation_ids)
    for conversation_id, turn_id in open_turns.items():
        await repo.request_cancel(conversation_id=conversation_id, turn_id=turn_id)
        await release_dead_turn(conversation_id)
        await close_queued_turn(conversation_id, turn_id)
    pending = list(open_turns)
    deadline = time.monotonic() + timeout_seconds
    while pending and time.monotonic() < deadline:
        await asyncio.sleep(STOP_POLL_INTERVAL_SECONDS)
        pending = list(await _open_turns(pending))
    return pending


async def stop_turns_before_delete(
    conversation_ids: Sequence[UUID],
    *,
    timeout_seconds: float = STOP_WAIT_TIMEOUT_SECONDS,
) -> None:
    """Stop the turn of every thread a delete removes, and wait for each worker.

    A worker appends to a thread until it reads the stop; removing the row
    under it breaks every write that follows.
    """
    still_running = await stop_turns_and_wait(
        conversation_ids,
        timeout_seconds=timeout_seconds,
    )
    if still_running:
        raise TurnStillRunningError(still_running[0])


async def turn_is_cancelled(*, conversation_id: UUID, turn_id: UUID) -> bool:
    """Whether a stop has been requested for one turn."""
    repo = ChatTurnCancellationRepository(session_factory=async_session_factory)
    return await repo.is_cancelled(conversation_id=conversation_id, turn_id=turn_id)


async def cancel_active_turn(
    session: AsyncSession,
    *,
    conversation_id: UUID,
    user_id: UUID,
) -> None:
    """Stop the caller's own thread, and release the job if its worker is gone."""
    await get_visible_conversation(
        ConversationRepository(session),
        conversation_id,
        user_id,
    )
    if await cancel_in_flight_turn(conversation_id):
        await release_dead_turn(conversation_id)
