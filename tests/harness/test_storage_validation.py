from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.harness.session import DuplicateMessageError, NewMessage
from app.harness.session.models import MAX_COUNTER
from app.harness.session.storage.postgres import PostgresSessionStore
from app.providers.models.messages import AssistantMessage, ToolCall, UserMessage


pytestmark = [pytest.mark.unit, pytest.mark.anyio]


class NoConnectionEngine:
    dialect = SimpleNamespace(name="postgresql", driver="asyncpg")

    def execution_options(self, **options):
        assert options == {"isolation_level": "READ COMMITTED"}
        return self

    def begin(self):
        raise AssertionError("invalid input must be rejected before opening a transaction")

    def connect(self):
        raise AssertionError("invalid input must be rejected before acquiring a connection")


@pytest.fixture
def disconnected_store():
    return PostgresSessionStore(NoConnectionEngine())


@pytest.mark.parametrize("session_id", ["", "not-uuid", None, 12, uuid4(),
                                      "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"])
async def test_invalid_id_is_rejected_by_all_operations(disconnected_store, session_id):
    message = NewMessage(str(uuid4()), UserMessage(content="hi"))
    for operation in (
        lambda: disconnected_store.create_session(session_id),
        lambda: disconnected_store.get_session(session_id),
        lambda: disconnected_store.append_messages(session_id, [message], 0),
        lambda: disconnected_store.list_messages(session_id),
    ):
        with pytest.raises(ValueError, match="UUID"):
            await operation()


@pytest.mark.parametrize("revision", [-1, True, 1.0, "0", MAX_COUNTER + 1])
async def test_invalid_revision_before_transaction(disconnected_store, revision):
    with pytest.raises(ValueError, match="expected_revision"):
        await disconnected_store.append_messages(
            str(uuid4()), [NewMessage(str(uuid4()), UserMessage(content="hi"))], revision,
        )


@pytest.mark.parametrize("messages", [[], (), None, "bad", [UserMessage(content="hi")]])
async def test_invalid_batch_before_transaction(disconnected_store, messages):
    with pytest.raises(ValueError):
        await disconnected_store.append_messages(str(uuid4()), messages, 0)


async def test_invalid_message_id_before_transaction(disconnected_store):
    with pytest.raises(ValueError, match="message_id"):
        await disconnected_store.append_messages(
            str(uuid4()), [NewMessage("bad", UserMessage(content="hi"))], 0,
        )


async def test_codec_failure_before_transaction(disconnected_store):
    message = AssistantMessage(content="", finish_reason="tool_use", tool_calls=[
        ToolCall(id="c", name="t", arguments={"bad": object()}),
    ])
    with pytest.raises(ValueError, match="JSON"):
        await disconnected_store.append_messages(str(uuid4()), [NewMessage(str(uuid4()), message)], 0)


async def test_duplicate_ids_in_batch_before_transaction(disconnected_store):
    message = NewMessage(str(uuid4()), UserMessage(content="hi"))
    with pytest.raises(DuplicateMessageError):
        await disconnected_store.append_messages(str(uuid4()), [message, message], 0)


@pytest.mark.parametrize("kwargs", [
    {"after_seq": -1}, {"after_seq": True}, {"after_seq": MAX_COUNTER + 1},
    {"limit": 0}, {"limit": -1}, {"limit": 1001}, {"limit": True}, {"limit": "1"},
    {"until_seq": -1}, {"until_seq": False}, {"until_seq": 1.0},
    {"until_seq": MAX_COUNTER + 1},
])
async def test_pagination_boundaries_before_connection(disconnected_store, kwargs):
    with pytest.raises(ValueError):
        await disconnected_store.list_messages(str(uuid4()), **kwargs)


def test_other_dialects_are_rejected():
    for dialect in [SimpleNamespace(name="sqlite", driver="pysqlite"),
                    SimpleNamespace(name="postgresql", driver="psycopg")]:
        with pytest.raises(ValueError, match="postgresql\\+asyncpg"):
            PostgresSessionStore(SimpleNamespace(dialect=dialect))
