import asyncio
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import event, select, text, update
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.harness.session import (
    DuplicateMessageError, NewMessage, Session, SessionAlreadyExistsError,
    SessionConflictError, SessionNotFoundError, SessionRecord,
)
from app.harness.session.storage.postgres import PostgresSessionStore
from app.harness.session.storage.schema import agent_messages, agent_sessions, metadata
from app.providers.models.messages import AssistantMessage, ToolCall, ToolMessage, UserMessage
from .conftest import run_migration
from .test_codec import example_messages


pytestmark = [pytest.mark.postgres, pytest.mark.anyio]


def new_messages(messages=None, *, count=1):
    if messages is None:
        messages = [UserMessage(content=f"message {i}") for i in range(count)]
    return [NewMessage(str(uuid4()), message) for message in messages]


async def test_create_get_and_duplicate_session(postgres_store):
    session_id = str(uuid4())
    record = await postgres_store.create_session(session_id)
    assert record == SessionRecord(session_id, 0, 0)
    assert await postgres_store.get_session(session_id) == record
    assert await postgres_store.get_session(str(uuid4())) is None
    assert await postgres_store.list_messages(session_id) == []
    with pytest.raises(SessionAlreadyExistsError):
        await postgres_store.create_session(session_id)
    assert await postgres_store.get_session(session_id) == record


async def test_missing_session_operations(postgres_store):
    session_id = str(uuid4())
    with pytest.raises(SessionNotFoundError):
        await postgres_store.append_messages(session_id, new_messages(), 0)
    for kwargs in ({}, {"until_seq": 0}, {"after_seq": 10, "until_seq": 2}):
        with pytest.raises(SessionNotFoundError):
            await postgres_store.list_messages(session_id, **kwargs)
    with pytest.raises(SessionNotFoundError):
        await Session.open(postgres_store, session_id)


async def test_full_message_jsonb_roundtrip(postgres_store, postgres_engine):
    session = await Session.create(postgres_store)
    messages = example_messages()
    batch = new_messages(messages)
    await session.append(batch)
    stored = await postgres_store.list_messages(session.session_id)
    assert [item.message for item in stored] == messages
    assert [type(item.message) for item in stored] == [type(item) for item in messages]
    assert [item.id for item in stored] == [item.id for item in batch]
    assert all(item.session_id == session.session_id for item in stored)
    assistant = stored[1].message
    assert type(assistant.tool_calls[0]) is ToolCall
    assert assistant.tool_calls[1].arguments_error == "truncated JSON"
    assert type(stored[2].message) is ToolMessage
    async with postgres_engine.connect() as connection:
        kind = await connection.scalar(text("SELECT pg_typeof(payload)::text FROM agent_messages LIMIT 1"))
        payload = await connection.scalar(select(agent_messages.c.payload).where(agent_messages.c.id == batch[0].id))
    assert kind == "jsonb"
    assert payload == {"v": 1, "type": "user", "message": {"role": "user", "content": "你好\n🙂"}}


async def test_batch_sequences_and_revision_per_commit(postgres_store):
    session_id = str(uuid4())
    await postgres_store.create_session(session_id)
    first = await postgres_store.append_messages(session_id, new_messages(count=3), 0)
    second = await postgres_store.append_messages(session_id, new_messages(count=2), 1)
    assert first == SessionRecord(session_id, 1, 3)
    assert second == SessionRecord(session_id, 2, 5)
    assert [item.seq for item in await postgres_store.list_messages(session_id)] == [1, 2, 3, 4, 5]


async def test_stale_revision_does_not_change_database_or_local_handle(postgres_store):
    first = await Session.create(postgres_store)
    stale = await Session.open(postgres_store, first.session_id)
    await first.append(new_messages(count=2))
    with pytest.raises(SessionConflictError):
        await stale.append(new_messages())
    assert (stale.revision, stale.last_seq) == (0, 0)
    assert await postgres_store.get_session(first.session_id) == SessionRecord(first.session_id, 1, 2)
    await stale.refresh()
    assert (stale.revision, stale.last_seq) == (1, 2)


async def test_two_blocked_cas_requests_cannot_both_commit(postgres_store, postgres_engine):
    first = await Session.create(postgres_store)
    second = await Session.open(PostgresSessionStore(postgres_engine), first.session_id)
    both_started = asyncio.Event()
    connections = set()

    def observe(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE agent_sessions"):
            connections.add(id(connection))
            if len(connections) == 2:
                both_started.set()

    tasks = []
    try:
        # Hold the row with an unchanged revision until both independent
        # connections have issued UPDATE. This makes contention deterministic.
        async with postgres_engine.begin() as blocker:
            await blocker.execute(update(agent_sessions).where(agent_sessions.c.id == first.session_id)
                                  .values(revision=agent_sessions.c.revision))
            event.listen(postgres_engine.sync_engine, "before_cursor_execute", observe)
            tasks = [asyncio.create_task(handle.append(new_messages())) for handle in (first, second)]
            await asyncio.wait_for(both_started.wait(), timeout=10)
        results = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=10)
    finally:
        event.remove(postgres_engine.sync_engine, "before_cursor_execute", observe)
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
    assert len(connections) == 2
    assert sum(isinstance(item, SessionRecord) for item in results) == 1
    assert sum(isinstance(item, SessionConflictError) for item in results) == 1
    assert sorted(handle.revision for handle in (first, second)) == [0, 1]
    assert await postgres_store.get_session(first.session_id) == SessionRecord(first.session_id, 1, 1)
    assert len(await postgres_store.list_messages(first.session_id)) == 1


async def test_database_failure_after_cas_rolls_back_entire_batch(postgres_store, postgres_engine):
    session = await Session.create(postgres_store)
    original = new_messages()
    await session.append(original)
    async with postgres_engine.begin() as connection:
        await connection.execute(text(
            "ALTER TABLE agent_messages ADD CONSTRAINT test_reject_content "
            "CHECK (payload -> 'message' ->> 'content' <> 'reject')"
        ))
    batch = new_messages([UserMessage(content="accepted first"), UserMessage(content="reject")])
    with pytest.raises(IntegrityError):
        await session.append(batch)
    assert (session.revision, session.last_seq) == (1, 1)
    assert await postgres_store.get_session(session.session_id) == SessionRecord(session.session_id, 1, 1)
    assert [item.id for item in await postgres_store.list_messages(session.session_id)] == [original[0].id]
    await session.append([batch[0]])
    assert (session.revision, session.last_seq) == (2, 2)
    assert [item.seq for item in await postgres_store.list_messages(session.session_id)] == [1, 2]


async def test_commit_time_failure_preserves_database_and_local_state(postgres_store, postgres_engine):
    session = await Session.create(postgres_store)
    async with postgres_engine.begin() as connection:
        await connection.execute(text("""
            CREATE FUNCTION test_reject_commit() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'test commit failure'; RETURN NEW; END $$
        """))
        await connection.execute(text("""
            CREATE CONSTRAINT TRIGGER test_commit_failure AFTER INSERT ON agent_messages
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION test_reject_commit()
        """))
    batch = new_messages(count=2)
    with pytest.raises(DBAPIError, match="test commit failure"):
        await session.append(batch)
    assert (session.revision, session.last_seq) == (0, 0)
    assert await postgres_store.get_session(session.session_id) == SessionRecord(session.session_id, 0, 0)
    assert await postgres_store.list_messages(session.session_id) == []
    async with postgres_engine.begin() as connection:
        await connection.execute(text("DROP TRIGGER test_commit_failure ON agent_messages"))
    await session.append(batch)
    assert (session.revision, session.last_seq) == (1, 2)


async def test_repeated_message_ids_roll_back_cas_and_prior_inserts(postgres_store):
    session = await Session.create(postgres_store)
    original = new_messages()
    await session.append(original)
    fresh = new_messages()
    for batch in ([fresh[0], fresh[0]], [fresh[0], original[0]]):
        with pytest.raises(DuplicateMessageError):
            await session.append(batch)
        assert await postgres_store.get_session(session.session_id) == SessionRecord(session.session_id, 1, 1)
        assert [item.id for item in await postgres_store.list_messages(session.session_id)] == [original[0].id]
    other = await Session.create(postgres_store)
    with pytest.raises(DuplicateMessageError):
        await other.append(original)
    assert await postgres_store.get_session(other.session_id) == SessionRecord(other.session_id, 0, 0)


async def test_keyset_pages_have_no_duplicates_or_omissions(postgres_store):
    session = await Session.create(postgres_store)
    batch = new_messages(count=11)
    await session.append(batch[:7])
    await session.append(batch[7:])
    collected = []
    after_seq = 0
    while True:
        page = await postgres_store.list_messages(session.session_id, after_seq=after_seq, limit=3)
        if not page:
            break
        assert len(page) <= 3
        collected.extend(page)
        after_seq = page[-1].seq
    assert [item.seq for item in collected] == list(range(1, 12))
    assert [item.id for item in collected] == [item.id for item in batch]
    other = await Session.create(postgres_store)
    await other.append(new_messages())
    assert await postgres_store.list_messages(session.session_id, after_seq=11) == []


async def test_upper_bound_order_and_limit_are_in_sql(postgres_store, postgres_engine):
    session = await Session.create(postgres_store)
    await session.append(new_messages(count=6))
    statements = []

    def capture(connection, cursor, statement, parameters, context, executemany):
        if "FROM agent_messages" in statement:
            statements.append(statement)

    event.listen(postgres_engine.sync_engine, "before_cursor_execute", capture)
    try:
        page = await postgres_store.list_messages(session.session_id, after_seq=1, until_seq=4, limit=2)
    finally:
        event.remove(postgres_engine.sync_engine, "before_cursor_execute", capture)
    assert [item.seq for item in page] == [2, 3]
    assert len(statements) == 1
    sql = statements[0]
    assert "agent_messages.seq >" in sql
    assert "agent_messages.seq <=" in sql
    assert "ORDER BY agent_messages.seq ASC" in sql
    assert "LIMIT" in sql
    assert await postgres_store.list_messages(session.session_id, until_seq=0) == []
    assert await postgres_store.list_messages(session.session_id, after_seq=4, until_seq=2) == []


async def test_snapshot_prefix_survives_appends_between_pages(postgres_store):
    session = await Session.create(postgres_store)
    batch = new_messages(count=5)
    await session.append(batch)
    reader = await Session.open(postgres_store, session.session_id)
    writer = await Session.open(postgres_store, session.session_id)
    original_list = postgres_store.list_messages
    calls = []

    async def append_between_pages(session_id, after_seq=0, limit=100, until_seq=None):
        page = await original_list(session_id, after_seq, limit, until_seq)
        calls.append(until_seq)
        if len(calls) == 1:
            await writer.append(new_messages([UserMessage(content="later")]))
        return page

    postgres_store.list_messages = append_between_pages
    assert await reader.get_messages(page_size=2) == [item.message for item in batch]
    assert calls == [5, 5, 5]
    assert (reader.revision, reader.last_seq) == (1, 5)
    await reader.refresh()
    assert len(await reader.get_messages(page_size=2)) == 6


async def test_new_store_and_session_restore_persisted_history(postgres_store, postgres_engine):
    session = await Session.create(postgres_store)
    batch = new_messages(example_messages())
    await session.append(batch)
    fresh_store = PostgresSessionStore(postgres_engine)
    fresh_session = await Session.open(fresh_store, session.session_id)
    assert fresh_session is not session
    assert fresh_session.revision == 1
    assert fresh_session.last_seq == len(batch)
    assert await fresh_session.get_messages(page_size=2) == [item.message for item in batch]


async def test_schema_is_migrated_and_matches_metadata(postgres_engine):
    def inspect_schema(connection):
        inspector = sa.inspect(connection)
        assert set(inspector.get_table_names()) == {
            "agent_sessions", "agent_messages", "harness_alembic_version",
        }
        columns = {item["name"]: item for item in inspector.get_columns("agent_messages")}
        assert isinstance(columns["payload"]["type"], JSONB)
        assert isinstance(columns["id"]["type"], UUID)
        context = MigrationContext.configure(connection, opts={"version_table": "harness_alembic_version"})
        assert compare_metadata(context, metadata) == []

    async with postgres_engine.connect() as connection:
        await connection.run_sync(inspect_schema)


async def test_harness_migration_downgrade_and_upgrade(postgres_engine):
    async with postgres_engine.begin() as connection:
        await connection.run_sync(lambda sync: run_migration(sync, "base", downgrade=True))
        tables = await connection.run_sync(lambda sync: sa.inspect(sync).get_table_names())
        assert tables == ["harness_alembic_version"]
        await connection.run_sync(run_migration)
        record = await connection.scalar(text("SELECT version_num FROM harness_alembic_version"))
        assert record == "0001_agent_sessions"
