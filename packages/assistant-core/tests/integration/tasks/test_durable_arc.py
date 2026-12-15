"""A durable call, end to end: the turn parks, the worker runs, the turn answers."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

import procrastinate
from procrastinate.testing import InMemoryConnector
from pydantic_ai.ui.vercel_ai.response_types import (
    DoneChunk,
    FinishChunk,
    StartChunk,
)
from sqlalchemy import select
from tests.integration.tasks.conftest import (
    AGAIN_PROMPT,
    CARRIED_TOKEN,
    CRUNCH_CALL_ID,
    CRUNCH_SECONDS,
    HOST_DURABLE_QUEUE,
    ONE_PROMPT,
    SIFT_CALL_ID,
    TWO_PROMPT,
    CarriedJobContext,
    DurableRuntime,
    WorkerRuns,
)
from tests.synthetic import dump_chunk

from assistant_core.conversation.cancellation import cancel_in_flight_turn
from assistant_core.conversation.event_writer import ChatEventWriter
from assistant_core.conversation.ui_message_reducer import open_message_of
from assistant_core.persistence.models import BackgroundTask, ConversationEvent
from assistant_core.persistence.repositories.background_tasks import (
    STOPPED_BY_USER,
    BackgroundTaskRepository,
    NewBackgroundTask,
)
from assistant_core.platform.db import async_session_factory
from assistant_core.tasks.completion_turn import (
    CompletionTurn,
    install_completion_turn,
)
from assistant_core.tasks.declaration import (
    DurableTool,
    empty_durable_tools,
    register_durable_impl,
)
from assistant_core.tasks.service import task_answer_is_due


def _deferred(queue: procrastinate.App) -> list[dict[str, Any]]:
    """Every job the queue holds, in the order it was deferred."""
    connector = queue.connector
    assert isinstance(connector, InMemoryConnector)
    return [connector.jobs[key] for key in sorted(connector.jobs)]


async def _run_deferred(queue: procrastinate.App, job: dict[str, Any]) -> None:
    """Run one deferred job the way the worker runs it."""
    await queue.tasks[job["task_name"]].func(**job["args"])


async def _tasks_of(conversation_id: UUID) -> list[BackgroundTask]:
    async with async_session_factory() as session:
        rows = await session.scalars(
            select(BackgroundTask)
            .where(BackgroundTask.conversation_id == conversation_id)
            .order_by(BackgroundTask.created_at),
        )
        return list(rows)


async def _chunks_of(conversation_id: UUID) -> list[dict[str, Any]]:
    async with async_session_factory() as session:
        rows = await session.scalars(
            select(ConversationEvent)
            .where(ConversationEvent.conversation_id == conversation_id)
            .order_by(ConversationEvent.id),
        )
        return [row.chunk for row in rows]


async def test_a_durable_call_writes_its_row_and_defers_its_job(
    durable_runtime: DurableRuntime,
    task_queue: procrastinate.App,
) -> None:
    await durable_runtime.run(ONE_PROMPT)

    tasks = await _tasks_of(durable_runtime.conversation_id)
    assert [task.tool_name for task in tasks] == ["crunch"]
    assert tasks[0].status == "pending"
    assert tasks[0].tool_call_id == CRUNCH_CALL_ID
    assert tasks[0].args == {"args": [], "kwargs": {"n": 2}}

    jobs = _deferred(task_queue)
    assert [job["task_name"] for job in jobs] == ["durable:crunch"]
    assert jobs[0]["queue_name"] == HOST_DURABLE_QUEUE
    assert jobs[0]["lock"] == str(durable_runtime.conversation_id)
    assert jobs[0]["args"]["task_id"] == str(tasks[0].id)
    assert jobs[0]["args"]["thread_id"] == str(
        durable_runtime.conversation_id,
    )


async def test_the_parked_turn_announces_the_task_and_suspends(
    durable_runtime: DurableRuntime,
) -> None:
    await durable_runtime.run(ONE_PROMPT)

    tasks = await _tasks_of(durable_runtime.conversation_id)
    started = [
        chunk
        for chunk in durable_runtime.chunks
        if chunk["type"] == "data-background-task-started"
    ]
    assert started == [
        {
            "type": "data-background-task-started",
            "data": {
                "taskId": str(tasks[0].id),
                "toolName": "crunch",
                "estimatedDurationSeconds": CRUNCH_SECONDS,
            },
        },
    ]


async def test_the_checkpoint_carries_the_call_the_turn_parked(
    durable_runtime: DurableRuntime,
) -> None:
    await durable_runtime.run(ONE_PROMPT)

    snapshot = await durable_runtime.graph.aget_state(
        {"configurable": {"thread_id": str(durable_runtime.conversation_id)}},
    )
    parked = snapshot.values["pending_durable_call"]

    assert [call.tool_call_id for call in parked.durable_calls] == [CRUNCH_CALL_ID]
    assert [call.durable_tool_name for call in parked.durable_calls] == ["crunch"]


async def test_the_worker_runs_the_body_and_the_turn_answers_with_its_result(
    durable_runtime: DurableRuntime,
    task_queue: procrastinate.App,
    worker_runs: WorkerRuns,
) -> None:
    await durable_runtime.run(ONE_PROMPT)
    durable_runtime.chunks.clear()

    await _run_deferred(task_queue, _deferred(task_queue)[0])

    tasks = await _tasks_of(durable_runtime.conversation_id)
    assert [call["tool"] for call in worker_runs.calls] == ["crunch"]
    assert worker_runs.calls[0]["kwargs"] == {"n": 2}
    assert worker_runs.calls[0]["task_id"] == tasks[0].id
    assert tasks[0].status == "complete"
    assert tasks[0].result == {"tool": "crunch", "counted": 2}
    texts = [
        chunk["delta"]
        for chunk in durable_runtime.chunks
        if chunk["type"] == "text-delta"
    ]
    assert "".join(texts) == (
        "Results: [{'status': 'success', 'result': {'tool': 'crunch', 'counted': 2}}]."
    )


async def test_the_thread_records_the_task_as_completed(
    durable_runtime: DurableRuntime,
    task_queue: procrastinate.App,
) -> None:
    await durable_runtime.run(ONE_PROMPT)

    await _run_deferred(task_queue, _deferred(task_queue)[0])

    completed = [
        chunk
        for chunk in await _chunks_of(durable_runtime.conversation_id)
        if chunk["type"] == "data-task-completed"
    ]
    tasks = await _tasks_of(durable_runtime.conversation_id)
    assert completed == [
        {
            "type": "data-task-completed",
            "data": {"taskId": str(tasks[0].id), "status": "success"},
        },
    ]


async def test_a_body_that_raises_fails_its_row_and_says_so_on_the_thread(
    durable_runtime: DurableRuntime,
    task_queue: procrastinate.App,
    worker_runs: WorkerRuns,
) -> None:
    worker_runs.fail_with = "the site did not answer"
    await durable_runtime.run(ONE_PROMPT)

    await _run_deferred(task_queue, _deferred(task_queue)[0])

    tasks = await _tasks_of(durable_runtime.conversation_id)
    assert tasks[0].status == "failed"
    assert tasks[0].error == "the site did not answer"
    completed = [
        chunk
        for chunk in await _chunks_of(durable_runtime.conversation_id)
        if chunk["type"] == "data-task-completed"
    ]
    assert completed[0]["data"]["status"] == "failed"
    assert completed[0]["data"]["error"] == "the site did not answer"


async def test_a_job_naming_a_tool_this_process_has_no_body_for_fails_the_row(
    durable_runtime: DurableRuntime,
    task_queue: procrastinate.App,
) -> None:
    await durable_runtime.run(ONE_PROMPT)
    job = _deferred(task_queue)[0]
    task_id = job["args"]["task_id"]

    # A worker process that registered no body for this tool.
    with empty_durable_tools():
        await _run_deferred(task_queue, job)

    repo = BackgroundTaskRepository(session_factory=async_session_factory)
    row = await repo.get(task_id=UUID(task_id))
    assert row is not None
    assert row.status == "failed"
    assert row.error == "unknown durable tool: crunch"


async def test_the_host_state_the_call_captured_is_restored_around_the_body(
    durable_runtime: DurableRuntime,
    task_queue: procrastinate.App,
    worker_runs: WorkerRuns,
    carried_job_context: CarriedJobContext,
) -> None:
    del carried_job_context
    await durable_runtime.run(ONE_PROMPT)
    job = _deferred(task_queue)[0]
    assert job["args"]["job_context"] == {"token": CARRIED_TOKEN}

    await _run_deferred(task_queue, job)

    # The body, and then the turn that answers its call.
    assert worker_runs.restored == [
        {"token": CARRIED_TOKEN},
        {"token": CARRIED_TOKEN},
    ]


async def test_two_calls_of_one_step_wait_for_the_last_task_to_report(
    durable_runtime: DurableRuntime,
    task_queue: procrastinate.App,
    worker_runs: WorkerRuns,
) -> None:
    await durable_runtime.run(TWO_PROMPT)
    # The step defers its two calls together, so the queue order is not fixed.
    jobs = {job["task_name"]: job for job in _deferred(task_queue)}
    assert sorted(jobs) == ["durable:crunch", "durable:sift"]
    durable_runtime.chunks.clear()

    await _run_deferred(task_queue, jobs["durable:crunch"])
    after_first = list(durable_runtime.chunks)
    await _run_deferred(task_queue, jobs["durable:sift"])

    assert after_first == []
    assert [call["tool"] for call in worker_runs.calls] == ["crunch", "sift"]
    texts = [
        chunk["delta"]
        for chunk in durable_runtime.chunks
        if chunk["type"] == "text-delta"
    ]
    joined = "".join(texts)
    assert "'tool': 'crunch'" in joined
    assert "'tool': 'sift'" in joined
    tasks = await _tasks_of(durable_runtime.conversation_id)
    assert sorted(task.status for task in tasks) == ["complete", "complete"]


async def test_the_parked_step_carries_one_call_per_deferred_tool(
    durable_runtime: DurableRuntime,
) -> None:
    await durable_runtime.run(TWO_PROMPT)

    snapshot = await durable_runtime.graph.aget_state(
        {"configurable": {"thread_id": str(durable_runtime.conversation_id)}},
    )
    parked = snapshot.values["pending_durable_call"]

    assert sorted(call.tool_call_id for call in parked.durable_calls) == sorted(
        [CRUNCH_CALL_ID, SIFT_CALL_ID],
    )
    assert sorted(call.durable_tool_name for call in parked.durable_calls) == [
        "crunch",
        "sift",
    ]
    assert len({call.task_id for call in parked.durable_calls}) == 2


async def test_a_completion_turn_defers_under_the_state_the_first_call_carried(
    durable_runtime: DurableRuntime,
    task_queue: procrastinate.App,
    carried_job_context: CarriedJobContext,
) -> None:
    """A durable call a completion turn makes carries what the parked call carried."""
    await durable_runtime.run(AGAIN_PROMPT)

    with carried_job_context.a_fresh_worker():
        await _run_deferred(task_queue, _deferred(task_queue)[0])

    deferred = _deferred(task_queue)
    assert [job["task_name"] for job in deferred] == [
        "durable:crunch",
        "durable:crunch",
    ]
    assert deferred[1]["args"]["job_context"] == {"token": CARRIED_TOKEN}


async def test_the_completion_turn_runs_under_the_state_the_call_carried(
    durable_runtime: DurableRuntime,
    task_queue: procrastinate.App,
    carried_job_context: CarriedJobContext,
) -> None:
    """Every tool of the turn that answers a call reads what the call carried."""
    seen: list[str] = []

    async def answer(turn: CompletionTurn) -> None:
        seen.append(carried_job_context.capture().token)
        await durable_runtime.answer(turn)

    install_completion_turn(answer)
    await durable_runtime.run(ONE_PROMPT)

    with carried_job_context.a_fresh_worker():
        await _run_deferred(task_queue, _deferred(task_queue)[0])

    assert seen == [CARRIED_TOKEN]


async def test_the_turn_that_answers_a_failed_body_carries_the_state_too(
    durable_runtime: DurableRuntime,
    task_queue: procrastinate.App,
    worker_runs: WorkerRuns,
    carried_job_context: CarriedJobContext,
) -> None:
    """A body that raised is reported by a turn with the same state restored."""
    worker_runs.fail_with = "the site did not answer"
    seen: list[str] = []

    async def answer(turn: CompletionTurn) -> None:
        seen.append(carried_job_context.capture().token)
        await durable_runtime.answer(turn)

    install_completion_turn(answer)
    await durable_runtime.run(ONE_PROMPT)

    with carried_job_context.a_fresh_worker():
        await _run_deferred(task_queue, _deferred(task_queue)[0])

    assert seen == [CARRIED_TOKEN]


async def test_the_completion_turn_writes_the_delta_it_held_when_it_ends(
    durable_runtime: DurableRuntime,
    task_queue: procrastinate.App,
) -> None:
    """A turn that ends on a delta still logs it before the job returns."""

    async def answer(turn: CompletionTurn) -> None:
        await turn.writer.write({"type": "text-start", "id": "late"})
        await turn.writer.write({"type": "text-delta", "id": "late", "delta": "end"})

    install_completion_turn(answer)
    await durable_runtime.run(ONE_PROMPT)

    await _run_deferred(task_queue, _deferred(task_queue)[0])

    deltas = [
        chunk
        for chunk in await _chunks_of(durable_runtime.conversation_id)
        if chunk.get("id") == "late"
    ]
    assert deltas == [
        {"type": "text-start", "id": "late"},
        {"type": "text-delta", "id": "late", "delta": "end"},
    ]


async def test_concurrent_completion_claims_open_at_most_one_turn(
    durable_runtime: DurableRuntime,
    task_queue: procrastinate.App,
    worker_runs: WorkerRuns,
) -> None:
    answers: list[UUID] = []

    async def answer(turn: CompletionTurn) -> None:
        answers.append(turn.durable_result.task_id)
        await asyncio.sleep(0.05)
        await durable_runtime.answer(turn)

    install_completion_turn(answer)
    await durable_runtime.run(TWO_PROMPT)
    jobs = _deferred(task_queue)
    assert len(jobs) == 2

    await asyncio.gather(
        _run_deferred(task_queue, jobs[0]),
        _run_deferred(task_queue, jobs[1]),
    )

    assert len(answers) == 1
    assert sorted(call["tool"] for call in worker_runs.calls) == ["crunch", "sift"]
    tasks = await _tasks_of(durable_runtime.conversation_id)
    assert [task.status for task in tasks] == ["complete", "complete"]


async def test_stop_cancels_parked_durable_tasks_and_closes_open_message(
    durable_runtime: DurableRuntime,
    task_queue: procrastinate.App,
    worker_runs: WorkerRuns,
) -> None:
    answers: list[UUID] = []

    async def answer(turn: CompletionTurn) -> None:
        answers.append(turn.durable_result.task_id)
        await durable_runtime.answer(turn)

    install_completion_turn(answer)
    turn_id = await durable_runtime.run(TWO_PROMPT)
    async with ChatEventWriter(
        conversation_id=durable_runtime.conversation_id,
        turn_id=turn_id,
    ) as writer:
        await writer.write(dump_chunk(StartChunk(message_id=str(turn_id))))
        await writer.write(dump_chunk(FinishChunk(finish_reason="other")))
        await writer.write(dump_chunk(DoneChunk()))

    repo = BackgroundTaskRepository(session_factory=async_session_factory)
    host_task_id = await repo.create(
        task=NewBackgroundTask(
            conversation_id=durable_runtime.conversation_id,
            user_id=durable_runtime.user_id,
            tool_name="install_upload",
            tool_call_id=None,
            args={},
            estimated_duration_seconds=60,
            phase_overrides={},
        ),
    )

    jobs = {job["task_name"]: job for job in _deferred(task_queue)}
    await _run_deferred(task_queue, jobs["durable:crunch"])

    stopped = await cancel_in_flight_turn(durable_runtime.conversation_id)
    assert stopped is True
    assert await cancel_in_flight_turn(durable_runtime.conversation_id) is False

    # Queued worker invocation after Stop must skip cleanly.
    await _run_deferred(task_queue, jobs["durable:sift"])

    assert answers == []
    assert [call["tool"] for call in worker_runs.calls] == ["crunch"]

    tasks = {
        task.tool_name: task
        for task in await _tasks_of(durable_runtime.conversation_id)
    }
    assert tasks["crunch"].status == "complete"
    assert tasks["sift"].status == "failed"
    assert tasks["sift"].error == STOPPED_BY_USER
    assert tasks["install_upload"].id == host_task_id
    assert tasks["install_upload"].status == "pending"

    async with async_session_factory() as session:
        assert not await task_answer_is_due(
            session, durable_runtime.conversation_id, durable_runtime.user_id
        )
        rows = list(
            await session.scalars(
                select(ConversationEvent)
                .where(
                    ConversationEvent.conversation_id
                    == durable_runtime.conversation_id,
                    ConversationEvent.task_id.is_(None),
                )
                .order_by(ConversationEvent.id),
            ),
        )
    entries = [(row.id, row.chunk) for row in rows]
    assert open_message_of(entries) is None
    tail_types = [row.chunk["type"] for row in rows[-5:]]
    assert tail_types == [
        "data-task-completed",
        "start",
        "data-turn-stopped",
        "finish",
        "done",
    ]
    assert rows[-5].chunk["data"]["error"] == STOPPED_BY_USER


async def test_stop_interrupts_running_durable_task_at_progress_update(
    durable_runtime: DurableRuntime,
    durable_tools: tuple[DurableTool, DurableTool],
    task_queue: procrastinate.App,
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    after_update = False
    answers: list[UUID] = []

    async def answer(turn: CompletionTurn) -> None:
        answers.append(turn.durable_result.task_id)
        await durable_runtime.answer(turn)

    async def slow_crunch(
        *,
        context: object,
        task_id: UUID,
        conversation_id: UUID,
        progress: Any,
        memory_store: object,
        **kwargs: Any,
    ) -> dict[str, Any]:
        del context, task_id, conversation_id, memory_store, kwargs
        nonlocal after_update
        started.set()
        await release.wait()
        await progress.update(percent=0.5, message="polling")
        after_update = True
        return {"ok": True}

    register_durable_impl(durable_tools[0], slow_crunch)
    install_completion_turn(answer)
    turn_id = await durable_runtime.run(ONE_PROMPT)
    async with ChatEventWriter(
        conversation_id=durable_runtime.conversation_id,
        turn_id=turn_id,
    ) as writer:
        await writer.write(dump_chunk(StartChunk(message_id=str(turn_id))))
        await writer.write(dump_chunk(FinishChunk(finish_reason="other")))
        await writer.write(dump_chunk(DoneChunk()))

    job = _deferred(task_queue)[0]
    worker = asyncio.create_task(_run_deferred(task_queue, job))
    await started.wait()
    assert await cancel_in_flight_turn(durable_runtime.conversation_id) is True
    release.set()
    await worker

    assert after_update is False
    assert answers == []
    tasks = await _tasks_of(durable_runtime.conversation_id)
    assert tasks[0].status == "failed"
    assert tasks[0].error == STOPPED_BY_USER
