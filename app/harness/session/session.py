"""A local session handle backed by an injected SessionStore."""

from collections.abc import Sequence
from uuid import uuid4

from app.providers.models.messages import Message

from .errors import SessionNotFoundError
from .models import MAX_PAGE_SIZE, NewMessage, SessionRecord, _validate_integer
from .storage.base import SessionStore


class Session:
    """Tracks one revision and its history prefix, without SQL or a Python lock.

    Concurrent mutation of this object's local state by multiple coroutines is
    unsupported. PostgreSQL CAS protects persistence across independent handles;
    coordinating Runs for the same session belongs to the future Runtime layer.
    """

    def __init__(self, store: SessionStore, record: SessionRecord) -> None:
        self._store = store
        self._record = record

    @property
    def session_id(self) -> str:
        return self._record.id

    @property
    def revision(self) -> int:
        return self._record.revision

    @property
    def last_seq(self) -> int:
        return self._record.last_seq

    @classmethod
    async def create(cls, store: SessionStore) -> "Session":
        return cls(store, await store.create_session(str(uuid4())))

    @classmethod
    async def open(cls, store: SessionStore, session_id: str) -> "Session":
        record = await store.get_session(session_id)
        if record is None:
            raise SessionNotFoundError(f"session not found: {session_id}")
        return cls(store, record)

    async def append(self, messages: Sequence[NewMessage]) -> SessionRecord:
        record = await self._store.append_messages(
            self.session_id, messages, expected_revision=self.revision,
        )
        self._record = record
        return record

    async def refresh(self) -> SessionRecord:
        record = await self._store.get_session(self.session_id)
        if record is None:
            raise SessionNotFoundError(f"session not found: {self.session_id}")
        self._record = record
        return record

    async def get_messages(self, *, page_size: int = 100) -> list[Message]:
        """Restore the prefix recorded by this handle, without refreshing it."""
        _validate_integer(page_size, "page_size", minimum=1, maximum=MAX_PAGE_SIZE)
        record = self._record
        messages: list[Message] = []
        after_seq = 0
        while after_seq < record.last_seq:
            page = await self._store.list_messages(
                record.id, after_seq=after_seq, limit=page_size, until_seq=record.last_seq,
            )
            if not page:
                raise RuntimeError("stored session history is shorter than its last_seq")
            messages.extend(item.message for item in page)
            after_seq = page[-1].seq
        return messages
