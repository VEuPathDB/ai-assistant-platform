"""_completion_turn_lock invalidates its connection when unlock fails or cancels."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import pytest

from assistant_core.tasks import completion_turn


class _FakeConnection:
    def __init__(self, unlock_error: BaseException | None = None) -> None:
        self.unlock_error = unlock_error
        self.invalidated = False
        self.sqls: list[str] = []

    async def execute(self, statement: Any, params: Any = None) -> None:
        del params
        sql = str(statement)
        self.sqls.append(sql)
        if "pg_advisory_unlock" in sql and self.unlock_error is not None:
            raise self.unlock_error

    async def commit(self) -> None:
        return None

    async def invalidate(self) -> None:
        self.invalidated = True


class _FakeEngine:
    def __init__(self, conn: _FakeConnection) -> None:
        self._conn = conn

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[_FakeConnection]:
        yield self._conn


@pytest.mark.asyncio
async def test_completion_turn_lock_invalidates_connection_on_unlock_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _FakeConnection(unlock_error=RuntimeError("lost socket"))
    monkeypatch.setattr(completion_turn, "get_engine", lambda: _FakeEngine(conn))

    async with completion_turn._completion_turn_lock(uuid4()):
        pass

    assert conn.invalidated is True


@pytest.mark.asyncio
async def test_completion_turn_lock_invalidates_connection_on_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _FakeConnection(unlock_error=asyncio.CancelledError())
    monkeypatch.setattr(completion_turn, "get_engine", lambda: _FakeEngine(conn))

    with pytest.raises(asyncio.CancelledError):
        async with completion_turn._completion_turn_lock(uuid4()):
            pass

    assert conn.invalidated is True
