from uuid import UUID

from fastapi import Depends, Header, Request
from fastapi.security import HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.utils import decode_jwt
from app.core.database import get_db
from app.core.exceptions import (
    AccessTokenRequired,
    AccountNotVerified,
    InsufficientPermission,
    InvalidToken,
    RefreshTokenRequired,
    RevokedToken,
)
from app.core.redis import token_in_blocklist
from app.models import CompanyMember, User
from app.schemas.enums import CompanyRoleEnum, UserStatusEnum


class TokenBearer(HTTPBearer):
    def __init__(self, auto_error: bool = True):
        super().__init__(auto_error=auto_error)

    async def __call__(self, request: Request) -> dict:
        creds = await super().__call__(request)
        if not creds:
            raise InvalidToken("Missing authentication credentials")

        token_data = decode_jwt(creds.credentials)
        jwt_id = token_data.get("jwt_id")
        if not jwt_id:
            raise InvalidToken()

        if await token_in_blocklist(jwt_id):
            raise RevokedToken()

        self.verify_token_data(token_data)
        return token_data

    def verify_token_data(self, token_data: dict) -> None:
        raise NotImplementedError("Subclasses must implement verify_token_data")


class AccessTokenBearer(TokenBearer):
    def verify_token_data(self, token_data: dict) -> None:
        if token_data.get("refresh"):
            raise AccessTokenRequired()


class RefreshTokenBearer(TokenBearer):
    def verify_token_data(self, token_data: dict) -> None:
        if not token_data.get("refresh"):
            raise RefreshTokenRequired()


async def get_current_user(
    token_details: dict = Depends(AccessTokenBearer()),
    db: AsyncSession = Depends(get_db),
) -> User:
    raw_user_id = (token_details.get("user") or {}).get("id")
    try:
        user_id = UUID(str(raw_user_id))
    except (ValueError, TypeError) as exc:
        raise InvalidToken() from exc

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise InvalidToken("User account not found or deactivated")

    return user


async def get_verified_user(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.is_verified:
        raise AccountNotVerified()
    return current_user


async def get_current_membership(
    x_company_id: UUID = Header(..., alias="X-Company-ID"),
    current_user: User = Depends(get_verified_user),
    db: AsyncSession = Depends(get_db),
) -> CompanyMember:
    result = await db.execute(
        select(CompanyMember).where(
            CompanyMember.company_id == x_company_id,
            CompanyMember.user_id == current_user.id,
            CompanyMember.status == UserStatusEnum.ACTIVE.value,
        )
    )
    membership = result.scalar_one_or_none()
    if membership is None:
        raise InsufficientPermission("You do not have active membership in this company")
    return membership


class RoleChecker:
    """Verify user's RBAC role within the active company workspace."""

    def __init__(self, allowed_roles: list[CompanyRoleEnum]) -> None:
        self.allowed_roles = {role.value for role in allowed_roles}

    async def __call__(
        self,
        membership: CompanyMember = Depends(get_current_membership),
    ) -> CompanyMember:
        if membership.role in self.allowed_roles:
            return membership
        raise InsufficientPermission()
