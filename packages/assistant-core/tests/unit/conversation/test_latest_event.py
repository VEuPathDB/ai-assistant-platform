"""latest_event ignores task-tagged rows so chat callers see chat chunks only."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from assistant_core.conversation import event_stream


class _CapturingSession:
    def __init__(self, row: Any) -> None:
        self._row = row
        self.statements: list[Any] = []

    async def scalar(self, statement: Any) -> Any:
        self.statements.append(statement)
        return self._row


@pytest.mark.asyncio
async def test_latest_event_filters_out_task_tagged_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = SimpleNamespace(id=7, chunk={"type": "done"})
    session = _CapturingSession(row)

    @asynccontextmanager
    async def _factory() -> AsyncIterator[_CapturingSession]:
        yield session

    monkeypatch.setattr(event_stream, "async_session_factory", _factory)

    result = await event_stream.latest_event(uuid4())

    assert result == (7, {"type": "done"})
    compiled = str(
        session.statements[0].compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "task_id IS NULL" in compiled
