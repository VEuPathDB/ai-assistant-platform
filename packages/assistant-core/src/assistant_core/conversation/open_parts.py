"""The parts a turn opened and never closed, and the chunks that close them."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import ConfigDict
from pydantic_ai.ui.vercel_ai.response_types import (
    BaseChunk,
    ReasoningEndChunk,
    TextEndChunk,
    ToolOutputErrorChunk,
)
from sqlalchemy import select

from assistant_core.conversation.event_writer import ChatWriter
from assistant_core.persistence.models import ConversationEvent
from assistant_core.platform.db import async_session_factory
from assistant_core.platform.pydantic_base import CamelModel

type _PartKind = Literal["text", "reasoning", "tool"]

_OPENING: dict[str, _PartKind] = {
    "text-start": "text",
    "reasoning-start": "reasoning",
    "tool-input-start": "tool",
    "tool-input-available": "tool",
}
_CLOSING: dict[str, _PartKind] = {
    "text-end": "text",
    "reasoning-end": "reasoning",
    "tool-output-available": "tool",
    "tool-output-error": "tool",
    "tool-output-denied": "tool",
    "tool-approval-request": "tool",
}


class _LifecycleChunk(CamelModel):
    """The fields a part's open or closed state is read from."""

    model_config = ConfigDict(extra="ignore")

    type: str = ""
    id: str = ""
    tool_call_id: str = ""

    def part_key(self) -> tuple[_PartKind, str] | None:
        kind = _OPENING.get(self.type) or _CLOSING.get(self.type)
        if kind is None:
            return None
        part_id = self.tool_call_id if kind == "tool" else self.id
        return (kind, part_id) if part_id else None


def _closing(kind: _PartKind, part_id: str, error_text: str) -> BaseChunk:
    if kind == "text":
        return TextEndChunk(id=part_id)
    if kind == "reasoning":
        return ReasoningEndChunk(id=part_id)
    return ToolOutputErrorChunk(tool_call_id=part_id, error_text=error_text)


class OpenParts:
    """The text, reasoning and tool parts a stream opened and did not close.

    One entry per part, in the order the parts opened.
    """

    def __init__(self) -> None:
        self._state: dict[tuple[_PartKind, str], bool] = {}

    def observe(self, chunk: dict[str, Any]) -> None:
        parsed = _LifecycleChunk.model_validate(chunk)
        key = parsed.part_key()
        if key is not None:
            self._state[key] = parsed.type in _OPENING

    def closing_chunks(self, error_text: str) -> list[dict[str, Any]]:
        """One end per open text or reasoning part, one error per open call."""
        return [
            _closing(kind, part_id, error_text).model_dump(
                by_alias=True, mode="json", exclude_none=True
            )
            for (kind, part_id), is_open in self._state.items()
            if is_open
        ]


async def close_open_parts(
    writer: ChatWriter,
    parts: OpenParts,
    error_text: str,
) -> None:
    """End every part still open, so a client renders nothing running in a dead turn."""
    for chunk in parts.closing_chunks(error_text):
        parts.observe(chunk)
        await writer.write(chunk)


async def close_logged_open_parts(writer: ChatWriter, error_text: str) -> None:
    """End every part the turn's log left open, reading the log itself."""
    async with async_session_factory() as session:
        rows = await session.scalars(
            select(ConversationEvent.chunk)
            .where(
                ConversationEvent.conversation_id == writer.conversation_id,
                ConversationEvent.turn_id == writer.turn_id,
                ConversationEvent.task_id.is_(None),
            )
            .order_by(ConversationEvent.id),
        )
    parts = OpenParts()
    for chunk in rows.all():
        parts.observe(chunk)
    await close_open_parts(writer, parts, error_text)
