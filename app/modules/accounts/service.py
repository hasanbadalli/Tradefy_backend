"""Accounts business logic. No fastapi import. See docs/architecture.md §7."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError, ConflictError, NotFoundError
from app.core.security import (
    TokenError,
    create_access_token,
    decode_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    password_needs_rehash,
    verify_password,
    verify_password_dummy,
)
from app.modules.accounts.models import RefreshToken, User
from app.modules.accounts.repository import RefreshTokenRepository, UserRepository


@dataclass(frozen=True)
class IssuedTokens:
    access_token: str
    access_expires_in: int
    refresh_token: str
    refresh_expires_at: datetime


@dataclass(frozen=True)
class ClientContext:
    user_agent: str | None = None
    ip_address: str | None = None


class AccountService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._users = UserRepository(session)
        self._tokens = RefreshTokenRepository(session)

    async def register(
        self,
        *,
        name: str,
        email: str,
        password: str,
        marketing_opt_in: bool = False,
        client: ClientContext | None = None,
    ) -> tuple[User, IssuedTokens]:
        if await self._users.email_exists(email):
            raise ConflictError("An account with that email already exists.")

        user = User(
            name=name,
            email=email,
            password_hash=hash_password(password),
            marketing_opt_in=marketing_opt_in,
        )
        self._users.add(user)
        await self._session.flush()

        tokens = await self._issue_tokens(user, client)
        await self._session.commit()
        return user, tokens

    async def authenticate(
        self,
        *,
        email: str,
        password: str,
        client: ClientContext | None = None,
    ) -> tuple[User, IssuedTokens]:
        user = await self._users.get_by_email(email)

        if user is None:
            verify_password_dummy(password)
            raise AuthenticationError("Incorrect email or password.")

        if not verify_password(password, user.password_hash):
            raise AuthenticationError("Incorrect email or password.")

        if not user.is_active:
            raise AuthenticationError("Incorrect email or password.")

        if password_needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)

        tokens = await self._issue_tokens(user, client)
        await self._session.commit()
        return user, tokens

    async def refresh(
        self,
        *,
        raw_refresh_token: str,
        client: ClientContext | None = None,
    ) -> tuple[User, IssuedTokens]:
        token_hash = hash_refresh_token(raw_refresh_token)
        stored = await self._tokens.get_by_hash(token_hash)

        if stored is None:
            raise AuthenticationError("Invalid session. Please sign in again.")

        if stored.revoked_at is not None:
            await self._tokens.revoke_all_for_user(stored.user_id)
            await self._session.commit()
            raise AuthenticationError("Session reuse detected. Please sign in again.")

        if stored.expires_at <= datetime.now(UTC):
            raise AuthenticationError("Session expired. Please sign in again.")

        user = await self._users.get_by_id(stored.user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("Invalid session. Please sign in again.")

        stored.revoked_at = datetime.now(UTC)
        tokens = await self._issue_tokens(user, client, replaces=stored)

        await self._session.commit()
        return user, tokens

    async def logout(self, *, raw_refresh_token: str | None) -> None:
        if not raw_refresh_token:
            return

        stored = await self._tokens.get_by_hash(hash_refresh_token(raw_refresh_token))
        if stored is not None and stored.revoked_at is None:
            stored.revoked_at = datetime.now(UTC)
            await self._session.commit()

    async def logout_everywhere(self, *, user_id: UUID) -> int:
        count = await self._tokens.revoke_all_for_user(user_id)
        await self._session.commit()
        return count

    async def get_user_from_access_token(self, token: str) -> User:
        try:
            claims = decode_token(token, expected_type="access")
        except TokenError as exc:
            raise AuthenticationError(str(exc)) from exc

        try:
            user_id = UUID(claims["sub"])
        except (KeyError, ValueError) as exc:
            raise AuthenticationError("Token is invalid") from exc

        user = await self._users.get_by_id(user_id)
        if user is None:
            raise NotFoundError("User", user_id)
        if not user.is_active:
            raise AuthenticationError("This account is no longer active.")

        return user

    async def _issue_tokens(
        self,
        user: User,
        client: ClientContext | None,
        replaces: RefreshToken | None = None,
    ) -> IssuedTokens:
        settings = get_settings()

        access_token, access_expires_at = create_access_token(str(user.id))

        raw_refresh, refresh_hash = generate_refresh_token()
        refresh_expires_at = datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)

        record = RefreshToken(
            user_id=user.id,
            token_hash=refresh_hash,
            expires_at=refresh_expires_at,
            user_agent=(client.user_agent if client else None),
            ip_address=(client.ip_address if client else None),
        )
        self._tokens.add(record)
        await self._session.flush()

        if replaces is not None:
            replaces.replaced_by_id = record.id

        return IssuedTokens(
            access_token=access_token,
            access_expires_in=int((access_expires_at - datetime.now(UTC)).total_seconds()),
            refresh_token=raw_refresh,
            refresh_expires_at=refresh_expires_at,
        )
