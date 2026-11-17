"""Persistence records; message types belong to the Provider layer."""

from dataclasses import dataclass
from uuid import UUID

from app.providers.models.messages import Message


MAX_COUNTER = 2**63 - 1
MAX_PAGE_SIZE = 1000


@dataclass(frozen=True)
class SessionRecord:
    id: str
    revision: int
    last_seq: int


@dataclass(frozen=True)
class NewMessage:
    id: str
    message: Message


@dataclass(frozen=True)
class StoredMessage:
    id: str
    session_id: str
    seq: int
    message: Message


def _validate_id(value: str, name: str) -> None:
    """Require canonical UUID strings so aliases cannot change identity."""
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a canonical UUID string")
    try:
        canonical = str(UUID(value))
    except ValueError as exc:
        raise ValueError(f"{name} must be a canonical UUID string") from exc
    if canonical != value:
        raise ValueError(f"{name} must be a canonical UUID string")


def _validate_integer(value: int, name: str, *, minimum: int = 0,
                      maximum: int = MAX_COUNTER) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer between {minimum} and {maximum}")
