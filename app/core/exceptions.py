"""Domain errors and their translation to HTTP. Services must not raise HTTPException."""

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse


class DomainError(Exception):
    code: str = "domain_error"
    message: str = "A domain error occurred."

    def __init__(self, message: str | None = None, **details: Any) -> None:
        self.message = message or self.message
        self.details = details
        super().__init__(self.message)


class NotFoundError(DomainError):
    code = "not_found"

    def __init__(self, resource: str, identifier: Any = None) -> None:
        message = (
            f"{resource} not found"
            if identifier is None
            else f"{resource} '{identifier}' not found"
        )
        super().__init__(message, resource=resource)


class ConflictError(DomainError):
    code = "conflict"
    message = "That conflicts with something that already exists."


class ValidationError(DomainError):
    code = "validation_error"
    message = "The request is not valid."


class AuthenticationError(DomainError):
    code = "authentication_error"
    message = "Not authenticated."


class PermissionError_(DomainError):
    code = "permission_denied"
    message = "You do not have permission to perform this action."


EXCEPTION_STATUS_CODES: dict[type[DomainError], int] = {
    NotFoundError: status.HTTP_404_NOT_FOUND,
    ConflictError: status.HTTP_409_CONFLICT,
    ValidationError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    AuthenticationError: status.HTTP_401_UNAUTHORIZED,
    PermissionError_: status.HTTP_403_FORBIDDEN,
}


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def handle_domain_error(_: Request, exc: DomainError) -> JSONResponse:
        status_code = EXCEPTION_STATUS_CODES.get(type(exc), status.HTTP_400_BAD_REQUEST)
        return JSONResponse(
            status_code=status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details or None,
                }
            },
        )
