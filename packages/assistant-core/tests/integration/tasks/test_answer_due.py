"""Which durable task rows still owe their thread an answer."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import update
from tests.conftest import seed_thread

from assistant_core.persistence.models import BackgroundTask
from assistant_core.persistence.repositories.background_tasks import (
    BackgroundTaskRepository,
    NewBackgroundTask,
)
from assistant_core.platform.db import async_session_factory
from assistant_core.tasks.service import task_answer_is_due


@pytest.fixture
async def thread(db_cleaner: None, patch_app_db_engine: None) -> tuple[UUID, UUID]:
    del db_cleaner, patch_app_db_engine
    conversation_id, user_id = uuid4(), uuid4()
    await seed_thread(
        conversation_id=conversation_id,
        user_id=user_id,
        site_id="synthetic",
    )
    return conversation_id, user_id


async def _task_at(thread: tuple[UUID, UUID], status: str) -> None:
    conversation_id, user_id = thread
    repo = BackgroundTaskRepository(session_factory=async_session_factory)
    task_id = await repo.create(
        task=NewBackgroundTask(
            conversation_id=conversation_id,
            user_id=user_id,
            tool_name="crunch",
            tool_call_id="call_crunch",
            args={},
            estimated_duration_seconds=90,
            phase_overrides={},
        ),
    )
    async with async_session_factory() as session:
        await session.execute(
            update(BackgroundTask)
            .where(BackgroundTask.id == task_id)
            .values(status=status),
        )
        await session.commit()


async def _answer_is_due(thread: tuple[UUID, UUID]) -> bool:
    conversation_id, user_id = thread
    async with async_session_factory() as session:
        return await task_answer_is_due(session, conversation_id, user_id)


@pytest.mark.parametrize(
    ("status", "due"),
    [
        ("pending", True),
        ("running", True),
        ("result_ready", True),
        ("resuming", False),
        ("complete", False),
        ("failed", False),
    ],
)
async def test_a_task_owes_its_answer_until_a_completion_turn_takes_it(
    thread: tuple[UUID, UUID],
    status: str,
    due: bool,
) -> None:
    await _task_at(thread, status)

    assert await _answer_is_due(thread) is due


async def test_a_thread_with_no_task_owes_no_answer(
    thread: tuple[UUID, UUID],
) -> None:
    assert await _answer_is_due(thread) is False
