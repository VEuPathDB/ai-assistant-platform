from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock

import pytest

from assistant_core.memory import lifespan


class _StubStore:
    def __init__(self) -> None:
        self._task = None
        self.setup = AsyncMock()


@pytest.mark.asyncio
@pytest.mark.parametrize("pooled", [False, True])
async def test_lifespan_memory_store_configures_pool_only_when_pooled(
    monkeypatch: pytest.MonkeyPatch, pooled: bool
) -> None:
    calls: list[dict[str, Any]] = []
    stub = _StubStore()

    @asynccontextmanager
    async def _fake_from_conn_string(
        conn_string: str, **kwargs: Any
    ) -> AsyncIterator[_StubStore]:
        calls.append({"conn_string": conn_string, **kwargs})
        yield stub

    @asynccontextmanager
    async def _fake_connect(*_args: Any, **_kwargs: Any) -> AsyncIterator[object]:
        yield object()

    @asynccontextmanager
    async def _fake_lock(*_args: Any, **_kwargs: Any) -> AsyncIterator[None]:
        yield

    monkeypatch.setattr(
        lifespan.AsyncPostgresStore,
        "from_conn_string",
        _fake_from_conn_string,
    )
    monkeypatch.setattr(
        lifespan.AsyncConnection, "connect", AsyncMock(side_effect=_fake_connect)
    )
    monkeypatch.setattr(lifespan, "setup_lock", _fake_lock)

    async with lifespan.lifespan_memory_store(
        "postgresql+asyncpg://user:pw@localhost:5432/db",
        pooled=pooled,
    ) as store:
        assert store is stub

    assert len(calls) == 1
    pool_cfg = calls[0]["pool_config"]
    if pooled:
        assert pool_cfg == {"min_size": 1, "max_size": 4}
    else:
        assert pool_cfg is None
    stub.setup.assert_awaited_once()


@pytest.mark.asyncio
async def test_lifespan_memory_store_skips_setup_when_primed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = _StubStore()

    @asynccontextmanager
    async def _fake_from_conn_string(
        conn_string: str, **kwargs: Any
    ) -> AsyncIterator[_StubStore]:
        del conn_string, kwargs
        yield stub

    connect_mock = AsyncMock()
    monkeypatch.setattr(
        lifespan.AsyncPostgresStore,
        "from_conn_string",
        _fake_from_conn_string,
    )
    monkeypatch.setattr(lifespan.AsyncConnection, "connect", connect_mock)

    async with lifespan.lifespan_memory_store(
        "postgresql+asyncpg://user:pw@localhost:5432/db",
        pooled=True,
        run_setup=False,
    ) as store:
        assert store is stub

    connect_mock.assert_not_awaited()
    stub.setup.assert_not_awaited()
