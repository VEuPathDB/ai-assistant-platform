"""Builders for the AI SDK ``DataChunk``s that carry runtime telemetry to the
frontend as data parts on the assistant message."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import field_validator
from pydantic_ai.ui.vercel_ai.response_types import DataChunk

from assistant_core.conversation.stream_parts.task_parts import (
    BackgroundTaskStarted,
    TaskCompleted,
    TaskProgress,
)
from assistant_core.memory.store import StoredMemory
from assistant_core.platform.pydantic_base import CamelModel


def background_task_started_event(
    *,
    task_id: UUID,
    tool_name: str,
    estimated_duration_seconds: int,
    label: str | None = None,
) -> DataChunk:
    return DataChunk(
        type="data-background-task-started",
        data=BackgroundTaskStarted(
            task_id=str(task_id),
            tool_name=tool_name,
            estimated_duration_seconds=estimated_duration_seconds,
            label=label,
        ).model_dump(by_alias=True, mode="json", exclude_none=True),
    )


def task_progress_event(
    *,
    task_id: UUID,
    percent: float,
    message: str,
    tool_specific: dict[str, Any] | None = None,
    lane: str | None = None,
) -> DataChunk:
    """Report a durable task's progress on the thread.

    The id is the task id, suffixed by the lane when the task runs several at
    once, so emissions of one lane reconcile into one persisted part and a
    fan-out leaves one part per lane.
    """
    return DataChunk(
        type="data-task-progress",
        id=str(task_id) if lane is None else f"{task_id}:{lane}",
        data=TaskProgress(
            task_id=str(task_id),
            percent=percent,
            message=message,
            tool_specific=tool_specific,
        ).model_dump(by_alias=True, mode="json", exclude_none=True),
    )


def task_completed_event(
    *,
    task_id: UUID,
    status: Literal["success", "failed"],
    error: str | None = None,
) -> DataChunk:
    """Report that a durable task reached a terminal outcome."""
    return DataChunk(
        type="data-task-completed",
        data=TaskCompleted(
            task_id=str(task_id),
            status=status,
            error=error,
        ).model_dump(by_alias=True, mode="json", exclude_none=True),
    )


class ConversationTitlePayload(CamelModel):
    """Payload for the conversation-title chunk."""

    title: str


def conversation_title_event(*, title: str) -> DataChunk:
    return DataChunk(
        type="data-conversation-title",
        data=ConversationTitlePayload(title=title).model_dump(
            by_alias=True,
            mode="json",
        ),
    )


class MemoryRetrievedItem(CamelModel):
    """One recalled memory in the memory-retrieved chunk."""

    key: str
    kind: str
    name: str
    summary: str
    score: float


class MemoryRetrievedPayload(CamelModel):
    memories: list[MemoryRetrievedItem]


def memory_retrieved_event(*, memories: list[StoredMemory]) -> DataChunk:
    """Report the memories recalled at turn start. The score is the vector
    similarity, and an absent score becomes ``0.0``."""
    payload = MemoryRetrievedPayload(
        memories=[
            MemoryRetrievedItem(
                key=m.key,
                kind=m.value.kind,
                name=m.value.name,
                summary=m.value.summary,
                score=m.score if m.score is not None else 0.0,
            )
            for m in memories
        ],
    )
    return DataChunk(
        type="data-memory-retrieved",
        data=payload.model_dump(by_alias=True, mode="json"),
    )


class ScratchpadUpdatedPayload(CamelModel):
    """Payload of the scratchpad-updated chunk. The signal is the part itself."""


def scratchpad_updated_event() -> DataChunk:
    """Tell the client to invalidate its scratchpad query."""
    return DataChunk(
        type="data-scratchpad-updated",
        data=ScratchpadUpdatedPayload().model_dump(by_alias=True, mode="json"),
    )


def turn_usage_event(*, total_tokens: int, cost_usd: str) -> DataChunk:
    """Report the running token count and cost for the turn.

    The chunk is transient. The persisted total comes from message metadata
    instead.
    """
    return DataChunk(
        type="data-turn-usage",
        data={"totalTokens": total_tokens, "costUsd": cost_usd},
        transient=True,
    )


class TurnStoppedPayload(CamelModel):
    """Payload for the turn-stopped chunk. The chunk persists as a message
    part, so the stopped state survives a page reload.
    """


def turn_stopped_event() -> DataChunk:
    return DataChunk(
        type="data-turn-stopped",
        data=TurnStoppedPayload().model_dump(by_alias=True, mode="json"),
    )


class TurnFailedPayload(CamelModel):
    """Payload for the turn-failed chunk. The chunk persists as a message part,
    so a failure the ``error`` chunk reported still shows after a reload.
    """

    error_text: str


def turn_failed_event(*, error_text: str) -> DataChunk:
    return DataChunk(
        type="data-turn-failed",
        data=TurnFailedPayload(error_text=error_text).model_dump(
            by_alias=True,
            mode="json",
        ),
    )


class TurnWithdrawnPayload(CamelModel):
    error_text: str
    message_id: str | None = None


def turn_withdrawn_event(*, error_text: str, message_id: str | None) -> DataChunk:
    return DataChunk(
        type="data-turn-withdrawn",
        data=TurnWithdrawnPayload(
            error_text=error_text, message_id=message_id
        ).model_dump(by_alias=True, mode="json", exclude_none=True),
    )


class TurnStatusPayload(CamelModel):
    """Payload for the turn-status chunk. The model id travels on the first
    status of a turn only.
    """

    label: str
    waiting_on_llm: bool = False
    model: str | None = None


def turn_status_event(
    *,
    label: str,
    waiting_on_llm: bool = False,
    model: str | None = None,
) -> DataChunk:
    """Report a status hint while the turn runs."""
    return DataChunk(
        type="data-turn-status",
        data=TurnStatusPayload(
            label=label,
            waiting_on_llm=waiting_on_llm,
            model=model,
        ).model_dump(by_alias=True, mode="json", exclude_none=True),
    )


class ToolApprovalPayload(CamelModel):
    tool_call_id: str
    approval_id: str
    approved: bool
    reason: str | None = None


def tool_approval_event(
    *,
    tool_call_id: str,
    approval_id: str,
    approved: bool,
    reason: str | None = None,
) -> DataChunk:
    return DataChunk(
        type="data-tool-approval",
        id=approval_id,
        data=ToolApprovalPayload(
            tool_call_id=tool_call_id,
            approval_id=approval_id,
            approved=approved,
            reason=reason,
        ).model_dump(by_alias=True, mode="json", exclude_none=True),
    )


ToolSummaryStatus = Literal["ok", "empty", "warn", "corrected", "failed"]

TOOL_SUMMARY_LIMIT = 120
CUT_MARK = "..."


class ToolSummaryPayload(CamelModel):
    """Payload for the tool-summary chunk. The tool call id names the call the
    action and result describe, so a reducer patches that call's part and
    appends nothing.
    """

    tool_call_id: str
    action: str
    result: str | None = None
    status: ToolSummaryStatus = "ok"

    @field_validator("action", "result")
    @classmethod
    def _one_readable_line(cls, value: str | None) -> str | None:
        """Keep each field one line of plain prose a reader can scan."""
        if value is None:
            return None
        if "\n" in value or "\r" in value:
            msg = "a tool summary is one line"
            raise ValueError(msg)
        if not value.isascii():
            msg = "a tool summary is ASCII"
            raise ValueError(msg)
        line = " ".join(value.split())
        if not line:
            msg = "a tool summary says something"
            raise ValueError(msg)
        if line.endswith(".") and not line.endswith(CUT_MARK):
            msg = "a tool summary carries no trailing period"
            raise ValueError(msg)
        if len(line) > TOOL_SUMMARY_LIMIT:
            msg = f"a tool summary is at most {TOOL_SUMMARY_LIMIT} characters"
            raise ValueError(msg)
        return line


def tool_summary_event(
    *,
    tool_call_id: str,
    action: str,
    result: str | None = None,
    status: ToolSummaryStatus = "ok",
) -> DataChunk:
    """What a tool call did and what it returned. Rides the call's return metadata."""
    return DataChunk(
        type="data-tool-summary",
        data=ToolSummaryPayload(
            tool_call_id=tool_call_id,
            action=action,
            result=result,
            status=status,
        ).model_dump(by_alias=True, mode="json", exclude_none=True),
    )
