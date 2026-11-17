import asyncio
from uuid import UUID, uuid4

import pytest

from app.harness.session import (
    NewMessage, Session, SessionConflictError, SessionNotFoundError, SessionRecord, StoredMessage,
)
from app.providers.models.messages import UserMessage


pytestmark = [pytest.mark.unit, pytest.mark.anyio]


class StubStore:
    """Controllable Protocol test double, not an alternate storage backend."""

    def __init__(self):
        self.record = SessionRecord(str(uuid4()), 0, 0)
        self.pages = []
        self.list_calls = []
        self.append_calls = []
        self.error = None
        self.entered = asyncio.Event()
        self.release = None

    async def create_session(self, session_id):
        self.record = SessionRecord(session_id, 0, 0)
        return self.record

    async def get_session(self, session_id):
        return self.record

    async def append_messages(self, session_id, messages, expected_revision):
        self.append_calls.append((session_id, messages, expected_revision))
        self.entered.set()
        if self.release is not None:
            await self.release.wait()
        if self.error is not None:
            raise self.error
        return self.record

    async def list_messages(self, session_id, after_seq=0, limit=100, until_seq=None):
        self.list_calls.append((session_id, after_seq, limit, until_seq))
        return self.pages.pop(0)


async def test_create_and_open_use_injected_store():
    store = StubStore()
    session = await Session.create(store)
    assert str(UUID(session.session_id)) == session.session_id
    assert (session.revision, session.last_seq) == (0, 0)
    reopened = await Session.open(store, session.session_id)
    assert reopened.session_id == session.session_id
    assert await reopened.get_messages() == []


async def test_open_missing_session_raises():
    store = StubStore()
    store.record = None
    with pytest.raises(SessionNotFoundError):
        await Session.open(store, str(uuid4()))


async def test_append_updates_local_metadata_only_after_store_success():
    store = StubStore()
    session = await Session.create(store)
    batch = [NewMessage(str(uuid4()), UserMessage(content="hello"))]
    store.record = SessionRecord(session.session_id, 1, 1)
    store.release = asyncio.Event()
    task = asyncio.create_task(session.append(batch))
    await store.entered.wait()
    assert (session.revision, session.last_seq) == (0, 0)
    store.release.set()
    assert await task == store.record
    assert (session.revision, session.last_seq) == (1, 1)
    assert store.append_calls == [(session.session_id, batch, 0)]
    assert store.append_calls[0][1][0].id == batch[0].id


@pytest.mark.parametrize("error", [SessionConflictError("conflict"), RuntimeError("commit failed")])
async def test_failed_append_keeps_local_revision_without_retry(error):
    store = StubStore()
    session = await Session.create(store)
    store.error = error
    store.record = SessionRecord(session.session_id, 9, 20)
    with pytest.raises(type(error)):
        await session.append([NewMessage(str(uuid4()), UserMessage(content="hello"))])
    assert (session.revision, session.last_seq) == (0, 0)
    assert len(store.append_calls) == 1
    await session.refresh()
    assert (session.revision, session.last_seq) == (9, 20)


async def test_failed_refresh_preserves_metadata():
    store = StubStore()
    session = await Session.create(store)
    store.record = None
    with pytest.raises(SessionNotFoundError):
        await session.refresh()
    assert session.revision == 0


async def test_all_pages_use_captured_local_last_seq_without_refresh():
    store = StubStore()
    store.record = SessionRecord(store.record.id, 2, 3)
    session = await Session.open(store, store.record.id)
    messages = [UserMessage(content=str(i)) for i in range(3)]
    stored = [StoredMessage(str(uuid4()), session.session_id, i + 1, message)
              for i, message in enumerate(messages)]
    store.pages = [stored[:2], stored[2:]]
    store.record = SessionRecord(session.session_id, 3, 4)
    assert await session.get_messages(page_size=2) == messages
    assert store.list_calls == [(session.session_id, 0, 2, 3), (session.session_id, 2, 2, 3)]
    assert session.last_seq == 3
    await session.refresh()
    assert session.last_seq == 4


@pytest.mark.parametrize("page_size", [0, -1, True, 1001, 1.5])
async def test_page_size_is_validated_even_for_empty_history(page_size):
    store = StubStore()
    session = await Session.create(store)
    with pytest.raises(ValueError):
        await session.get_messages(page_size=page_size)
    assert store.list_calls == []


async def test_incomplete_history_is_reported():
    store = StubStore()
    store.record = SessionRecord(store.record.id, 1, 1)
    session = await Session.open(store, store.record.id)
    store.pages = [[]]
    with pytest.raises(RuntimeError, match="shorter"):
        await session.get_messages()
