"""The worker side of one durable tool call.

Looks up the registered body, builds the turn context the host supplies,
runs the body, persists the result on the ``background_tasks`` row and opens
the turn that answers the parked call. A host-started task has no call to
answer, so its row is settled here and the thread is never written. The
sweep settles a task here too, when the worker that held it stopped.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AbstractContextManager, nullcontext
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

import procrastinate
import structlog
from langgraph.store.postgres.aio import AsyncPostgresStore
from pydantic import BaseModel

from assistant_core.conversation.event_writer import append_chunk
from assistant_core.graph.runtime import TurnContext
from assistant_core.graph.stream_events import task_completed_event
from assistant_core.graph.turn_state import DurableTaskResult
from assistant_core.memory.lifespan import lifespan_memory_store
from assistant_core.memory.store import MemoryStore
from assistant_core.models.capture import capture_llm
from assistant_core.persistence.repositories.background_tasks import (
    ACTIVE_TASK_STATES,
    REPORTED_TASK_STATES,
    BackgroundTaskRepository,
    TaskOutcome,
)
from assistant_core.platform.config import get_runtime_settings
from assistant_core.platform.db import async_session_factory
from assistant_core.platform.logging import get_logger
from assistant_core.platform.observability import TraceScope, traced
from assistant_core.platform.types import JSONObject
from assistant_core.tasks.app import durable_task_queue
from assistant_core.tasks.completion_turn import (
    as_durable_result,
    safe_completion_turn,
)
from assistant_core.tasks.declaration import (
    DurableTool,
    declared_durable_tools,
    durable_impl,
    is_host_started,
)
from assistant_core.tasks.job_context import durable_job_context
from assistant_core.tasks.progress import TaskCancelledError, TaskProgressEmitter
from assistant_core.tasks.redaction import install_job_payload_redaction
from assistant_core.tasks.scope import (
    attach_conversation_application,
    attach_user_id,
)

logger = get_logger(__name__)


@dataclass(frozen=True, kw_only=True)
class WorkerContextRequest:
    """What the runtime knows before the host builds the body's turn context."""

    conversation_id: UUID
    task_id: UUID
    memory_store: AsyncPostgresStore


type WorkerContextFactory = Callable[[WorkerContextRequest], Awaitable[TurnContext]]


class WorkerContextNotInstalledError(RuntimeError):
    """A durable body ran before a host said how to build its turn context."""

    def __init__(self) -> None:
        super().__init__(
            "no worker context is installed: call "
            "install_worker_context(build) with the host's context factory",
        )


class _InstalledWorkerContext:
    """How this process builds the turn context a durable body reads."""

    def __init__(self) -> None:
        self._build: WorkerContextFactory | None = None

    def install(self, build: WorkerContextFactory) -> None:
        self._build = build

    def reset(self) -> None:
        self._build = None

    def read(self) -> WorkerContextFactory:
        if self._build is None:
            raise WorkerContextNotInstalledError
        return self._build


_installed = _InstalledWorkerContext()


def install_worker_context(build: WorkerContextFactory) -> None:
    """Build a durable body's turn context through the host's factory."""
    _installed.install(build)


def reset_worker_context() -> None:
    """Forget the installed factory, so a process can install another."""
    _installed.reset()


def installed_worker_context() -> WorkerContextFactory:
    """The context factory in force for this process."""
    return _installed.read()


def register_durable_jobs(
    app: procrastinate.App,
    *,
    worker_name: str | None = None,
) -> None:
    """Declare one procrastinate job per declared durable tool.

    The name and the queue come from the declaration, so the job the decorator
    defers is the job the worker consumes. The scrub is attached here because
    this process is the one that logs a durable job's stored kwargs.
    """
    install_job_payload_redaction(worker_name=worker_name)
    for tool in declared_durable_tools():
        _register_one(app, tool)


def _register_one(app: procrastinate.App, tool: DurableTool) -> None:
    async def job(
        task_id: str,
        thread_id: str,
        args: dict[str, Any],
        capture_dir: str | None = None,
        job_context: JSONObject | None = None,
    ) -> None:
        await run_durable_task(
            tool_name=tool.tool_name,
            task_id=task_id,
            thread_id=thread_id,
            args=args,
            capture_dir=capture_dir,
            job_context=job_context or {},
        )

    app.task(queue=durable_task_queue(), name=tool.job_name)(job)


async def run_durable_task(
    *,
    tool_name: str,
    task_id: str,
    thread_id: str,
    args: dict[str, Any],
    capture_dir: str | None = None,
    job_context: JSONObject | None = None,
) -> None:
    """Run one durable body on the worker and settle its outcome.

    A task a turn started is answered by a completion turn.

    ``capture_dir`` re-installs the run's model capture, so the turn where the
    agent reads the result is recorded with the rest of the run.
    """
    capture = capture_llm(capture_dir) if capture_dir else nullcontext()
    with capture:
        await _run_durable_task_inner(
            tool_name=tool_name,
            task_id=task_id,
            thread_id=thread_id,
            args=args,
            job_context=job_context or {},
        )


def _task_log_scope(
    *,
    task_id: UUID,
    conversation_id: UUID,
    tool_name: str,
    user_id: UUID | None,
) -> AbstractContextManager[None]:
    named = {
        "task_id": str(task_id),
        "conversation_id": str(conversation_id),
        "tool_name": tool_name,
    }
    if user_id is not None:
        named["user_id"] = str(user_id)
    return structlog.contextvars.bound_contextvars(**named)


def _carried_scope(job_context: JSONObject) -> AbstractAsyncContextManager[None]:
    """The host state a durable call captured, put back around what runs here."""
    carried = durable_job_context()
    return carried.restore(carried.state_type.model_validate(job_context))


async def _run_durable_task_inner(
    *,
    tool_name: str,
    task_id: str,
    thread_id: str,
    args: dict[str, Any],
    job_context: JSONObject,
) -> None:
    task_uuid = UUID(task_id)
    chat_uuid = UUID(thread_id)
    repo = BackgroundTaskRepository(session_factory=async_session_factory)
    owner = await repo.mark_running(task_id=task_uuid)
    if owner is None and await repo.is_cancelled(task_id=task_uuid):
        logger.info(
            "durable task is stopped by user; skipping",
            task_id=task_id,
            conversation_id=thread_id,
            tool_name=tool_name,
        )
        return
    with _task_log_scope(
        task_id=task_uuid,
        conversation_id=chat_uuid,
        tool_name=tool_name,
        user_id=owner,
    ):
        await _run_and_settle(
            repo,
            tool_name=tool_name,
            task_uuid=task_uuid,
            chat_uuid=chat_uuid,
            args=args,
            job_context=job_context,
        )


async def _run_and_settle(
    repo: BackgroundTaskRepository,
    *,
    tool_name: str,
    task_uuid: UUID,
    chat_uuid: UUID,
    args: dict[str, Any],
    job_context: JSONObject,
) -> None:
    host_started = is_host_started(tool_name)
    impl = durable_impl(tool_name)
    if impl is None:
        error = f"unknown durable tool: {tool_name}"
        logger.error("durable runner missing impl")
        await _fail_task(
            repo,
            task_id=task_uuid,
            conversation_id=chat_uuid,
            error=error,
            job_context=job_context,
            host_started=host_started,
        )
        return

    progress = TaskProgressEmitter(
        task_id=task_uuid,
        conversation_id=chat_uuid,
        session_factory=async_session_factory,
        on_thread=not host_started,
        is_cancelled=lambda: repo.is_cancelled(task_id=task_uuid),
    )

    settings = get_runtime_settings()
    try:
        async with (
            _carried_scope(job_context),
            attach_conversation_application(chat_uuid),
            lifespan_memory_store(settings.database_url) as raw_memory,
        ):
            mem_store = MemoryStore(store=raw_memory)
            context = await installed_worker_context()(
                WorkerContextRequest(
                    conversation_id=chat_uuid,
                    task_id=task_uuid,
                    memory_store=raw_memory,
                ),
            )
            async with attach_user_id(context.user_id):
                try:
                    with (
                        structlog.contextvars.bound_contextvars(
                            site_id=context.site_id
                        ),
                        traced(_task_scope(tool_name, chat_uuid, task_uuid, context)),
                    ):
                        payload = await impl(
                            context=context,
                            task_id=task_uuid,
                            conversation_id=chat_uuid,
                            progress=progress,
                            memory_store=mem_store,
                            **args.get("kwargs", {}),
                        )
                finally:
                    await progress.aclose()
    except TaskCancelledError:
        logger.info("durable task stopped by user")
        return
    except Exception as exc:  # the worker records every failure
        logger.exception("durable tool failed")
        await _fail_task(
            repo,
            task_id=task_uuid,
            conversation_id=chat_uuid,
            error=str(exc) or exc.__class__.__name__,
            job_context=job_context,
            host_started=host_started,
        )
        return

    result = _to_dict(payload)
    if not await repo.mark_result_ready(
        task_id=task_uuid, result=result
    ) and await repo.is_cancelled(task_id=task_uuid):
        logger.info("durable task stopped before result could land")
        return
    if host_started:
        await repo.mark_complete(task_id=task_uuid)
        return
    await _announce_completion(chat_uuid, task_uuid, "success", None)
    await _answer_and_settle(
        repo,
        thread_id=str(chat_uuid),
        result=DurableTaskResult(task_id=task_uuid, status="success", result=result),
        fallback=(task_uuid,),
        job_context=job_context,
    )


def _task_scope(
    tool_name: str,
    conversation_id: UUID,
    task_id: UUID,
    context: TurnContext,
) -> TraceScope:
    """A durable body's own trace, on the session of the thread that deferred it."""
    return TraceScope(
        name=tool_name,
        session_id=conversation_id,
        user_id=context.user_id,
        tags=("durable-task",),
        metadata={"task_id": str(task_id), "site_id": context.site_id},
    )


async def settle_unfinished_task(
    *,
    task_id: UUID,
    conversation_id: UUID,
    error: str,
    job_context: JSONObject,
) -> None:
    """Settle a durable task in the place of the worker that stopped.

    A closed row has its parked call answered again, because a settler can stop
    between the row and the call. An open row that recorded a result is
    delivered with it, and one that recorded nothing fails with the reason.
    """
    repo = BackgroundTaskRepository(session_factory=async_session_factory)
    row = await repo.get(task_id=task_id)
    if row is None:
        return
    with _task_log_scope(
        task_id=task_id,
        conversation_id=conversation_id,
        tool_name=row.tool_name,
        user_id=row.user_id,
    ):
        await _settle_row(
            repo,
            outcome=TaskOutcome.model_validate(row),
            conversation_id=conversation_id,
            error=error,
            job_context=job_context,
        )


async def _settle_row(
    repo: BackgroundTaskRepository,
    *,
    outcome: TaskOutcome,
    conversation_id: UUID,
    error: str,
    job_context: JSONObject,
) -> None:
    task_id = outcome.id
    if outcome.host_started:
        await _settle_host_task(repo, outcome=outcome, error=error)
        return
    if outcome.status not in ACTIVE_TASK_STATES:
        await _answer_and_settle(
            repo,
            thread_id=str(conversation_id),
            result=as_durable_result(outcome),
            fallback=(),
            job_context=job_context,
        )
        return
    if outcome.status not in REPORTED_TASK_STATES:
        await _fail_task(
            repo,
            task_id=task_id,
            conversation_id=conversation_id,
            error=error,
            job_context=job_context,
            host_started=False,
        )
        return
    # A row that recorded a failure is closed, so what an open row records is
    # the result the worker stored. The dead worker may not have announced it.
    await _announce_completion(conversation_id, task_id, "success", None)
    await _answer_and_settle(
        repo,
        thread_id=str(conversation_id),
        result=as_durable_result(outcome),
        fallback=(task_id,),
        job_context=job_context,
    )


async def _settle_host_task(
    repo: BackgroundTaskRepository,
    *,
    outcome: TaskOutcome,
    error: str,
) -> None:
    """Close a host-started row that is still open, and write nothing else.

    A recorded result completes the row. A row that recorded nothing fails
    with the reason.
    """
    if outcome.status not in ACTIVE_TASK_STATES:
        return
    if outcome.status in REPORTED_TASK_STATES:
        await repo.mark_complete(task_id=outcome.id)
        return
    await repo.mark_failed(task_id=outcome.id, error=error)


async def _fail_task(
    repo: BackgroundTaskRepository,
    *,
    task_id: UUID,
    conversation_id: UUID,
    error: str,
    job_context: JSONObject,
    host_started: bool,
) -> None:
    """Fail one task's row. For a task a turn started, tell the thread and answer its call."""
    if not await repo.mark_failed_if_active(
        task_id=task_id, error=error
    ) and await repo.is_cancelled(task_id=task_id):
        return
    if host_started:
        return
    await _announce_completion(conversation_id, task_id, "failed", error)
    await _answer_and_settle(
        repo,
        thread_id=str(conversation_id),
        result=DurableTaskResult(task_id=task_id, status="failed", error=error),
        fallback=(),
        job_context=job_context,
    )


async def _answer_and_settle(
    repo: BackgroundTaskRepository,
    *,
    thread_id: str,
    result: DurableTaskResult,
    fallback: tuple[UUID, ...],
    job_context: JSONObject,
) -> None:
    """Open the completion turn, then close the rows it spoke for.

    The turn runs under the state the answered call carried, so a durable call
    it makes captures what that call captured. ``fallback`` is settled when no
    parked run answered the task: a task whose own tool failed is already
    terminal, so the failure paths pass nothing.
    """
    async with _carried_scope(job_context):
        outcome = await safe_completion_turn(thread_id, result)
    if outcome.waiting:
        return
    for task_id in outcome.answered or fallback:
        if outcome.error:
            await repo.mark_failed(task_id=task_id, error=outcome.error)
        else:
            await repo.mark_complete(task_id=task_id)


async def _announce_completion(
    conversation_id: UUID,
    task_id: UUID,
    status: Literal["success", "failed"],
    error: str | None,
) -> None:
    """Record the tool's outcome on the thread, before the completion turn.

    The status reports whether the tool produced a result. A completion turn
    that then fails reports its own failure.
    """
    await append_chunk(
        conversation_id=conversation_id,
        chunk=task_completed_event(
            task_id=task_id,
            status=status,
            error=error,
        ).model_dump(by_alias=True, mode="json", exclude_none=True),
    )


def _to_dict(value: Any) -> dict[str, Any]:
    """Coerce a body's return into a JSON-serialisable dict.

    A body returns a Pydantic model or a plain dict. Anything else is wrapped
    under ``value`` so the serialised row stays valid JSON.
    """
    if isinstance(value, BaseModel):
        dumped = value.model_dump(mode="json")
        if isinstance(dumped, dict):
            return dumped
    if isinstance(value, dict):
        return dict(value)
    return {"value": value}


__all__ = [
    "WorkerContextFactory",
    "WorkerContextNotInstalledError",
    "WorkerContextRequest",
    "install_worker_context",
    "installed_worker_context",
    "register_durable_jobs",
    "reset_worker_context",
    "run_durable_task",
    "settle_unfinished_task",
]
