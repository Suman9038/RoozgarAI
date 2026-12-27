from typing import Any, Callable
from fastapi import FastAPI, status
from fastapi.requests import Request
from fastapi.responses import JSONResponse


class RoozgarAIException(Exception):
    """Base class for all domain exceptions in Roozgar AI."""

    def __init__(self, message: str | None = None, status_code: int = status.HTTP_400_BAD_REQUEST):
        self.message = message
        self.status_code = status_code

    def __str__(self) -> str:
        return self.message or "An error occurred"


class InvalidToken(RoozgarAIException):
    pass


class RevokedToken(RoozgarAIException):
    pass


class AccessTokenRequired(RoozgarAIException):
    pass


class RefreshTokenRequired(RoozgarAIException):
    pass


class UserAlreadyExists(RoozgarAIException):
    pass


class UserNotExists(RoozgarAIException):
    pass


class TokenGenerationFailed(RoozgarAIException):
    pass


class InvalidCredentials(RoozgarAIException):
    pass


class InsufficientPermission(RoozgarAIException):
    pass


# Backward-compatible alias for typo in earlier draft
InsufficentPermission = InsufficientPermission


class VerificationTokenExpired(RoozgarAIException):
    pass


class VerificationTokenInvalid(RoozgarAIException):
    pass


class EmailCooldownActive(RoozgarAIException):
    pass


class PasswordResetTokenExpired(RoozgarAIException):
    pass


class PasswordResetTokenInvalid(RoozgarAIException):
    pass


class AccountNotVerified(RoozgarAIException):
    pass


class UnsupportedFileType(RoozgarAIException):
    pass


class DocumentParseError(RoozgarAIException):
    pass


class StorageError(RoozgarAIException):
    pass


def create_exception_handler(
    status_code: int, initial_detail: dict[str, Any]
) -> Callable[[Request, RoozgarAIException], JSONResponse]:
    async def exception_handler(_request: Request, exc: RoozgarAIException) -> JSONResponse:
        return JSONResponse(
            status_code=status_code,
            content={
                **initial_detail,
                "detail": exc.message if exc.message else initial_detail.get("message", "An error occurred"),
            },
        )

    return exception_handler


_EXCEPTION_MAP: list[tuple[type[RoozgarAIException], int, dict[str, Any]]] = [
    (
        UserAlreadyExists,
        status.HTTP_409_CONFLICT,
        {"message": "User with email already exists", "error_code": "ERR_USER_ALREADY_EXISTS"},
    ),
    (
        UserNotExists,
        status.HTTP_404_NOT_FOUND,
        {"message": "User with email does not exist", "error_code": "ERR_USER_NOT_EXISTS"},
    ),
    (
        TokenGenerationFailed,
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        {"message": "Token generation failed", "error_code": "ERR_TOKEN_GENERATION_FAILED"},
    ),
    (
        InvalidCredentials,
        status.HTTP_401_UNAUTHORIZED,
        {"message": "Invalid email or password", "error_code": "ERR_INVALID_CREDENTIALS"},
    ),
    (
        InsufficientPermission,
        status.HTTP_403_FORBIDDEN,
        {"message": "You don't have permission to perform this action", "error_code": "ERR_INSUFFICIENT_PERMISSION"},
    ),
    (
        InvalidToken,
        status.HTTP_401_UNAUTHORIZED,
        {"message": "Token is invalid or expired", "error_code": "ERR_INVALID_TOKEN"},
    ),
    (
        RevokedToken,
        status.HTTP_401_UNAUTHORIZED,
        {"message": "Token is invalid or has been revoked", "error_code": "ERR_REVOKED_TOKEN"},
    ),
    (
        AccessTokenRequired,
        status.HTTP_401_UNAUTHORIZED,
        {
            "message": "Please provide a valid access token. A refresh token was provided instead.",
            "error_code": "ERR_ACCESS_TOKEN_REQUIRED",
        },
    ),
    (
        RefreshTokenRequired,
        status.HTTP_401_UNAUTHORIZED,
        {
            "message": "Please provide a valid refresh token. An access token was provided instead.",
            "error_code": "ERR_REFRESH_TOKEN_REQUIRED",
        },
    ),
    (
        VerificationTokenExpired,
        status.HTTP_401_UNAUTHORIZED,
        {
            "message": "The verification token is expired. Please request a new verification email.",
            "error_code": "ERR_VERIFICATION_TOKEN_EXPIRED",
        },
    ),
    (
        VerificationTokenInvalid,
        status.HTTP_401_UNAUTHORIZED,
        {"message": "Verification token is invalid", "error_code": "ERR_VERIFICATION_TOKEN_INVALID"},
    ),
    (
        EmailCooldownActive,
        status.HTTP_429_TOO_MANY_REQUESTS,
        {"message": "Please wait before requesting another email.", "error_code": "ERR_EMAIL_SET_TO_COOLDOWN"},
    ),
    (
        PasswordResetTokenExpired,
        status.HTTP_401_UNAUTHORIZED,
        {
            "message": "The password reset token is expired. Please request a new reset email.",
            "error_code": "ERR_PASSWORD_RESET_TOKEN_EXPIRED",
        },
    ),
    (
        PasswordResetTokenInvalid,
        status.HTTP_401_UNAUTHORIZED,
        {"message": "Password reset token is invalid", "error_code": "ERR_PASSWORD_RESET_TOKEN_INVALID"},
    ),
    (
        AccountNotVerified,
        status.HTTP_403_FORBIDDEN,
        {"message": "Your account is not verified. Please verify your account.", "error_code": "ERR_ACCOUNT_NOT_VERIFIED"},
    ),
    (
        UnsupportedFileType,
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        {"message": "Unsupported file type. Only PDF and DOCX are allowed.", "error_code": "ERR_UNSUPPORTED_FILE_TYPE"},
    ),
    (
        DocumentParseError,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        {"message": "Could not extract text from the uploaded document.", "error_code": "ERR_DOCUMENT_PARSE_FAILED"},
    ),
    (
        StorageError,
        status.HTTP_502_BAD_GATEWAY,
        {"message": "Storage operation failed.", "error_code": "ERR_STORAGE_FAILED"},
    ),
]


def register_exception_handlers(app: FastAPI) -> None:
    for exc_cls, code, detail in _EXCEPTION_MAP:
        app.add_exception_handler(exc_cls, create_exception_handler(code, detail))

    @app.exception_handler(RoozgarAIException)
    async def _fallback_handler(_request: Request, exc: RoozgarAIException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"message": str(exc), "error_code": "ERR_APP_ERROR", "detail": str(exc)},
        )
