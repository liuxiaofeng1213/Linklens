"""PostgreSQL persistence with one CAS and one atomic insert batch."""

from collections.abc import Sequence

from sqlalchemy import insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from ..errors import (
    DuplicateMessageError, SessionAlreadyExistsError, SessionConflictError,
    SessionNotFoundError,
)
from ..models import (
    MAX_PAGE_SIZE, NewMessage, SessionRecord, StoredMessage, _validate_id,
    _validate_integer,
)
from .codec import decode_message, encode_message
from .schema import agent_messages, agent_sessions


class PostgresSessionStore:
    """The caller owns the injected engine and must dispose it when finished.

    Each operation acquires its own connection. READ COMMITTED lets a losing CAS
    observe the winning commit and report SessionConflictError without retrying.
    """

    def __init__(self, engine: AsyncEngine) -> None:
        if engine.dialect.name != "postgresql" or engine.dialect.driver != "asyncpg":
            raise ValueError("PostgresSessionStore requires a postgresql+asyncpg engine")
        self._engine = engine.execution_options(isolation_level="READ COMMITTED")

    async def create_session(self, session_id: str) -> SessionRecord:
        _validate_id(session_id, "session_id")
        try:
            async with self._engine.begin() as connection:
                result = await connection.execute(
                    insert(agent_sessions).values(id=session_id, revision=0, last_seq=0)
                    .returning(agent_sessions.c.id, agent_sessions.c.revision, agent_sessions.c.last_seq)
                )
                record = _record(result.mappings().one())
        except IntegrityError as exc:
            if _unique_constraint(exc, "pk_agent_sessions"):
                raise SessionAlreadyExistsError(f"session already exists: {session_id}") from exc
            raise
        return record

    async def get_session(self, session_id: str) -> SessionRecord | None:
        _validate_id(session_id, "session_id")
        async with self._engine.connect() as connection:
            result = await connection.execute(
                select(agent_sessions).where(agent_sessions.c.id == session_id)
            )
            row = result.mappings().one_or_none()
        return None if row is None else _record(row)

    async def append_messages(
        self, session_id: str, messages: Sequence[NewMessage], expected_revision: int,
    ) -> SessionRecord:
        _validate_id(session_id, "session_id")
        _validate_integer(expected_revision, "expected_revision")
        if not isinstance(messages, Sequence) or isinstance(messages, (str, bytes)) or not messages:
            raise ValueError("messages must be a nonempty sequence of NewMessage")
        # Validate and build detached JSON payloads before acquiring a connection
        # to keep codec work out of the CAS row lock lifetime. The driver still
        # performs its normal JSONB parameter binding during INSERT.
        rows = []
        ids: set[str] = set()
        for item in messages:
            if not isinstance(item, NewMessage):
                raise ValueError("messages must contain NewMessage objects")
            _validate_id(item.id, "message_id")
            if item.id in ids:
                raise DuplicateMessageError(f"duplicate message ID in batch: {item.id}")
            ids.add(item.id)
            rows.append({"id": item.id, "session_id": session_id,
                         "payload": encode_message(item.message)})
        count = len(rows)
        try:
            async with self._engine.begin() as connection:
                result = await connection.execute(
                    update(agent_sessions)
                    .where(agent_sessions.c.id == session_id,
                           agent_sessions.c.revision == expected_revision)
                    .values(revision=agent_sessions.c.revision + 1,
                            last_seq=agent_sessions.c.last_seq + count)
                    .returning(agent_sessions.c.id, agent_sessions.c.revision, agent_sessions.c.last_seq)
                )
                row = result.mappings().one_or_none()
                if row is None:
                    exists = await connection.scalar(
                        select(agent_sessions.c.id).where(agent_sessions.c.id == session_id)
                    )
                    if exists is None:
                        raise SessionNotFoundError(f"session not found: {session_id}")
                    raise SessionConflictError(
                        f"session {session_id} no longer has revision {expected_revision}"
                    )
                record = _record(row)
                first_seq = record.last_seq - count + 1
                for offset, item in enumerate(rows):
                    item["seq"] = first_seq + offset
                await connection.execute(insert(agent_messages), rows)
        except IntegrityError as exc:
            if _unique_constraint(exc, "pk_agent_messages"):
                raise DuplicateMessageError("a message ID already exists") from exc
            raise
        # The transaction context has committed successfully before returning.
        return record

    async def list_messages(
        self, session_id: str, after_seq: int = 0, limit: int = 100,
        until_seq: int | None = None,
    ) -> list[StoredMessage]:
        _validate_id(session_id, "session_id")
        _validate_integer(after_seq, "after_seq")
        _validate_integer(limit, "limit", minimum=1, maximum=MAX_PAGE_SIZE)
        if until_seq is not None:
            _validate_integer(until_seq, "until_seq")
        statement = select(agent_messages).where(
            agent_messages.c.session_id == session_id, agent_messages.c.seq > after_seq,
        )
        if until_seq is not None:
            statement = statement.where(agent_messages.c.seq <= until_seq)
        statement = statement.order_by(agent_messages.c.seq.asc()).limit(limit)
        async with self._engine.connect() as connection:
            exists = await connection.scalar(
                select(agent_sessions.c.id).where(agent_sessions.c.id == session_id)
            )
            if exists is None:
                raise SessionNotFoundError(f"session not found: {session_id}")
            result = await connection.execute(statement)
            rows = result.mappings().all()
        return [StoredMessage(
            id=row["id"], session_id=row["session_id"], seq=row["seq"],
            message=decode_message(row["payload"]),
        ) for row in rows]


def _record(row: RowMapping) -> SessionRecord:
    return SessionRecord(id=row["id"], revision=row["revision"], last_seq=row["last_seq"])


def _unique_constraint(error: IntegrityError, name: str) -> bool:
    # SQLAlchemy's asyncpg adapter keeps SQLSTATE on orig and the driver's
    # constraint_name on its cause. Match the named constraint, not error text.
    cause = error.orig
    while cause is not None:
        if (getattr(cause, "sqlstate", None) == "23505"
                and getattr(cause, "constraint_name", None) == name):
            return True
        cause = cause.__cause__
    return False
