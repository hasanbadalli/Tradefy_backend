"""End-to-end auth tests, run against the real database."""

import uuid

from httpx import AsyncClient

PASSWORD = "Str0ngPassw0rd"


def unique_email() -> str:
    return f"user-{uuid.uuid4().hex[:12]}@example.com"


async def register(client: AsyncClient, email: str | None = None) -> dict:
    response = await client.post(
        "/api/v1/auth/register",
        json={"name": "Ada Lovelace", "email": email or unique_email(), "password": PASSWORD},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_register_returns_user_and_tokens(client: AsyncClient) -> None:
    email = unique_email()
    body = await register(client, email)

    assert body["user"]["email"] == email
    assert body["user"]["is_active"] is True
    assert body["tokens"]["token_type"] == "bearer"
    assert body["tokens"]["expires_in"] > 0

    assert "password_hash" not in body["user"]
    assert "refresh_token" not in body["tokens"]


async def test_register_sets_httponly_refresh_cookie(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={"name": "Ada", "email": unique_email(), "password": PASSWORD},
    )

    assert response.cookies.get("tradefy_refresh") is not None

    set_cookie = response.headers["set-cookie"]
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie.replace("samesite", "SameSite")


async def test_email_is_normalised(client: AsyncClient) -> None:
    email = unique_email()
    await register(client, email.upper())

    response = await client.post(
        "/api/v1/auth/register",
        json={"name": "Impostor", "email": email.lower(), "password": PASSWORD},
    )
    assert response.status_code == 409


async def test_duplicate_email_is_rejected(client: AsyncClient) -> None:
    email = unique_email()
    await register(client, email)

    response = await client.post(
        "/api/v1/auth/register",
        json={"name": "Ada", "email": email, "password": PASSWORD},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"


async def test_weak_password_is_rejected(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={"name": "Ada", "email": unique_email(), "password": "short"},
    )
    assert response.status_code == 422


async def test_login_succeeds_with_correct_credentials(client: AsyncClient) -> None:
    email = unique_email()
    await register(client, email)

    response = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200
    assert response.json()["user"]["email"] == email


async def test_login_does_not_reveal_whether_an_email_exists(client: AsyncClient) -> None:
    email = unique_email()
    await register(client, email)

    wrong_password = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "WrongPassw0rd"}
    )
    unknown_user = await client.post(
        "/api/v1/auth/login", json={"email": unique_email(), "password": PASSWORD}
    )

    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.json() == unknown_user.json()


async def test_me_requires_a_token(client: AsyncClient) -> None:
    response = await client.get("/api/v1/auth/me")
    assert response.status_code == 401


async def test_me_returns_the_signed_in_user(client: AsyncClient) -> None:
    email = unique_email()
    body = await register(client, email)

    response = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {body['tokens']['access_token']}"},
    )
    assert response.status_code == 200
    assert response.json()["email"] == email


async def test_a_refresh_token_is_not_accepted_as_an_access_token(
    client: AsyncClient,
) -> None:
    await register(client)
    stolen = client.cookies.get("tradefy_refresh")
    assert stolen is not None

    response = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {stolen}"})
    assert response.status_code == 401


async def test_refresh_issues_a_new_token_pair(client: AsyncClient) -> None:
    await register(client)
    first_cookie = client.cookies.get("tradefy_refresh")

    response = await client.post("/api/v1/auth/refresh")
    assert response.status_code == 200

    assert client.cookies.get("tradefy_refresh") != first_cookie


async def test_refresh_without_a_cookie_is_rejected(client: AsyncClient) -> None:
    response = await client.post("/api/v1/auth/refresh")
    assert response.status_code == 401


async def test_reusing_a_rotated_token_kills_every_session(client: AsyncClient) -> None:
    await register(client)
    stolen = client.cookies.get("tradefy_refresh")
    assert stolen is not None

    assert (await client.post("/api/v1/auth/refresh")).status_code == 200
    rotated = client.cookies.get("tradefy_refresh")
    assert rotated != stolen

    client.cookies.set("tradefy_refresh", stolen)
    replay = await client.post("/api/v1/auth/refresh")
    assert replay.status_code == 401
    assert "reuse" in replay.json()["error"]["message"].lower()

    client.cookies.set("tradefy_refresh", rotated)
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401


async def test_logout_revokes_the_session(client: AsyncClient) -> None:
    await register(client)

    assert (await client.post("/api/v1/auth/logout")).status_code == 204
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401


async def test_logout_is_idempotent(client: AsyncClient) -> None:
    assert (await client.post("/api/v1/auth/logout")).status_code == 204
    assert (await client.post("/api/v1/auth/logout")).status_code == 204


async def test_logout_all_requires_authentication(client: AsyncClient) -> None:
    response = await client.post("/api/v1/auth/logout-all")
    assert response.status_code == 401


async def test_logout_all_revokes_other_sessions(client: AsyncClient) -> None:
    email = unique_email()
    body = await register(client, email)
    access_token = body["tokens"]["access_token"]

    async with AsyncClient(
        transport=client._transport,  # noqa: SLF001
        base_url="http://test",
    ) as other_device:
        login = await other_device.post(
            "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
        )
        assert login.status_code == 200

        revoke = await client.post(
            "/api/v1/auth/logout-all",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert revoke.status_code == 204

        assert (await other_device.post("/api/v1/auth/refresh")).status_code == 401
