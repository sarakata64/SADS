"""Exception hierarchy shared by all SADS modules."""


class SADSError(Exception):
    """Base class for every error raised deliberately by SADS."""


class ConfigurationError(SADSError):
    """Invalid or missing configuration."""


class NotFoundError(SADSError):
    """A referenced object does not exist."""


class IllegalTransitionError(SADSError):
    """A task state change that the state machine does not allow."""


class GuardFailedError(SADSError):
    """A transition is allowed in principle but its precondition is not met."""


class DirectStateMutationError(SADSError):
    """Code tried to set ``Task.state`` without going through the state machine."""


class ConcurrentModificationError(SADSError):
    """Another writer changed the same row first (optimistic locking)."""
