"""Shared HTTP error classes for the FastAPI routers."""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

__all__ = [
    "BaseAPIException",
    "NotFoundError",
    "BadRequestError",
    "ConflictError",
    "ServiceUnavailableError",
    "register_command_error_handler",
]


class BaseAPIException(HTTPException):
    """Base exception for all standardized API errors.

    Inherits from FastAPI's HTTPException to integrate seamlessly
    with the framework's default exception handlers.
    """
    pass


class NotFoundError(BaseAPIException):
    """A ``404 Not Found`` for a missing entity.

    Args:
        name: Human-readable name of the missing entity — usually
            the file path, profile id, or M-code token. Rendered
            verbatim into the ``detail`` field; callers should keep
            it short (one sentence, no leading "Error:").
    """

    def __init__(self, name: str) -> None:
        super().__init__(status_code=404, detail=name)


class BadRequestError(BaseAPIException):
    """A ``400 Bad Request`` with a plain ``detail`` string.

    Args:
        msg: The operator-facing error message describing why
            the request was invalid.
    """

    def __init__(self, msg: str) -> None:
        super().__init__(status_code=400, detail=msg)


class ConflictError(BaseAPIException):
    """A ``409 Conflict`` for state-mismatch errors.

    The frontend toast layer turns ``409`` into a friendly "no
    program loaded" / "name already exists" surface.

    Args:
        msg: The message the operator reads detailing the conflict.
    """

    def __init__(self, msg: str) -> None:
        super().__init__(status_code=409, detail=msg)

class ServiceUnavailableError(BaseAPIException):
    """A ``503 Service Unavailable`` — a dependency (LinuxCNC, HAL, a
    camera upstream) cannot be reached right now.
    """

    def __init__(self, msg: str) -> None:
        super().__init__(status_code=503, detail=msg)


# @intent:INT-0045 Routers raise shared HTTP error classes with one response shape
async def _command_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    status_code = getattr(exc, "status_code", 500)
    return JSONResponse(status_code=status_code, content={"detail": getattr(exc, "detail", str(exc))})


# @intent:INT-0045 Routers raise shared HTTP error classes with one response shape
def register_command_error_handler(app: FastAPI) -> None:
    """Answer a hardware :class:`CommandError` with its own status code
    and ``detail`` (the same shape as an ``HTTPException``).

    Imported lazily: the system service uses this module too and must
    not load the LinuxCNC connection package.
    """
    from hardware.Connection.errors import CommandError

    app.add_exception_handler(CommandError, _command_error_handler)
