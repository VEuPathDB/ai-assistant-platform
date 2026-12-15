"""Reads and writes on the durable-task row.

A worker holds no long-lived session, so every transition opens its own unit
of work through the factory the caller supplies.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select, text, update

from assistant_core.persistence.models import BackgroundTask
from assistant_core.platform.db import DBSessionFactory

STOPPED_BY_USER = "Stopped by user"

ACTIVE_TASK_STATES = ("pending", "running", "resuming", "result_ready")
"""The statuses of a task the worker has not finished with."""

REPORTED_TASK_STATES = ("result_ready", "resuming", "complete", "failed")
"""The statuses of a task whose outcome the row already records."""

ANSWER_DUE_TASK_STATES = ("pending", "running", "result_ready")
"""The statuses of a task whose answer no completion turn has taken yet."""


class TaskOutcome(BaseModel):
    """The outcome one finished ``background_tasks`` row records."""

    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    status: str
    tool_call_id: str | None
    result: dict[str, Any] = Field(default_factory=dict)
    error: str = ""

    @field_validator("result", mode="before")
    @classmethod
    def _absent_result_is_empty(cls, value: object) -> object:
        return {} if value is None else value

    @field_validator("error", mode="before")
    @classmethod
    def _absent_error_is_empty(cls, value: object) -> object:
        return "" if value is None else value

    @property
    def failed(self) -> bool:
        """Whether the tool reported a failure rather than a result."""
        return self.status == "failed"

    @property
    def host_started(self) -> bool:
        """Whether a host started the task, so no call waits on its outcome."""
        return self.tool_call_id is None


class NewBackgroundTask(BaseModel):
    """The durable task a turn or a host defers, as the row records it.

    ``phase_overrides`` is the deferring turn's per-role picks, so the turn
    that answers the call resolves the same models. A host-started task has
    no ``tool_call_id``, because no call waits on it.
    """

    model_config = ConfigDict(frozen=True)

    conversation_id: UUID
    user_id: UUID
    tool_name: str
    tool_call_id: str | None
    args: dict[str, Any]
    estimated_duration_seconds: int
    phase_overrides: dict[str, Any]


class BackgroundTaskRepository:
    """Create and transition ``background_tasks`` rows."""

    def __init__(self, *, session_factory: DBSessionFactory) -> None:
        self._session_factory = session_factory

    async def create(self, *, task: NewBackgroundTask) -> UUID:
        task_id = uuid4()
        async with self._session_factory() as session:
            session.add(
                BackgroundTask(
                    id=task_id,
                    status="pending",
                    **task.model_dump(),
                )
            )
            await session.commit()
        return task_id

    async def delete(self, *, task_id: UUID) -> None:
        """Remove a task row the queue never accepted a job for.

        A row past ``pending`` stays: its chunks and its progress rows point at
        it with ``ondelete="CASCADE"``.
        """
        async with self._session_factory() as session:
            await session.execute(
                delete(BackgroundTask).where(
                    BackgroundTask.id == task_id,
                    BackgroundTask.status == "pending",
                )
            )
            await session.commit()

    async def get(self, *, task_id: UUID) -> BackgroundTask | None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(BackgroundTask).where(BackgroundTask.id == task_id)
            )
            return result.scalar_one_or_none()

    async def list_active_for_conversation(
        self,
        *,
        conversation_id: UUID,
    ) -> list[BackgroundTask]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(BackgroundTask)
                .where(BackgroundTask.conversation_id == conversation_id)
                .where(BackgroundTask.status.in_(ACTIVE_TASK_STATES))
            )
            return list(result.scalars().all())

    async def reported_outcomes(
        self,
        *,
        task_ids: Sequence[UUID],
    ) -> dict[UUID, TaskOutcome]:
        """Each named task's outcome, for the tasks that already report one."""
        if not task_ids:
            return {}
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(BackgroundTask).where(
                    BackgroundTask.id.in_(list(task_ids)),
                    BackgroundTask.status.in_(REPORTED_TASK_STATES),
                ),
            )
            outcomes = [TaskOutcome.model_validate(row) for row in rows]
        return {outcome.id: outcome for outcome in outcomes}

    async def mark_running(self, *, task_id: UUID) -> UUID | None:
        async with self._session_factory() as session:
            owner = await session.scalar(
                update(BackgroundTask)
                .where(
                    BackgroundTask.id == task_id,
                    BackgroundTask.status == "pending",
                )
                .values(status="running", started_at=datetime.now(UTC))
                .returning(BackgroundTask.user_id)
            )
            await session.commit()
        return owner

    async def mark_result_ready(
        self,
        *,
        task_id: UUID,
        result: dict[str, Any],
    ) -> bool:
        async with self._session_factory() as session:
            updated = await session.scalar(
                update(BackgroundTask)
                .where(
                    BackgroundTask.id == task_id,
                    BackgroundTask.status.in_(("pending", "running")),
                )
                .values(status="result_ready", result=result)
                .returning(BackgroundTask.id)
            )
            await session.commit()
        return updated is not None

    async def mark_resuming(self, *, task_id: UUID) -> None:
        await self._set_values(task_id, status="resuming")

    async def mark_complete(self, *, task_id: UUID) -> None:
        await self._set_values(
            task_id,
            status="complete",
            completed_at=datetime.now(UTC),
        )

    async def mark_failed(self, *, task_id: UUID, error: str) -> None:
        await self._set_values(
            task_id,
            status="failed",
            error=error,
            completed_at=datetime.now(UTC),
        )

    async def mark_failed_if_active(self, *, task_id: UUID, error: str) -> bool:
        async with self._session_factory() as session:
            updated = await session.scalar(
                update(BackgroundTask)
                .where(
                    BackgroundTask.id == task_id,
                    BackgroundTask.status.in_(("pending", "running")),
                )
                .values(
                    status="failed",
                    error=error,
                    completed_at=datetime.now(UTC),
                )
                .returning(BackgroundTask.id)
            )
            await session.commit()
        return updated is not None

    async def is_cancelled(self, *, task_id: UUID) -> bool:
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(BackgroundTask.status, BackgroundTask.error).where(
                        BackgroundTask.id == task_id
                    )
                )
            ).one_or_none()
        return row is not None and row[0] == "failed" and row[1] == STOPPED_BY_USER

    async def cancel_active_for_conversation(
        self,
        *,
        conversation_id: UUID,
    ) -> list[BackgroundTask]:
        """Stop pending and running tasks on this conversation and close finished siblings."""
        now = datetime.now(UTC)
        async with self._session_factory() as session:
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"durable_claim:{conversation_id}"},
            )
            await session.execute(
                update(BackgroundTask)
                .where(
                    BackgroundTask.conversation_id == conversation_id,
                    BackgroundTask.tool_call_id.is_not(None),
                    BackgroundTask.status == "result_ready",
                )
                .values(status="complete", completed_at=now)
            )
            cancelled = list(
                (
                    await session.scalars(
                        update(BackgroundTask)
                        .where(
                            BackgroundTask.conversation_id == conversation_id,
                            BackgroundTask.tool_call_id.is_not(None),
                            BackgroundTask.status.in_(("pending", "running")),
                        )
                        .values(
                            status="failed",
                            error=STOPPED_BY_USER,
                            completed_at=now,
                        )
                        .returning(BackgroundTask)
                    )
                ).all()
            )
            await session.commit()
        return cancelled

    async def _set_values(self, task_id: UUID, **values: Any) -> None:
        async with self._session_factory() as session:
            await session.execute(
                update(BackgroundTask)
                .where(BackgroundTask.id == task_id)
                .values(**values)
            )
            await session.commit()


__all__ = [
    "ACTIVE_TASK_STATES",
    "ANSWER_DUE_TASK_STATES",
    "REPORTED_TASK_STATES",
    "STOPPED_BY_USER",
    "BackgroundTaskRepository",
    "NewBackgroundTask",
    "TaskOutcome",
]
