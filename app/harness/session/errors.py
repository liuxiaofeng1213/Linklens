"""Storage errors shared by Session and its implementations."""


class SessionError(Exception):
    """Base class for session persistence errors."""


class SessionAlreadyExistsError(SessionError):
    pass


class SessionNotFoundError(SessionError):
    pass


class SessionConflictError(SessionError):
    pass


class DuplicateMessageError(SessionError):
    pass
