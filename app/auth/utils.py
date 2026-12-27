import uuid
from datetime import datetime, timedelta, timezone

import jwt
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from passlib.context import CryptContext

from app.core.config import settings
from app.core.exceptions import (
    InvalidToken,
    PasswordResetTokenExpired,
    PasswordResetTokenInvalid,
    TokenGenerationFailed,
    VerificationTokenExpired,
    VerificationTokenInvalid,
)
from app.core.logger import logger

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

_email_serializer = URLSafeTimedSerializer(settings.JWT_SECRET_KEY, salt="email-verification")
_password_reset_serializer = URLSafeTimedSerializer(settings.JWT_SECRET_KEY, salt="password-reset")


def _ensure_bcrypt_length(password: str) -> None:
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Password cannot exceed 72 bytes for bcrypt")


def hash_password(password: str) -> str:
    _ensure_bcrypt_length(password)
    return pwd_context.hash(password)


def verify_password(password: str, hashed_password: str) -> bool:
    if len(password.encode("utf-8")) > 72:
        return False
    return pwd_context.verify(password, hashed_password)


def create_access_token(
    user_data: dict, expiry: timedelta | None = None, refresh: bool = False
) -> str:
    try:
        if expiry is None:
            expiry = (
                timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
                if refresh
                else timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
            )

        payload = {
            "user": user_data,
            "exp": datetime.now(timezone.utc) + expiry,
            "jwt_id": str(uuid.uuid4()),
            "refresh": refresh,
        }
        return jwt.encode(payload=payload, key=settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    except Exception as exc:
        logger.error(f"Error generating token: {exc}")
        raise TokenGenerationFailed() from exc


def decode_jwt(token: str) -> dict:
    try:
        return jwt.decode(
            jwt=token,
            key=settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError) as exc:
        raise InvalidToken() from exc


def create_url_safe_token(data: dict) -> str:
    return _email_serializer.dumps(data)


def verify_url_safe_token(token: str, max_age: int = 3600) -> dict:
    try:
        return _email_serializer.loads(token, max_age=max_age)
    except SignatureExpired as exc:
        raise VerificationTokenExpired() from exc
    except BadSignature as exc:
        raise VerificationTokenInvalid() from exc


def create_password_reset_token(data: dict) -> str:
    return _password_reset_serializer.dumps(data)


def verify_password_reset_token(token: str, max_age: int = 3600) -> dict:
    try:
        return _password_reset_serializer.loads(token, max_age=max_age)
    except SignatureExpired as exc:
        raise PasswordResetTokenExpired() from exc
    except BadSignature as exc:
        raise PasswordResetTokenInvalid() from exc
