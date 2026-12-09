from collections.abc import Awaitable, Callable
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

import pytest

from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from database import RefreshTokenModel, UserModel
from security.interfaces import JWTAuthManagerInterface


INVALID_HEADER_FORMAT_DETAIL = (
    "Invalid Authorization header format. Expected 'Bearer <token>'"
)


async def count_refresh_tokens(db_session: AsyncSession, token: str) -> int:
    result = await db_session.execute(
        select(func.count())
        .select_from(RefreshTokenModel)
        .filter_by(token=token)
    )
    return result.scalar_one()


async def test_login_user_success(
    client: AsyncClient,
    db_session: AsyncSession,
    jwt_manager: JWTAuthManagerInterface,
    seed_user_groups: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
    user_password: str
) -> None:
    user_payload = {
        "email": "testuser@example.com",
    }

    user = await create_user(user_payload["email"])

    login_payload = {
        "email": user_payload["email"],
        "password": user_password,
    }
    response = await client.post("/api/v1/accounts/login/", json=login_payload)
    assert (
        response.status_code == 201
    ), "Expected status code 201 for successful login."
    response_data = response.json()
    assert (
        "access_token" in response_data
    ), "Access token is missing in the response."
    assert (
        "refresh_token" in response_data
    ), "Refresh token is missing in the response."
    assert response_data["access_token"], "Access token is empty."
    assert response_data["refresh_token"], "Refresh token is empty."

    access_token_data = jwt_manager.decode_access_token(
        response_data["access_token"]
    )
    assert (
        access_token_data["user_id"] == user.id
    ), "Access token does not contain correct user ID."

    refresh_token_data = jwt_manager.decode_refresh_token(
        response_data["refresh_token"]
    )
    assert (
        refresh_token_data["user_id"] == user.id
    ), "Refresh token does not contain correct user ID."

    stmt_refresh = select(RefreshTokenModel).where(
        RefreshTokenModel.user_id == user.id
    )
    result_refresh = await db_session.execute(stmt_refresh)
    refresh_token_record = result_refresh.scalars().first()
    assert (
        refresh_token_record is not None
    ), "Refresh token was not stored in the database."
    assert (
        refresh_token_record.token == response_data["refresh_token"]
    ), "Stored refresh token does not match."

    expires_at = refresh_token_record.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    assert expires_at > datetime.now(
        timezone.utc
    ), "Refresh token is already expired."


async def test_login_user_invalid_cases(
    client: AsyncClient,
    seed_user_groups: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
) -> None:
    login_payload = {
        "email": "nonexistent@example.com",
        "password": "SomePassword123!",
    }
    response = await client.post("/api/v1/accounts/login/", json=login_payload)
    assert (
        response.status_code == 401
    ), "Expected status code 401 for non-existent user."
    assert (
        response.json()["detail"] == "Invalid email or password."
    ), "Unexpected error message for non-existent user."

    user_payload = {
        "email": "testuser@example.com",
    }
    await create_user(user_payload["email"])

    login_payload_incorrect_password = {
        "email": user_payload["email"],
        "password": "WrongPassword123!",
    }
    response = await client.post(
        "/api/v1/accounts/login/", json=login_payload_incorrect_password
    )
    assert (
        response.status_code == 401
    ), "Expected status code 401 for incorrect password."
    assert (
        response.json()["detail"] == "Invalid email or password."
    ), "Unexpected error message for incorrect password."


async def test_login_user_inactive_account(
    client: AsyncClient,
    seed_user_groups: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
    user_password: str
) -> None:
    user_payload = {
        "email": "inactiveuser@example.com",
    }

    await create_user(user_payload["email"], False)

    login_payload = {
        "email": user_payload["email"],
        "password": user_password,
    }
    response = await client.post("/api/v1/accounts/login/", json=login_payload)

    assert (
        response.status_code == 403
    ), "Expected status code 403 for inactive user."
    assert (
        response.json()["detail"] == "User account is not activated."
    ), "Unexpected error message for inactive user."


async def test_login_user_commit_error(
    client: AsyncClient,
    seed_user_groups: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
    user_password: str
) -> None:
    user_payload = {
        "email": "testuser@example.com",
        "password": "StrongPassword123!",
    }

    await create_user(user_payload["email"])

    login_payload = {
        "email": user_payload["email"],
        "password": user_password,
    }

    with patch(
        "routes.accounts.AsyncSession.commit", side_effect=SQLAlchemyError
    ):
        response = await client.post(
            "/api/v1/accounts/login/", json=login_payload
        )

    assert (
        response.status_code == 500
    ), "Expected status code 500 for database commit error."
    assert (
        response.json()["detail"]
        == "An error occurred while processing the request."
    ), "Unexpected error message for database commit error."


async def test_refresh_access_token_success(
    client: AsyncClient,
    jwt_manager: JWTAuthManagerInterface,
    seed_user_groups: AsyncSession,
    active_user: UserModel,
    user_tokens: dict[str, str]
) -> None:
    refresh_token = user_tokens["refresh_token"]

    refresh_payload = {"refresh_token": refresh_token}
    refresh_response = await client.post(
        "/api/v1/accounts/refresh/", json=refresh_payload
    )
    assert (
        refresh_response.status_code == 200
    ), "Expected status code 200 for successful token refresh."
    refresh_data = refresh_response.json()
    assert (
        "access_token" in refresh_data
    ), "Access token is missing in the response."
    assert refresh_data["access_token"], "Access token is empty."

    access_token_data = jwt_manager.decode_access_token(
        refresh_data["access_token"]
    )
    assert (
        access_token_data["user_id"] == active_user.id
    ), "Access token does not contain correct user ID."


async def test_refresh_access_token_expired_token(
    client: AsyncClient,
    jwt_manager: JWTAuthManagerInterface,
) -> None:
    expired_token = jwt_manager.create_refresh_token(
        {"user_id": 1}, expires_delta=timedelta(days=-1)
    )

    refresh_payload = {"refresh_token": expired_token}
    refresh_response = await client.post(
        "/api/v1/accounts/refresh/", json=refresh_payload
    )

    assert (
        refresh_response.status_code == 400
    ), "Expected status code 400 for expired token."
    assert (
        refresh_response.json()["detail"] == "Token has expired."
    ), "Unexpected error message."


async def test_refresh_access_token_token_not_found(
    client: AsyncClient,
    jwt_manager: JWTAuthManagerInterface,
) -> None:
    refresh_token = jwt_manager.create_refresh_token({"user_id": 1})
    refresh_payload = {"refresh_token": refresh_token}
    refresh_response = await client.post(
        "/api/v1/accounts/refresh/", json=refresh_payload
    )

    assert (
        refresh_response.status_code == 401
    ), "Expected status code 401 for token not found."
    assert (
        refresh_response.json()["detail"] == "Refresh token not found."
    ), "Unexpected error message."


async def test_refresh_access_token_user_not_found(
    client: AsyncClient,
    jwt_manager: JWTAuthManagerInterface,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
) -> None:
    user_payload = {
        "email": "testuser@example.com",
    }

    await create_user(user_payload["email"])

    invalid_user_id = 9999
    refresh_token = jwt_manager.create_refresh_token(
        {"user_id": invalid_user_id}
    )

    refresh_token_record = RefreshTokenModel.create(
        user_id=invalid_user_id, days_valid=7, token=refresh_token
    )
    db_session.add(refresh_token_record)
    await db_session.commit()

    refresh_payload = {"refresh_token": refresh_token}
    refresh_response = await client.post(
        "/api/v1/accounts/refresh/", json=refresh_payload
    )

    assert (
        refresh_response.status_code == 404
    ), "Expected status code 404 for non-existent user."
    assert (
        refresh_response.json()["detail"] == "User not found."
    ), "Unexpected error message."


async def test_login_success_when_email_uppercase(
    client: AsyncClient,
    seed_user_groups: AsyncSession,
    jwt_manager: JWTAuthManagerInterface,
    create_user: Callable[..., Awaitable[UserModel]],
    user_password: str
) -> None:
    user_payload = {
        "email": "testuser@example.com",
    }

    user = await create_user(user_payload["email"])

    login_payload = {
        "email": user_payload["email"].upper(),
        "password": user_password,
    }
    response = await client.post("/api/v1/accounts/login/", json=login_payload)
    assert (
        response.status_code == 201
    ), "Expected status code 201 for successful login."
    response_data = response.json()
    assert (
        "access_token" in response_data
    ), "Access token is missing in the response."
    assert (
        "refresh_token" in response_data
    ), "Refresh token is missing in the response."
    assert response_data["access_token"], "Access token is empty."
    assert response_data["refresh_token"], "Refresh token is empty."

    access_token_data = jwt_manager.decode_access_token(
        response_data["access_token"]
    )
    assert (
        access_token_data["user_id"] == user.id
    ), "Access token does not contain correct user ID."

    refresh_token_data = jwt_manager.decode_refresh_token(
        response_data["refresh_token"]
    )
    assert (
        refresh_token_data["user_id"] == user.id
    ), "Refresh token does not contain correct user ID."


async def test_get_user_info_success(
    client: AsyncClient,
    seed_user_groups: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
    jwt_manager: JWTAuthManagerInterface
) -> None:
    await create_user("user1@example.com")
    user2 = await create_user("user2@example.com")

    user2_access_token = jwt_manager.create_access_token(
        {"user_id": user2.id}
    )

    response = await client.get(
        "/api/v1/accounts/me/",
        headers={"Authorization": f"Bearer {user2_access_token}"}
    )
    response_data = response.json()

    assert (
        response.status_code == 200
    ), "Expected status code 200 for successful get_user_info."
    assert (
        response_data["id"] == user2.id
    ), "Response should contain the token owner's id, not another user's."
    assert (
        response_data["email"] == user2.email
    ), "Response email does not match the token owner."
    assert (
        response_data["group"] == user2.group.name
    ), "Response group does not match the token owner's group."


@pytest.mark.parametrize(
    "headers, expected_detail",
    [
        ({}, "Authorization header is missing"),
        ({"Authorization": "Token some-token"}, INVALID_HEADER_FORMAT_DETAIL),
        ({"Authorization": "Bearer"}, INVALID_HEADER_FORMAT_DETAIL),
        ({"Authorization": "Bearer not-a-jwt"}, "Invalid token."),
    ],
    ids=["no_header", "wrong_scheme", "no_token", "garbage_token"],
)
async def test_get_user_info_invalid_authorization_header(
    client: AsyncClient,
    headers: dict[str, str],
    expected_detail: str,
) -> None:
    response = await client.get("/api/v1/accounts/me/", headers=headers)

    assert (
        response.status_code == 401
    ), "Expected status code 401 for an invalid Authorization header."
    assert (
        response.json()["detail"] == expected_detail
    ), "Unexpected error message for an invalid Authorization header."


async def test_get_user_info_with_refresh_token(
    client: AsyncClient,
    user_tokens: dict[str, str],
) -> None:
    refresh_token = user_tokens["refresh_token"]

    response = await client.get(
        "/api/v1/accounts/me/",
        headers={"Authorization": f"Bearer {refresh_token}"},
    )

    assert (
        response.status_code == 401
    ), "A refresh token must not be accepted as an access token."
    assert (
        response.json()["detail"] == "Invalid token."
    ), "Unexpected error message for a refresh token."


async def test_get_user_info_with_expired_access_token(
    client: AsyncClient,
    active_user: UserModel,
    jwt_manager: JWTAuthManagerInterface,
) -> None:
    expired_token = jwt_manager.create_access_token(
        {"user_id": active_user.id}, expires_delta=timedelta(minutes=-1)
    )

    response = await client.get(
        "/api/v1/accounts/me/",
        headers={"Authorization": f"Bearer {expired_token}"},
    )

    assert (
        response.status_code == 401
    ), "Expected status code 401 for an expired access token."
    assert (
        response.json()["detail"] == "Token has expired."
    ), "Unexpected error message for an expired access token."


async def test_get_user_info_inactive_user(
    client: AsyncClient,
    create_user: Callable[..., Awaitable[UserModel]],
    jwt_manager: JWTAuthManagerInterface,
) -> None:
    inactive_user = await create_user("inactive@example.com", is_active=False)
    access_token = jwt_manager.create_access_token(
        {"user_id": inactive_user.id}
    )

    response = await client.get(
        "/api/v1/accounts/me/",
        headers={"Authorization": f"Bearer {access_token}"},
    )

    assert (
        response.status_code == 401
    ), "Expected status code 401 for an inactive user."
    assert (
        response.json()["detail"] == "Failed to confirm credentials."
    ), "Unexpected error message for an inactive user."


async def test_get_user_info_nonexistent_user(
    client: AsyncClient,
    jwt_manager: JWTAuthManagerInterface,
) -> None:
    access_token = jwt_manager.create_access_token({"user_id": 9999})

    response = await client.get(
        "/api/v1/accounts/me/",
        headers={"Authorization": f"Bearer {access_token}"},
    )

    assert (
        response.status_code == 401
    ), "Expected status code 401 for a user that does not exist."
    assert (
        response.json()["detail"] == "Failed to confirm credentials."
    ), "Unexpected error message for a user that does not exist."


async def test_logout_user_success(
    client: AsyncClient,
    db_session: AsyncSession,
    user_tokens: dict[str, str],
) -> None:
    refresh_token = user_tokens["refresh_token"]
    refresh_payload = {"refresh_token": refresh_token}
    assert (
        await count_refresh_tokens(db_session, refresh_token) == 1
    ), "Login should have stored the refresh token."

    logout_response = await client.post(
        "/api/v1/accounts/logout/", json=refresh_payload
    )
    assert (
        logout_response.status_code == 204
    ), "Expected status code 204 for successful logout."
    assert (
        await count_refresh_tokens(db_session, refresh_token) == 0
    ), "Logout should delete the refresh token from the database."

    repeated_logout_response = await client.post(
        "/api/v1/accounts/logout/", json=refresh_payload
    )
    assert (
        repeated_logout_response.status_code == 204
    ), "Repeated logout should also return 204."

    refresh_response = await client.post(
        "/api/v1/accounts/refresh/", json=refresh_payload
    )
    assert (
        refresh_response.status_code == 401
    ), "A deleted refresh token must not issue a new access token."
    assert (
        refresh_response.json()["detail"] == "Refresh token not found."
    ), "Unexpected error message after logout."


async def test_logout_keeps_other_sessions(
    client: AsyncClient,
    active_user: UserModel,
    user_password: str,
    user_tokens: dict[str, str],
) -> None:
    second_login_response = await client.post(
        "/api/v1/accounts/login/",
        json={"email": active_user.email, "password": user_password},
    )
    assert (
        second_login_response.status_code == 201
    ), "Expected status code 201 for the second login."
    second_refresh_token = second_login_response.json()["refresh_token"]

    logout_response = await client.post(
        "/api/v1/accounts/logout/",
        json={"refresh_token": user_tokens["refresh_token"]},
    )
    assert (
        logout_response.status_code == 204
    ), "Expected status code 204 for successful logout."

    refresh_response = await client.post(
        "/api/v1/accounts/refresh/",
        json={"refresh_token": second_refresh_token},
    )
    assert (
        refresh_response.status_code == 200
    ), "Logout must not end the user's other sessions."


async def test_logout_user_invalid_token(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/accounts/logout/", json={"refresh_token": "not-a-jwt"}
    )

    assert (
        response.status_code == 400
    ), "Expected status code 400 for an invalid refresh token."
    assert (
        response.json()["detail"] == "Invalid token."
    ), "Unexpected error message for an invalid refresh token."
