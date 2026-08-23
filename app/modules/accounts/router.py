"""Accounts HTTP endpoints. Refresh token in an httpOnly cookie, access token in the body."""

from typing import Annotated

from fastapi import APIRouter, Cookie, Response, status

from app.core.config import get_settings
from app.core.dependencies import AccountServiceDep, ClientContextDep, CurrentUser
from app.core.exceptions import AuthenticationError
from app.modules.accounts.models import User
from app.modules.accounts.schemas import (
    AuthResponse,
    LoginRequest,
    RegisterRequest,
    TokenPair,
    UserRead,
)
from app.modules.accounts.service import IssuedTokens

router = APIRouter()

RefreshCookie = Annotated[str | None, Cookie(alias="tradefy_refresh")]


def _set_refresh_cookie(response: Response, tokens: IssuedTokens) -> None:
    settings = get_settings()

    response.set_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        value=tokens.refresh_token,
        httponly=True,
        secure=settings.cookies_require_https,
        samesite="lax",
        path=settings.REFRESH_COOKIE_PATH,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
    )


def _clear_refresh_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        path=settings.REFRESH_COOKIE_PATH,
        httponly=True,
        secure=settings.cookies_require_https,
        samesite="lax",
    )


def _auth_response(user: User, tokens: IssuedTokens) -> AuthResponse:
    return AuthResponse(
        user=UserRead.model_validate(user),
        tokens=TokenPair(
            access_token=tokens.access_token,
            expires_in=tokens.access_expires_in,
        ),
    )


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an account",
)
async def register(
    payload: RegisterRequest,
    response: Response,
    service: AccountServiceDep,
    client: ClientContextDep,
) -> AuthResponse:
    """Create an account and sign the new user straight in."""
    user, tokens = await service.register(
        name=payload.name,
        email=payload.email,
        password=payload.password,
        marketing_opt_in=payload.marketing_opt_in,
        client=client,
    )
    _set_refresh_cookie(response, tokens)
    return _auth_response(user, tokens)


@router.post("/login", response_model=AuthResponse, summary="Sign in")
async def login(
    payload: LoginRequest,
    response: Response,
    service: AccountServiceDep,
    client: ClientContextDep,
) -> AuthResponse:
    """Exchange email and password for a session."""
    user, tokens = await service.authenticate(
        email=payload.email,
        password=payload.password,
        client=client,
    )
    _set_refresh_cookie(response, tokens)
    return _auth_response(user, tokens)


@router.post("/refresh", response_model=AuthResponse, summary="Renew the session")
async def refresh(
    response: Response,
    service: AccountServiceDep,
    client: ClientContextDep,
    refresh_token: RefreshCookie = None,
) -> AuthResponse:
    """Rotate the refresh token and mint a new access token."""
    if not refresh_token:
        raise AuthenticationError("No session found. Please sign in.")

    user, tokens = await service.refresh(raw_refresh_token=refresh_token, client=client)
    _set_refresh_cookie(response, tokens)
    return _auth_response(user, tokens)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Sign out")
async def logout(
    response: Response,
    service: AccountServiceDep,
    refresh_token: RefreshCookie = None,
) -> None:
    """End this session. Idempotent: succeeds even with no cookie."""
    await service.logout(raw_refresh_token=refresh_token)
    _clear_refresh_cookie(response)


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Sign out on every device",
)
async def logout_all(
    response: Response,
    service: AccountServiceDep,
    user: CurrentUser,
) -> None:
    """Revoke every session for the signed-in user. Requires an access token."""
    await service.logout_everywhere(user_id=user.id)
    _clear_refresh_cookie(response)


@router.get("/me", response_model=UserRead, summary="The signed-in user")
async def me(user: CurrentUser) -> UserRead:
    """Return the current user."""
    return UserRead.model_validate(user)
