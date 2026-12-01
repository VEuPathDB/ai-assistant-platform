from collections.abc import AsyncGenerator
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import insert, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool
from tests._host_schema import HOST_USERS

from assistant_core.migrate import alembic_config, upgrade_head
from assistant_core.persistence.models import Base

BEFORE = "2026_11_07_0006"
_NAMES = {
    "New Conversation": "",
    "New Conversation (2)": "",
    "New Conversation notes": "New Conversation notes",
    "New Conversation ()": "New Conversation ()",
    "Kinases": "Kinases",
}


def _migrate_before(connection: Connection) -> None:
    config = alembic_config()
    config.attributes["connection"] = connection
    command.upgrade(config, BEFORE)


@pytest.fixture
async def engine(db_engine: AsyncEngine) -> AsyncGenerator[AsyncEngine]:
    name = "assistant_core_placeholder_names"
    admin = create_async_engine(
        db_engine.url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
    )
    async with admin.connect() as connection:
        await connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}"')
        await connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
    await admin.dispose()
    fresh = create_async_engine(db_engine.url.set(database=name), poolclass=NullPool)
    try:
        yield fresh
    finally:
        await fresh.dispose()


async def test_the_chain_clears_only_the_placeholder_names(
    engine: AsyncEngine,
) -> None:
    user_id = uuid4()
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[HOST_USERS])
        await connection.run_sync(_migrate_before)
        await connection.execute(insert(HOST_USERS).values(id=user_id))
        for name in _NAMES:
            await connection.execute(
                text(
                    "INSERT INTO conversations (id, user_id, site_id, name)"
                    " VALUES (:id, :user_id, 'plasmodb', :name)"
                ),
                {"id": str(uuid4()), "user_id": str(user_id), "name": name},
            )
        await connection.run_sync(upgrade_head)
    async with engine.connect() as connection:
        rows = await connection.execute(text("SELECT name FROM conversations"))

    assert sorted(rows.scalars()) == sorted(_NAMES.values())
