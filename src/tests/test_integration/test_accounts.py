from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from database import UserModel, UserGroupEnum, ActivationTokenModel


@pytest.mark.asyncio
async def test_register_user_success(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession,
) -> None:
    payload = {
        "email": "testuser@example.com",
        "password": "StrongPassword123!",
    }

    response = await client.post("/api/v1/accounts/register/", json=payload)
    assert response.status_code == 201, "Expected status code 201 Created."
    response_data = response.json()
    assert (
        response_data["email"] == payload["email"]
    ), "Returned email does not match."
    assert "id" in response_data, "Response does not contain user ID."

    stmt_user = (
        select(UserModel)
        .options(joinedload(UserModel.group))
        .where(UserModel.email == payload["email"])
    )
    result = await db_session.execute(stmt_user)
    created_user = result.scalars().first()
    assert created_user is not None, "User was not created in the database."
    assert (
        created_user.email == payload["email"]
    ), "Created user's email does not match."
    assert created_user.is_active is False
    assert created_user.has_group(UserGroupEnum.USER) is True

    stmt_token = select(ActivationTokenModel).where(
        ActivationTokenModel.user_id == created_user.id
    )
    result = await db_session.execute(stmt_token)
    activation_token = result.scalars().first()
    assert (
        activation_token is not None
    ), "Activation token was not created in the database."
    assert (
        activation_token.user_id == created_user.id
    ), "Activation token's user_id does not match."
    assert (
        activation_token.token is not None
    ), "Activation token has no token value."

    expires_at = activation_token.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    assert expires_at > datetime.now(
        timezone.utc
    ), "Activation token is already expired."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_password, expected_error",
    [
        ("short", "Password must contain at least 8 characters."),
        ("NoDigitHere!", "Password must contain at least one digit."),
        (
            "nodigitnorupper@",
            "Password must contain at least one uppercase letter.",
        ),
        ("NOLOWERCASE1@", "Password must contain at least one lower letter."),
        (
            "NoSpecial123",
            (
                "Password must contain at least one "
                "special character: @, $, !, %, *, ?, #, &."
            ),
        ),
    ],
)
async def test_register_user_password_validation(
    client: AsyncClient,
    seed_user_groups: AsyncSession,
    invalid_password: str,
    expected_error: str,
) -> None:
    payload = {"email": "testuser@example.com", "password": invalid_password}

    response = await client.post("/api/v1/accounts/register/", json=payload)
    assert (
        response.status_code == 422
    ), "Expected status code 422 for invalid input."

    response_data = response.json()
    assert expected_error in str(
        response_data
    ), f"Expected error message: {expected_error}"


@pytest.mark.asyncio
async def test_register_user_conflict(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession,
) -> None:
    payload = {
        "email": "conflictuser@example.com",
        "password": "StrongPassword123!",
    }

    response_first = await client.post(
        "/api/v1/accounts/register/", json=payload
    )
    assert (
        response_first.status_code == 201
    ), "Expected status code 201 for the first registration."

    stmt = select(UserModel).where(UserModel.email == payload["email"])
    result = await db_session.execute(stmt)
    created_user = result.scalars().first()
    assert (
        created_user is not None
    ), "User should be created after the first registration."

    response_second = await client.post(
        "/api/v1/accounts/register/", json=payload
    )
    assert (
        response_second.status_code == 409
    ), "Expected status code 409 for a duplicate registration."

    response_data = response_second.json()
    expected_message = (
        f"A user with this email {payload['email']} already exists."
    )
    assert (
        response_data["detail"] == expected_message
    ), f"Expected error message: {expected_message}"


@pytest.mark.asyncio
async def test_register_user_internal_server_error(
    client: AsyncClient,
    seed_user_groups: AsyncSession,
) -> None:
    payload = {
        "email": "erroruser@example.com",
        "password": "StrongPassword123!",
    }

    with patch(
        "routes.accounts.AsyncSession.commit", side_effect=SQLAlchemyError
    ):
        response = await client.post(
            "/api/v1/accounts/register/", json=payload
        )

        assert (
            response.status_code == 500
        ), "Expected status code 500 for internal server error."

        response_data = response.json()
        expected_message = "An error occurred during user creation."
        assert (
            response_data["detail"] == expected_message
        ), f"Expected error message: {expected_message}"
