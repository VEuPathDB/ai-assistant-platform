"""A named database lock one process holds for as long as it lives."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from psycopg import AsyncConnection
from psycopg.rows import DictRow
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from assistant_core.platform.db import get_engine

_TAKE = text("SELECT pg_try_advisory_lock(hashtextextended(:name, 0))")
_RELEASE = text("SELECT pg_advisory_unlock(hashtextextended(:name, 0))")
_SETUP_TRY_LOCK = (
    "SELECT pg_try_advisory_lock(hashtextextended(current_schema() || ':' || %s, 0))"
)
_SETUP_UNLOCK = (
    "SELECT pg_advisory_unlock(hashtextextended(current_schema() || ':' || %s, 0))"
)
_SETUP_LOCK_POLL_SECONDS = 0.05


@asynccontextmanager
async def advisory_lease(
    name: str,
    *,
    engine: AsyncEngine | None = None,
) -> AsyncIterator[bool]:
    """Take a session-level lock of this name, and report whether it was free.

    The lock lives on the connection this holds open, so a process that stops
    releases it and the next caller of the same name takes it. The transaction
    is closed at once, because the hold is the connection and not the
    transaction.
    """
    async with (engine or get_engine()).connect() as connection:
        taken = bool(await connection.scalar(_TAKE, {"name": name}))
        await connection.commit()
        try:
            yield taken
        finally:
            if taken:
                await connection.execute(_RELEASE, {"name": name})
                await connection.commit()


@asynccontextmanager
async def setup_lock(
    conn: AsyncConnection[DictRow],
    name: str,
) -> AsyncIterator[None]:
    """Serialize schema setup without holding an active query during CONCURRENTLY DDL.

    A blocked ``pg_advisory_lock`` keeps a virtual transaction open, which
    deadlocks against the holder's ``CREATE INDEX CONCURRENTLY`` wait.
    """
    while True:
        cursor = await conn.execute(_SETUP_TRY_LOCK, (name,))
        row = await cursor.fetchone()
        if row is not None and bool(next(iter(row.values()))):
            break
        await asyncio.sleep(_SETUP_LOCK_POLL_SECONDS)
    try:
        yield
    finally:
        if not conn.closed:
            await conn.execute(_SETUP_UNLOCK, (name,))


__all__ = ["advisory_lease", "setup_lock"]
