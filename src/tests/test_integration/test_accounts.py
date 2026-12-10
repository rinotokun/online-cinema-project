from datetime import datetime, timezone, timedelta
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select, delete, func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from database import (
    UserModel,
    UserGroupEnum,
    ActivationTokenModel,
    PasswordResetTokenModel
)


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


async def test_activate_account_success(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession
) -> None:
    registration_payload = {
        "email": "testuser@example.com",
        "password": "StrongPassword123!",
    }

    registration_response = await client.post(
        "/api/v1/accounts/register/", json=registration_payload
    )
    assert (
        registration_response.status_code == 201
    ), "Expected status code 201 for successful registration."

    stmt = (
        select(UserModel)
        .options(joinedload(UserModel.activation_token))
        .where(UserModel.email == registration_payload["email"])
    )
    result = await db_session.execute(stmt)
    user = result.scalars().first()
    assert user is not None, "User was not created in the database."
    assert not user.is_active, "Newly registered user should not be active."

    assert (
        user.activation_token is not None
        and user.activation_token.token is not None
    ), "Activation token was not created in the database."

    activation_payload = {
        "email": registration_payload["email"],
        "token": user.activation_token.token,
    }

    activation_response = await client.post(
        "/api/v1/accounts/activate/", json=activation_payload
    )
    assert (
        activation_response.status_code == 200
    ), "Expected status code 200 for successful activation."
    assert (
        activation_response.json()["message"]
        == "User account activated successfully."
    )

    stmt = (
        select(UserModel)
        .options(joinedload(UserModel.activation_token))
        .where(UserModel.email == registration_payload["email"])
    )
    result = await db_session.execute(stmt)
    user = result.scalars().first()
    await db_session.refresh(user)
    assert user.is_active, "User should be active after successful activation."

    stmt = select(ActivationTokenModel).where(
        ActivationTokenModel.user_id == user.id
    )
    result = await db_session.execute(stmt)
    token = result.scalars().first()
    assert (
        token is None
    ), "Activation token should be deleted after successful activation."


async def test_activate_user_with_expired_token(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession
) -> None:
    registration_payload = {
        "email": "testuser@example.com",
        "password": "StrongPassword123!",
    }
    registration_response = await client.post(
        "/api/v1/accounts/register/", json=registration_payload
    )
    assert (
        registration_response.status_code == 201
    ), "Expected status code 201 for successful registration."

    stmt = select(UserModel).where(
        UserModel.email == registration_payload["email"]
    )
    result = await db_session.execute(stmt)
    user = result.scalars().first()
    assert user is not None, "User should exist in the database."
    assert not user.is_active, "User should not be active before activation."

    stmt_token = select(ActivationTokenModel).where(
        ActivationTokenModel.user_id == user.id
    )
    result_token = await db_session.execute(stmt_token)
    activation_token = result_token.scalars().first()
    assert (
        activation_token is not None
    ), "Activation token should exist for the user."

    activation_token.expires_at = datetime.now(timezone.utc) - timedelta(
        days=2
    )
    await db_session.commit()

    activation_payload = {
        "email": registration_payload["email"],
        "token": activation_token.token,
    }
    activation_response = await client.post(
        "/api/v1/accounts/activate/", json=activation_payload
    )

    assert (
        activation_response.status_code == 400
    ), "Expected status code 400 for expired token."
    assert (
        activation_response.json()["detail"]
        == "Invalid or expired activation token."
    ), "Expected error message for expired token."


async def test_activate_user_with_deleted_token(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession
) -> None:
    registration_payload = {
        "email": "testuser@example.com",
        "password": "StrongPassword123!",
    }
    registration_response = await client.post(
        "/api/v1/accounts/register/", json=registration_payload
    )
    assert (
        registration_response.status_code == 201
    ), "Expected status code 201 for successful registration."

    stmt = select(UserModel).where(
        UserModel.email == registration_payload["email"]
    )
    result = await db_session.execute(stmt)
    user = result.scalars().first()
    assert user is not None, "User should exist in the database."
    assert not user.is_active, "User should not be active before activation."

    stmt_token = select(ActivationTokenModel).where(
        ActivationTokenModel.user_id == user.id
    )
    result_token = await db_session.execute(stmt_token)
    activation_token = result_token.scalars().first()
    assert (
        activation_token is not None
    ), "Activation token should exist for the user."

    token_value = activation_token.token

    await db_session.execute(
        delete(ActivationTokenModel).where(
            ActivationTokenModel.id == activation_token.id
        )
    )
    await db_session.commit()

    activation_payload = {
        "email": registration_payload["email"],
        "token": token_value,
    }
    activation_response = await client.post(
        "/api/v1/accounts/activate/", json=activation_payload
    )
    assert (
        activation_response.status_code == 400
    ), "Expected status code 400 for deleted token."
    assert (
        activation_response.json()["detail"]
        == "Invalid or expired activation token."
    ), "Expected error message for deleted token."


async def test_activate_already_active_user(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession
) -> None:
    registration_payload = {
        "email": "testuser@example.com",
        "password": "StrongPassword123!",
    }

    registration_response = await client.post(
        "/api/v1/accounts/register/", json=registration_payload
    )
    assert (
        registration_response.status_code == 201
    ), "Expected status code 201 for successful registration."

    stmt = select(UserModel).where(
        UserModel.email == registration_payload["email"]
    )
    result = await db_session.execute(stmt)
    user = result.scalars().first()
    assert user is not None, "User should exist in the database."

    user.is_active = True
    await db_session.commit()

    stmt_token = select(ActivationTokenModel).where(
        ActivationTokenModel.user_id == user.id
    )
    result_token = await db_session.execute(stmt_token)
    activation_token = result_token.scalars().first()
    assert (
        activation_token is not None
    ), "Activation token should exist for the user."

    activation_payload = {
        "email": registration_payload["email"],
        "token": activation_token.token,
    }
    activation_response = await client.post(
        "/api/v1/accounts/activate/", json=activation_payload
    )
    assert (
        activation_response.status_code == 400
    ), "Expected status code 400 for already active user."
    assert (
        activation_response.json()["detail"]
        == "User account is already active."
    ), "Expected error message for already active user."


async def test_resend_activate_account_inactive_user(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession
) -> None:
    registration_payload = {
        "email": "testuser@example.com",
        "password": "StrongPassword123!",
    }

    registration_response = await client.post(
        "/api/v1/accounts/register/", json=registration_payload
    )
    assert (
        registration_response.status_code == 201
    ), "Expected status code 201 for successful registration."

    stmt = select(UserModel).where(
        UserModel.email == registration_payload["email"]
    )
    result = await db_session.execute(stmt)
    user = result.scalars().first()
    assert user is not None, "User should exist in the database."

    stmt_token = select(ActivationTokenModel).where(
        ActivationTokenModel.user_id == user.id
    )
    result_token = await db_session.execute(stmt_token)
    activation_token = result_token.scalars().first()
    assert (
        activation_token is not None
    ), "Activation token should exist for the user."
    old_activation_token = activation_token.token

    resend_activation_payload = {
        "email": user.email
    }
    resend_activation_response = await client.post(
        "/api/v1/accounts/resend-activation/request/",
        json=resend_activation_payload
    )
    assert (
        resend_activation_response.status_code == 200
    ), "Expected status code 200 for inactive user."
    assert (
        resend_activation_response.json()["message"]
        == (
            "If you are registered, you will "
            "receive an email with instructions."
        )
    ), "Got unexpected response message"

    db_session.expire(activation_token)
    stmt_token = select(ActivationTokenModel).where(
        ActivationTokenModel.user_id == user.id
    )
    result_new_token = await db_session.execute(stmt_token)
    new_activation_token = result_new_token.scalars().first()
    assert (
        new_activation_token.token != old_activation_token
    ), (
        "Expected a new activation token to be created when "
        "requesting activation link resend."
    )


async def test_resend_activate_account_nonexistent_email(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession,
    email_sender_stub: AsyncSession
) -> None:
    stmt_count_tokens_before = select(func.count()).select_from(
        ActivationTokenModel
    )
    total_tokens_before = await db_session.scalar(stmt_count_tokens_before)

    resend_activation_payload = {
        "email": "noneexistent@gmail.com"
    }

    with patch.object(
        email_sender_stub, "send_activation_email"
    ) as mock_email:
        resend_activation_response = await client.post(
            "/api/v1/accounts/resend-activation/request/",
            json=resend_activation_payload
        )

    mock_email.assert_not_awaited()
    assert (
        resend_activation_response.status_code == 200
    ), "Expected status code 200 for inactive user."
    assert (
        resend_activation_response.json()["message"]
        == (
            "If you are registered, you will "
            "receive an email with instructions."
        )
    ), "Got unexpected response message"

    stmt_count_tokens_after = select(func.count()).select_from(
        ActivationTokenModel
    )
    total_tokens_after = await db_session.scalar(stmt_count_tokens_after)
    assert (
        total_tokens_before == total_tokens_after
    ), (
        "Expected no activation token to be "
        "created for a non-existent email."
    )


async def test_resend_activate_account_when_user_is_active(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession,
    email_sender_stub: AsyncSession
) -> None:
    registration_payload = {
        "email": "testuser@example.com",
        "password": "StrongPassword123!",
    }

    registration_response = await client.post(
        "/api/v1/accounts/register/", json=registration_payload
    )
    assert (
        registration_response.status_code == 201
    ), "Expected status code 201 for successful registration."

    stmt = select(UserModel).where(
        UserModel.email == registration_payload["email"]
    )
    result = await db_session.execute(stmt)
    user = result.scalars().first()
    assert user is not None, "User should exist in the database."

    stmt_token = select(ActivationTokenModel).where(
        ActivationTokenModel.user_id == user.id
    )
    result_token = await db_session.execute(stmt_token)
    activation_token = result_token.scalars().first()
    assert (
        activation_token is not None
    ), "Activation token should exist for the user."

    activation_payload = {
        "email": registration_payload["email"],
        "token": activation_token.token,
    }
    activation_response = await client.post(
        "/api/v1/accounts/activate/", json=activation_payload
    )
    assert (
        activation_response.status_code == 200
    ), "Expected status code 200 for inactive user."

    resend_activation_payload = {
        "email": registration_payload["email"]
    }

    with patch.object(
        email_sender_stub, "send_activation_email"
    ) as mock_email:
        resend_activation_response = await client.post(
            "/api/v1/accounts/resend-activation/request/",
            json=resend_activation_payload
        )

    mock_email.assert_not_awaited()
    assert (
        resend_activation_response.status_code == 200
    ), "Expected status code 200 for inactive user."
    assert (
        resend_activation_response.json()["message"]
        == (
            "If you are registered, you will "
            "receive an email with instructions."
        )
    ), "Got unexpected response message"

    db_session.expire(activation_token)
    stmt_token = select(ActivationTokenModel).where(
        ActivationTokenModel.user_id == user.id
    )
    result_token = await db_session.execute(stmt_token)
    activation_token = result_token.scalars().first()
    assert (
        activation_token is None
    ), (
        "Expected no activation token to be created for "
        "an already active user on resend request."
    )


@pytest.mark.parametrize(
    "invalid_email",
    [
        ("plainaddress"),
        ("user@"),
        ("@example.com"),
        ("user@example"),
        ("user@@example.com"),
        ("user name@example.com"),
    ],
)
async def test_register_when_invalid_email(
    client: AsyncClient,
    seed_user_groups: AsyncSession,
    invalid_email: str,
) -> None:
    payload = {
        "email": invalid_email, "password": "Strong123!"
    }

    response = await client.post("/api/v1/accounts/register/", json=payload)
    assert (
        response.status_code == 422
    ), "Expected status code 422 for invalid input."

    response_data = response.json()
    assert (
        "email" in response_data["detail"][0]["loc"]
    ), "Expected 'email' in error location ('loc'), but it was not found."


async def test_request_password_reset_token_success(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession
) -> None:
    registration_payload = {
        "email": "testuser@example.com",
        "password": "StrongPassword123!"
    }
    registration_response = await client.post(
        "/api/v1/accounts/register/",
        json=registration_payload
    )
    assert (
        registration_response.status_code == 201
    ), "Expected status code 201 for successful registration."

    stmt = (
        select(UserModel)
        .where(UserModel.email == registration_payload["email"])
    )
    result = await db_session.execute(stmt)
    user = result.scalars().first()
    assert user is not None, "User should exist in the database."

    user.is_active = True
    await db_session.commit()

    reset_payload = {"email": registration_payload["email"]}
    reset_response = await client.post(
        "/api/v1/accounts/password-reset/request/",
        json=reset_payload
    )
    assert (
        reset_response.status_code == 200
    ), "Expected status code 200 for successful token request."
    assert (
        reset_response.json()["message"]
        == (
            "If you are registered, you will "
            "receive an email with instructions."
        )
    ), "Expected success message for password reset token request."

    stmt_token = (
        select(PasswordResetTokenModel)
        .where(PasswordResetTokenModel.user_id == user.id)
    )
    result_token = await db_session.execute(stmt_token)
    reset_token = result_token.scalars().first()
    assert (
        reset_token is not None
    ), "Password reset token should be created for the user."

    expires_at = reset_token.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    assert (
        expires_at > datetime.now(timezone.utc)
    ), "Password reset token should have a future expiration date."


async def test_request_password_reset_token_nonexistent_user(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    reset_payload = {"email": "nonexistent@example.com"}

    reset_response = await client.post(
        "/api/v1/accounts/password-reset/request/",
        json=reset_payload
    )
    assert (
        reset_response.status_code == 200
    ), "Expected status code 200 for non-existent user request."
    assert (
        reset_response.json()["message"]
        == (
            "If you are registered, you will "
            "receive an email with instructions."
        )
    ), (
        "Expected generic success message for non-existent user request."
    )

    stmt = select(func.count(PasswordResetTokenModel.id))
    result = await db_session.execute(stmt)
    reset_token_count = result.scalar_one()
    assert (
        reset_token_count == 0
    ), "No password reset token should be created for non-existent user."


async def test_request_password_reset_token_for_inactive_user(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession
) -> None:
    registration_payload = {
        "email": "inactiveuser@example.com",
        "password": "StrongPassword123!"
    }
    registration_response = await client.post(
        "/api/v1/accounts/register/",
        json=registration_payload
    )
    assert (
        registration_response.status_code == 201
    ), "Expected status code 201 for successful registration."

    stmt = (
        select(UserModel)
        .where(UserModel.email == registration_payload["email"])
    )
    result = await db_session.execute(stmt)
    created_user = result.scalars().first()
    assert (
        created_user is not None
    ), "User should be created in the database."
    assert (
        not created_user.is_active
    ), "User should not be active after registration."

    reset_payload = {"email": registration_payload["email"]}
    reset_response = await client.post(
        "/api/v1/accounts/password-reset/request/",
        json=reset_payload
    )
    assert (
        reset_response.status_code == 200
    ), "Expected status code 200 for inactive user password reset request."
    assert (
        reset_response.json()["message"]
        == (
            "If you are registered, you will "
            "receive an email with instructions."
        )
    ), (
        "Expected generic success message for "
        "inactive user password reset request."
    )

    stmt_tokens = select(func.count(PasswordResetTokenModel.id))
    result_tokens = await db_session.execute(stmt_tokens)
    reset_token_count = result_tokens.scalar_one()
    assert (
        reset_token_count == 0
    ), "No password reset token should be created for an inactive user."


async def test_reset_password_success(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession
) -> None:
    registration_payload = {
        "email": "testuser@example.com",
        "password": "OldPassword123!"
    }
    registration_response = await client.post(
        "/api/v1/accounts/register/",
        json=registration_payload
    )
    assert (
        registration_response.status_code == 201
    ), "Expected status code 201 for successful registration."

    stmt = (
        select(UserModel)
        .where(UserModel.email == registration_payload["email"])
    )
    result = await db_session.execute(stmt)
    created_user = result.scalars().first()
    assert (
        created_user is not None
    ), "User should be created in the database."

    stmt_token = (
        select(ActivationTokenModel)
        .where(ActivationTokenModel.user_id == created_user.id)
    )
    result_token = await db_session.execute(stmt_token)
    activation_token = result_token.scalars().first()
    assert (
        activation_token is not None
    ), "Activation token should be created in the database."

    activation_payload = {
        "email": registration_payload["email"],
        "token": activation_token.token
    }
    activation_response = await client.post(
        "/api/v1/accounts/activate/",
        json=activation_payload
    )
    assert (
        activation_response.status_code == 200
    ), "Expected status code 200 for successful activation."

    await db_session.refresh(created_user)
    assert (
        created_user.is_active
    ), "User should be active after successful activation."

    reset_request_payload = {"email": registration_payload["email"]}
    reset_request_response = await client.post(
        "/api/v1/accounts/password-reset/request/",
        json=reset_request_payload
    )
    assert (
        reset_request_response.status_code == 200
    ), "Expected status code 200 for password reset token request."

    stmt_reset = (
        select(PasswordResetTokenModel)
        .where(PasswordResetTokenModel.user_id == created_user.id)
    )
    result_reset = await db_session.execute(stmt_reset)
    reset_token_record = result_reset.scalars().first()
    assert (
        reset_token_record is not None
    ), "Password reset token should be created in the database."

    new_password = "NewSecurePassword123!"
    reset_payload = {
        "email": registration_payload["email"],
        "token": reset_token_record.token,
        "password": new_password
    }
    reset_response = await client.post(
        "/api/v1/accounts/reset-password/complete/",
        json=reset_payload
    )
    assert (
        reset_response.status_code == 200
    ), "Expected status code 200 for successful password reset."
    assert (
        reset_response.json()["message"] == "Password reset successfully."
    ), (
        "Unexpected response message for password reset."
    )

    await db_session.refresh(created_user)
    assert (
        created_user.verify_password(new_password)
    ), "Password should be updated successfully in the database."


async def test_reset_password_invalid_email(
    client: AsyncClient,
    db_session: AsyncSession
) -> None:
    reset_payload = {
        "email": "nonexistent@example.com",
        "token": "random_token",
        "password": "NewSecurePassword123!"
    }

    response = await client.post(
        "/api/v1/accounts/reset-password/complete/",
        json=reset_payload
    )

    assert (
        response.status_code == 400
    ), "Expected status code 400 for invalid email."
    assert (
        response.json()["detail"] == "Invalid email or token."
    ), "Unexpected error message."


async def test_reset_password_invalid_token(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession
) -> None:
    registration_payload = {
        "email": "testuser@example.com",
        "password": "StrongPassword123!"
    }
    response = await client.post(
        "/api/v1/accounts/register/",
        json=registration_payload
    )
    assert response.status_code == 201, "User registration failed."

    stmt = (
        select(UserModel)
        .where(UserModel.email == registration_payload["email"])
    )
    result = await db_session.execute(stmt)
    user = result.scalars().first()
    assert user is not None, "User should exist in the database."

    user.is_active = True
    await db_session.commit()

    reset_request_payload = {"email": registration_payload["email"]}
    response = await client.post(
        "/api/v1/accounts/password-reset/request/",
        json=reset_request_payload
    )
    assert response.status_code == 200, "Password reset request failed."

    reset_complete_payload = {
        "email": registration_payload["email"],
        "token": "incorrect_token",
        "password": "NewSecurePassword123!"
    }
    response = await client.post(
        "/api/v1/accounts/reset-password/complete/",
        json=reset_complete_payload
    )
    assert (
        response.status_code == 400
    ), "Expected status code 400 for invalid token."
    assert (
        response.json()["detail"] == "Invalid email or token."
    ), "Unexpected error message."

    stmt_token = (
        select(PasswordResetTokenModel)
        .where(PasswordResetTokenModel.user_id == user.id)
    )
    result_token = await db_session.execute(stmt_token)
    token_record = result_token.scalars().first()
    assert token_record is None, "Invalid token was not removed."


async def test_reset_password_expired_token(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession
) -> None:
    registration_payload = {
        "email": "testuser@example.com",
        "password": "StrongPassword123!"
    }
    registration_response = await client.post(
        "/api/v1/accounts/register/",
        json=registration_payload
    )
    assert (
        registration_response.status_code == 201
    ), "User registration failed."

    stmt = (
        select(UserModel)
        .where(UserModel.email == registration_payload["email"])
    )
    result = await db_session.execute(stmt)
    user = result.scalars().first()
    assert user is not None, "User should exist in the database."

    user.is_active = True
    await db_session.commit()

    reset_request_payload = {"email": registration_payload["email"]}
    reset_request_response = await client.post(
        "/api/v1/accounts/password-reset/request/",
        json=reset_request_payload
    )
    assert (
        reset_request_response.status_code == 200
    ), "Password reset request failed."

    stmt_token = (
        select(PasswordResetTokenModel)
        .where(PasswordResetTokenModel.user_id == user.id)
    )
    result_token = await db_session.execute(stmt_token)
    token_record = result_token.scalars().first()
    assert token_record is not None, "Password reset token not created."

    token_record.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    await db_session.commit()

    reset_complete_payload = {
        "email": registration_payload["email"],
        "token": token_record.token,
        "password": "NewSecurePassword123!"
    }
    reset_response = await client.post(
        "/api/v1/accounts/reset-password/complete/",
        json=reset_complete_payload
    )
    assert (
        reset_response.status_code == 400
    ), "Expected status code 400 for expired token."
    assert (
        reset_response.json()["detail"] == "Invalid email or token."
    ), "Unexpected error message."

    stmt_token_check = (
        select(PasswordResetTokenModel)
        .where(PasswordResetTokenModel.user_id == user.id)
    )
    result_token_check = await db_session.execute(stmt_token_check)
    expired_token = result_token_check.scalars().first()
    assert expired_token is None, "Expired token was not removed."


async def test_reset_password_sqlalchemy_error(
    client: AsyncClient,
    db_session: AsyncSession,
    seed_user_groups: AsyncSession
) -> None:
    registration_payload = {
        "email": "testuser@example.com",
        "password": "StrongPassword123!"
    }
    registration_response = await client.post(
        "/api/v1/accounts/register/",
        json=registration_payload
    )
    assert (
        registration_response.status_code == 201
    ), "User registration failed."

    stmt = (
        select(UserModel)
        .where(UserModel.email == registration_payload["email"])
    )
    result = await db_session.execute(stmt)
    user = result.scalars().first()
    assert user is not None, "User should exist in the database."

    user.is_active = True
    await db_session.commit()

    reset_request_payload = {"email": registration_payload["email"]}
    reset_request_response = await client.post(
        "/api/v1/accounts/password-reset/request/",
        json=reset_request_payload
    )
    assert (
        reset_request_response.status_code == 200
    ), "Password reset request failed."

    stmt_token = (
        select(PasswordResetTokenModel)
        .where(PasswordResetTokenModel.user_id == user.id)
    )
    result_token = await db_session.execute(stmt_token)
    token_record = result_token.scalars().first()
    assert token_record is not None, "Password reset token not created."

    reset_complete_payload = {
        "email": registration_payload["email"],
        "token": token_record.token,
        "password": "NewSecurePassword123!"
    }

    with patch(
        "routes.accounts.AsyncSession.commit",
        side_effect=SQLAlchemyError
    ):
        reset_response = await client.post(
            "/api/v1/accounts/reset-password/complete/",
            json=reset_complete_payload
        )

    assert (
        reset_response.status_code == 500
    ), "Expected status code 500 for SQLAlchemyError."
    assert (
        reset_response.json()["detail"]
        == "An error occurred while resetting the password."
    ), (
        "Unexpected error message for SQLAlchemyError."
    )
