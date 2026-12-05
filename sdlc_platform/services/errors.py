"""Domain errors -- mapped to HTTP status codes in one place (api/app.py)."""


class DomainError(Exception):
    status_code = 400


class NotFoundError(DomainError):
    status_code = 404


class ConflictError(DomainError):
    """Optimistic-concurrency or state-machine violation (stale version,
    already-decided approval, run busy)."""
    status_code = 409


class PermissionDeniedError(DomainError):
    status_code = 403


class ValidationFailedError(DomainError):
    status_code = 422


class IntegrationNotConfiguredError(DomainError):
    """An external system needed for this action has no credentials."""
    status_code = 424
