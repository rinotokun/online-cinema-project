from collections.abc import Awaitable, Callable
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest

from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_settings
from database import PasswordResetTokenModel, RefreshTokenModel, UserModel
from tests.doubles.stubs.emails import StubEmailSender


CHANGE_PASSWORD_URL = "/api/v1/accounts/change-password/"
NEW_PASSWORD = "NewStrongPassword456!"


async def count_user_refresh_tokens(
    db_session: AsyncSession, user_id: int
) -> int:
    result = await db_session.execute(
        select(func.count())
        .select_from(RefreshTokenModel)
        .filter_by(user_id=user_id)
    )
    return result.scalar_one()


async def get_reset_token(db_session: AsyncSession, user_id: int) -> str:
    result = await db_session.execute(
        select(PasswordResetTokenModel.token).filter_by(user_id=user_id)
    )
    return result.scalar_one()


async def login(client: AsyncClient, email: str, password: str) -> Response:
    return await client.post(
        "/api/v1/accounts/login/",
        json={"email": email, "password": password},
    )


def auth_headers(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}


async def test_request_password_reset_link_has_email_and_token(
    client: AsyncClient,
    db_session: AsyncSession,
    active_user: UserModel,
    email_sender_stub: StubEmailSender,
) -> None:
    with patch.object(
        email_sender_stub, "send_password_reset_email"
    ) as mock_email:
        response = await client.post(
            "/api/v1/accounts/password-reset/request/",
            json={"email": active_user.email},
        )

    assert (
        response.status_code == 200
    ), "Expected status code 200 for a password reset request."
    mock_email.assert_awaited_once()

    email, reset_link = mock_email.await_args.args
    assert email == active_user.email, "The email went to the wrong address."

    reset_link = str(reset_link)
    expected_start = (
        f"{get_settings().BASE_APP_URL}"
        "/api/v1/accounts/reset-password/complete/"
    )
    assert reset_link.startswith(
        expected_start
    ), "The link must point to the reset password complete route."

    query = parse_qs(urlsplit(reset_link).query)
    db_token = await get_reset_token(db_session, active_user.id)
    assert query.get("email") == [
        active_user.email
    ], "The link must carry the user's email."
    assert query.get("token") == [
        db_token
    ], "The link must carry the token stored in the database."


async def test_request_password_reset_with_uppercase_email(
    client: AsyncClient,
    db_session: AsyncSession,
    active_user: UserModel,
) -> None:
    response = await client.post(
        "/api/v1/accounts/password-reset/request/",
        json={"email": "Active_User@Example.com"},
    )
    assert (
        response.status_code == 200
    ), "Expected status code 200 for a password reset request."

    result = await db_session.execute(
        select(func.count())
        .select_from(PasswordResetTokenModel)
        .filter_by(user_id=active_user.id)
    )
    assert (
        result.scalar_one() == 1
    ), "An uppercase email must still find the user and create a token."


async def test_reset_password_revokes_refresh_tokens(
    client: AsyncClient,
    db_session: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
    active_user: UserModel,
    user_password: str,
    user_tokens: dict[str, str],
) -> None:
    other_user = await create_user("other_user@example.com")
    other_login = await login(client, other_user.email, user_password)
    assert other_login.status_code == 201, "Login of the other user failed."

    second_login = await login(client, active_user.email, user_password)
    assert second_login.status_code == 201, "Second login failed."
    assert (
        await count_user_refresh_tokens(db_session, active_user.id) == 2
    ), "The user should have two sessions before the reset."

    request_response = await client.post(
        "/api/v1/accounts/password-reset/request/",
        json={"email": active_user.email},
    )
    assert request_response.status_code == 200, "Reset request failed."

    reset_token = await get_reset_token(db_session, active_user.id)
    complete_response = await client.post(
        "/api/v1/accounts/reset-password/complete/",
        json={
            "email": active_user.email,
            "token": reset_token,
            "password": NEW_PASSWORD,
        },
    )
    assert (
        complete_response.status_code == 200
    ), "Expected status code 200 for a successful password reset."

    assert (
        await count_user_refresh_tokens(db_session, active_user.id) == 0
    ), "Password reset must delete all refresh tokens of the user."
    assert (
        await count_user_refresh_tokens(db_session, other_user.id) == 1
    ), "Password reset must not touch other users' refresh tokens."

    refresh_response = await client.post(
        "/api/v1/accounts/refresh/",
        json={"refresh_token": user_tokens["refresh_token"]},
    )
    assert (
        refresh_response.status_code == 401
    ), "An old refresh token must not work after a password reset."


async def test_change_password_without_token(client: AsyncClient) -> None:
    response = await client.post(
        CHANGE_PASSWORD_URL,
        json={
            "old_password": "StrongPassword123!",
            "new_password": NEW_PASSWORD,
            "new_password_confirm": NEW_PASSWORD,
        },
    )

    assert (
        response.status_code == 401
    ), "Expected status code 401 for a request without a token."
    assert (
        response.json()["detail"] == "Authorization header is missing"
    ), "Unexpected error message for a request without a token."


async def test_change_password_success(
    client: AsyncClient,
    active_user: UserModel,
    user_password: str,
    user_tokens: dict[str, str],
) -> None:
    response = await client.post(
        CHANGE_PASSWORD_URL,
        headers=auth_headers(user_tokens["access_token"]),
        json={
            "old_password": user_password,
            "new_password": NEW_PASSWORD,
            "new_password_confirm": NEW_PASSWORD,
        },
    )
    assert (
        response.status_code == 200
    ), "Expected status code 200 for a successful password change."
    assert (
        response.json()["message"] == "Password changed successfully."
    ), "Unexpected response message for a password change."

    old_login = await login(client, active_user.email, user_password)
    assert (
        old_login.status_code == 401
    ), "The old password must stop working after the change."

    new_login = await login(client, active_user.email, NEW_PASSWORD)
    assert (
        new_login.status_code == 201
    ), "The new password must work after the change."


async def test_change_password_revokes_refresh_tokens(
    client: AsyncClient,
    db_session: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
    active_user: UserModel,
    user_password: str,
    user_tokens: dict[str, str],
) -> None:
    other_user = await create_user("other_user@example.com")
    other_login = await login(client, other_user.email, user_password)
    assert other_login.status_code == 201, "Login of the other user failed."

    response = await client.post(
        CHANGE_PASSWORD_URL,
        headers=auth_headers(user_tokens["access_token"]),
        json={
            "old_password": user_password,
            "new_password": NEW_PASSWORD,
            "new_password_confirm": NEW_PASSWORD,
        },
    )
    assert (
        response.status_code == 200
    ), "Expected status code 200 for a successful password change."

    assert (
        await count_user_refresh_tokens(db_session, active_user.id) == 0
    ), "Password change must delete all refresh tokens of the user."
    assert (
        await count_user_refresh_tokens(db_session, other_user.id) == 1
    ), "Password change must not touch other users' refresh tokens."

    refresh_response = await client.post(
        "/api/v1/accounts/refresh/",
        json={"refresh_token": user_tokens["refresh_token"]},
    )
    assert (
        refresh_response.status_code == 401
    ), "An old refresh token must not work after a password change."


async def test_change_password_wrong_old_password(
    client: AsyncClient,
    db_session: AsyncSession,
    active_user: UserModel,
    user_password: str,
    user_tokens: dict[str, str],
) -> None:
    response = await client.post(
        CHANGE_PASSWORD_URL,
        headers=auth_headers(user_tokens["access_token"]),
        json={
            "old_password": "WrongPassword123!",
            "new_password": NEW_PASSWORD,
            "new_password_confirm": NEW_PASSWORD,
        },
    )
    assert (
        response.status_code == 400
    ), "Expected status code 400 for a wrong old password."
    assert (
        response.json()["detail"] == "Old password does not match"
    ), "Unexpected error message for a wrong old password."

    assert (
        await count_user_refresh_tokens(db_session, active_user.id) == 1
    ), "A failed change must keep the user's refresh tokens."

    old_login = await login(client, active_user.email, user_password)
    assert (
        old_login.status_code == 201
    ), "A failed change must keep the old password working."


@pytest.mark.parametrize(
    "new_password, new_password_confirm, old_password, expected_msg",
    [
        (
            NEW_PASSWORD,
            "OtherPassword789!",
            "StrongPassword123!",
            "Value error, New password and its confirmation do not match.",
        ),
        (
            NEW_PASSWORD,
            NEW_PASSWORD,
            NEW_PASSWORD,
            "Value error, New password must not match the old one.",
        ),
    ],
    ids=["confirm_mismatch", "same_as_old"],
)
async def test_change_password_schema_errors(
    client: AsyncClient,
    user_tokens: dict[str, str],
    new_password: str,
    new_password_confirm: str,
    old_password: str,
    expected_msg: str,
) -> None:
    response = await client.post(
        CHANGE_PASSWORD_URL,
        headers=auth_headers(user_tokens["access_token"]),
        json={
            "old_password": old_password,
            "new_password": new_password,
            "new_password_confirm": new_password_confirm,
        },
    )

    assert (
        response.status_code == 422
    ), "Expected status code 422 for an invalid request body."
    assert (
        response.json()["detail"][0]["msg"] == expected_msg
    ), "Unexpected validation message."


async def test_change_password_weak_new_password(
    client: AsyncClient,
    user_password: str,
    user_tokens: dict[str, str],
) -> None:
    response = await client.post(
        CHANGE_PASSWORD_URL,
        headers=auth_headers(user_tokens["access_token"]),
        json={
            "old_password": user_password,
            "new_password": "weak",
            "new_password_confirm": "weak",
        },
    )

    assert (
        response.status_code == 422
    ), "Expected status code 422 for a weak new password."
    assert response.json()["detail"][0]["loc"] == [
        "body",
        "new_password",
    ], "The error must point at the new_password field."


async def test_change_password_commit_error(
    client: AsyncClient,
    active_user: UserModel,
    user_password: str,
    user_tokens: dict[str, str],
) -> None:
    with patch(
        "routes.accounts.AsyncSession.commit", side_effect=SQLAlchemyError
    ):
        response = await client.post(
            CHANGE_PASSWORD_URL,
            headers=auth_headers(user_tokens["access_token"]),
            json={
                "old_password": user_password,
                "new_password": NEW_PASSWORD,
                "new_password_confirm": NEW_PASSWORD,
            },
        )

    assert (
        response.status_code == 500
    ), "Expected status code 500 when the commit fails."
    assert (
        response.json()["detail"]
        == "An error occurred while changing the password."
    ), "Unexpected error message when the commit fails."

    old_login = await login(client, active_user.email, user_password)
    assert (
        old_login.status_code == 201
    ), "A failed commit must keep the old password working."
