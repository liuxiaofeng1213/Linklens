"""Business-independent persistence contract."""

from collections.abc import Sequence
from typing import Protocol

from ..models import NewMessage, SessionRecord, StoredMessage


class SessionStore(Protocol):
    async def create_session(self, session_id: str) -> SessionRecord:
        """Create revision=0, last_seq=0; reject an existing ID."""
        ...

    async def get_session(self, session_id: str) -> SessionRecord | None:
        ...

    async def append_messages(
        self, session_id: str, messages: Sequence[NewMessage], expected_revision: int,
    ) -> SessionRecord:
        """Atomically append a nonempty batch using CAS; never retry implicitly."""
        ...

    async def list_messages(
        self, session_id: str, after_seq: int = 0, limit: int = 100,
        until_seq: int | None = None,
    ) -> list[StoredMessage]:
        """Read after_seq < seq <= until_seq, ascending, with a database LIMIT.

        An absent upper bound reads all later messages, subject to the limit.
        Raise SessionNotFoundError for a missing session, even for empty ranges.
        """
        ...
