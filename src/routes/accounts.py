from datetime import datetime, timezone
from typing import Annotated, cast

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    status,
)
from fastapi.requests import Request
from sqlalchemy import select, delete
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from config import (
    get_accounts_email_notificator,
    get_settings,
    BaseAppSettings,
    get_jwt_auth_manager,
)
from database import (
    get_db,
    UserModel,
    UserGroupModel,
    UserGroupEnum,
    ActivationTokenModel,
    RefreshTokenModel,
    PasswordResetTokenModel
)
from exceptions import BaseSecurityError
from notifications import EmailSenderInterface
from routes.responses import UNAUTHORIZED_RESPONSE
from schemas import (
    UserRegistrationRequestSchema,
    UserRegistrationResponseSchema,
    UserActivationRequestSchema,
    MessageResponseSchema,
    ResendActivationRequest,
    UserLoginResponseSchema,
    UserLoginRequestSchema,
    TokenRefreshRequestSchema,
    TokenRefreshResponseSchema,
    CurrentUserResponseSchema,
    PasswordResetRequestSchema,
    PasswordResetCompleteRequestSchema,
    ChangePasswordRequest,
)
from security.http import get_current_user
from security.interfaces import JWTAuthManagerInterface

router = APIRouter()


@router.post(
    "/register/",
    response_model=UserRegistrationResponseSchema,
    summary="User Registration",
    description=(
        "Registers a new user with an email and a password. The email is "
        "stored in lower case and must be unique. The password must have "
        "at least 8 characters, an uppercase and a lowercase letter, a "
        "digit and one of the special characters @ $ ! % * ? # &. "
        "The account is created inactive in the default user group, and "
        "an activation email with a link valid for one day is sent in "
        "the background. Public, no authentication required."
    ),
    status_code=status.HTTP_201_CREATED,
    responses={
        201: {
            "description": "The account has been created and is inactive.",
            "content": {
                "application/json": {
                    "examples": {
                        "user_registered": {
                            "summary": "New user",
                            "value": {
                                "id": 1,
                                "email": "viewer@example.com",
                            },
                        },
                    },
                },
            },
        },
        409: {
            "description": "Conflict - User with this email already exists.",
            "content": {
                "application/json": {
                    "example": {
                        "detail": (
                            "A user with this email "
                            "test@example.com already exists."
                        )
                    }
                }
            },
        },
        500: {
            "description": (
                "Internal Server Error - An error "
                "occurred during user creation."
            ),
            "content": {
                "application/json": {
                    "example": {
                        "detail": "An error occurred during user creation."
                    }
                }
            },
        },
    },
)
async def register_user(
    user_data: UserRegistrationRequestSchema,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    email_sender: Annotated[
        EmailSenderInterface, Depends(get_accounts_email_notificator)
    ],
    settings: Annotated[BaseAppSettings, Depends(get_settings)],
) -> UserRegistrationResponseSchema:
    stmt = select(UserModel).where(UserModel.email == user_data.email)
    result = await db.execute(stmt)
    existing_user = result.scalars().first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A user with this email {user_data.email} already exists.",
        )

    stmt = select(UserGroupModel).where(
        UserGroupModel.name == UserGroupEnum.USER
    )
    result = await db.execute(stmt)
    user_group = result.scalars().first()
    if not user_group:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Default user group not found.",
        )

    try:
        new_user = UserModel.create(
            email=str(user_data.email),
            raw_password=user_data.password,
            group_id=user_group.id,
        )
        db.add(new_user)
        await db.flush()

        activation_token = ActivationTokenModel(user_id=new_user.id)
        db.add(activation_token)

        await db.commit()
        await db.refresh(new_user)
    except SQLAlchemyError as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred during user creation.",
        ) from e
    else:
        activation_link = request.app.url_path_for("activate_account")
        activation_link = activation_link.make_absolute_url(
            settings.BASE_APP_URL
        ).include_query_params(
            email=new_user.email, token=activation_token.token
        )

        background_tasks.add_task(
            email_sender.send_activation_email,
            new_user.email,
            activation_link,
        )
        return UserRegistrationResponseSchema.model_validate(new_user)


@router.post(
    "/activate/",
    response_model=MessageResponseSchema,
    summary="Activate User Account",
    description=(
        "Activates a user's account using their email and the activation "
        "token from the registration email. The token is valid for one "
        "day and is deleted after use; an expired token is removed and "
        "rejected. A confirmation email with a login link is sent in "
        "the background. Public, no authentication required."
    ),
    status_code=status.HTTP_200_OK,
    responses={
        200: {
            "description": "The account has been activated.",
            "content": {
                "application/json": {
                    "examples": {
                        "account_activated": {
                            "summary": "Account activated",
                            "value": {
                                "message": (
                                    "User account activated successfully."
                                ),
                            },
                        },
                    },
                },
            },
        },
        400: {
            "description": (
                "Bad Request - The activation token "
                "is invalid or expired, "
                "or the user account is already active."
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "invalid_token": {
                            "summary": "Invalid Token",
                            "value": {
                                "detail": (
                                    "Invalid or expired activation token."
                                )
                            },
                        },
                        "already_active": {
                            "summary": "Account Already Active",
                            "value": {
                                "detail": "User account is already active."
                            },
                        },
                    }
                }
            },
        },
    },
)
async def activate_account(
    activation_data: UserActivationRequestSchema,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[BaseAppSettings, Depends(get_settings)],
    email_sender: Annotated[
        EmailSenderInterface, Depends(get_accounts_email_notificator)
    ],
) -> MessageResponseSchema:
    stmt = (
        select(ActivationTokenModel)
        .options(joinedload(ActivationTokenModel.user))
        .join(UserModel)
        .where(
            UserModel.email == activation_data.email,
            ActivationTokenModel.token == activation_data.token,
        )
    )
    result = await db.execute(stmt)
    token_record = result.scalars().first()

    now_utc = datetime.now(timezone.utc)
    if (
        not token_record
        or cast(datetime, token_record.expires_at).replace(tzinfo=timezone.utc)
        < now_utc
    ):
        if token_record:
            await db.delete(token_record)
            await db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired activation token.",
        )

    user = token_record.user
    if user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User account is already active.",
        )

    user.is_active = True
    await db.delete(token_record)
    await db.commit()

    login_link = request.app.url_path_for("login_user")

    background_tasks.add_task(
        email_sender.send_activation_complete_email,
        str(activation_data.email),
        login_link.make_absolute_url(settings.BASE_APP_URL),
    )

    return MessageResponseSchema(
        message="User account activated successfully."
    )


@router.post(
    "/resend-activation/request/",
    response_model=MessageResponseSchema,
    summary="Resend Activation Email",
    description=(
        "Allows a user to request a new account activation token. "
        "If the user exists and is not yet active, previous "
        "activation tokens are invalidated, "
        "a new token is generated, and an activation email is sent. "
        "The response is the same whether or not the email is "
        "registered, so the endpoint does not reveal which emails exist. "
        "Public, no authentication required."
    ),
    status_code=status.HTTP_200_OK,
    responses={
        200: {
            "description": (
                "OK – Generic confirmation response "
                "returned regardless of whether "
                "the email is registered or already active."
            ),
            "content": {
                "application/json": {
                    "example": {
                        "message": (
                            "If you are registered, you will receive "
                            "an email with instructions."
                        )
                    }
                }
            },
        },
    },
)
async def resend_activate_account_token(
    data: ResendActivationRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    email_sender: Annotated[
        EmailSenderInterface, Depends(get_accounts_email_notificator)
    ],
    settings: Annotated[BaseAppSettings, Depends(get_settings)],
) -> MessageResponseSchema:
    stmt = select(UserModel).filter_by(email=data.email)
    result = await db.execute(stmt)
    user = result.scalars().first()

    if not user or user.is_active:
        return MessageResponseSchema(
            message=(
                "If you are registered, you will receive "
                "an email with instructions."
            )
        )

    await db.execute(
        delete(ActivationTokenModel).where(
            ActivationTokenModel.user_id == user.id
        )
    )

    activation_token = ActivationTokenModel(user_id=cast(int, user.id))
    db.add(activation_token)
    await db.commit()

    activation_link = request.app.url_path_for("activate_account")
    activation_link = activation_link.make_absolute_url(
        settings.BASE_APP_URL
    ).include_query_params(email=user.email, token=activation_token.token)

    background_tasks.add_task(
        email_sender.send_activation_email,
        str(data.email),
        activation_link,
    )

    return MessageResponseSchema(
        message=(
            "If you are registered, you will receive "
            "an email with instructions."
        )
    )


@router.post(
    "/password-reset/request/",
    response_model=MessageResponseSchema,
    summary="Request Password Reset Token",
    description=(
            "Allows a user to request a password reset "
            "token. If the user exists and is active, "
            "a new token will be generated and any existing "
            "tokens will be invalidated. The response is the same "
            "whether or not the email is registered. Public, no "
            "authentication required."
    ),
    status_code=status.HTTP_200_OK,
    responses={
        200: {
            "description": (
                "Generic confirmation returned regardless of whether "
                "the email is registered and active."
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "reset_requested": {
                            "summary": "Instructions will be sent",
                            "value": {
                                "message": (
                                    "If you are registered, you will "
                                    "receive an email with instructions."
                                ),
                            },
                        },
                    },
                },
            },
        },
    },
)
async def request_password_reset_token(
    data: PasswordResetRequestSchema,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    email_sender: Annotated[
        EmailSenderInterface,
        Depends(get_accounts_email_notificator)
    ],
    settings: Annotated[BaseAppSettings, Depends(get_settings)]
) -> MessageResponseSchema:
    stmt = select(UserModel).filter_by(email=data.email)
    result = await db.execute(stmt)
    user = result.scalars().first()

    if not user or not user.is_active:
        return MessageResponseSchema(
            message=(
                "If you are registered, you will "
                "receive an email with instructions."
            )
        )

    await db.execute(
        delete(PasswordResetTokenModel)
        .where(PasswordResetTokenModel.user_id == user.id)
    )

    reset_token = PasswordResetTokenModel(user_id=cast(int, user.id))
    db.add(reset_token)
    await db.commit()

    password_reset_complete_link = request.app.url_path_for("reset_password")
    password_reset_complete_link = (
        password_reset_complete_link.make_absolute_url(settings.BASE_APP_URL)
        .include_query_params(
            token=reset_token.token,
            email=user.email
        )
    )

    background_tasks.add_task(
        email_sender.send_password_reset_email,
        str(data.email),
        password_reset_complete_link,
    )

    return MessageResponseSchema(
        message=(
            "If you are registered, you will "
            "receive an email with instructions."
        )
    )


@router.post(
    "/reset-password/complete/",
    response_model=MessageResponseSchema,
    summary="Reset User Password",
    description=(
        "Sets a new password for an active user when the email and the "
        "reset token from the password reset email match. The new "
        "password follows the same strength rules as at registration. "
        "The token is deleted after use. Public, no authentication "
        "required."
    ),
    status_code=status.HTTP_200_OK,
    responses={
        200: {
            "description": "The password has been changed.",
            "content": {
                "application/json": {
                    "examples": {
                        "password_reset": {
                            "summary": "Password reset",
                            "value": {
                                "message": "Password reset successfully.",
                            },
                        },
                    },
                },
            },
        },
        400: {
            "description": (
                "Bad Request - The provided email or token is invalid, "
                "the token has expired, or the user account is not active."
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "invalid_email_or_token": {
                            "summary": "Invalid Email or Token",
                            "value": {
                                "detail": "Invalid email or token."
                            }
                        },
                        "expired_token": {
                            "summary": "Expired Token",
                            "value": {
                                "detail": "Invalid email or token."
                            }
                        }
                    }
                }
            },
        },
        500: {
            "description": (
                "Internal Server Error - An error occurred "
                "while resetting the password."
            ),
            "content": {
                "application/json": {
                    "example": {
                        "detail": (
                            "An error occurred while resetting the password."
                        )
                    }
                }
            },
        },
    },
)
async def reset_password(
    data: PasswordResetCompleteRequestSchema,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    email_sender: Annotated[
        EmailSenderInterface,
        Depends(get_accounts_email_notificator)
    ],
    settings: Annotated[BaseAppSettings, Depends(get_settings)]
) -> MessageResponseSchema:
    stmt = select(UserModel).filter_by(email=data.email)
    result = await db.execute(stmt)
    user = result.scalars().first()
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid email or token."
        )

    stmt = select(PasswordResetTokenModel).filter_by(user_id=user.id)
    result = await db.execute(stmt)
    token_record = result.scalars().first()

    if not token_record or token_record.token != data.token:
        if token_record:
            await db.run_sync(lambda s: s.delete(token_record))
            await db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid email or token."
        )

    expires_at = (
        cast(datetime, token_record.expires_at)
        .replace(tzinfo=timezone.utc)
    )
    if expires_at < datetime.now(timezone.utc):
        await db.run_sync(lambda s: s.delete(token_record))
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid email or token."
        )

    try:
        user.password = data.password
        await db.run_sync(lambda s: s.delete(token_record))
        await db.execute(
            delete(RefreshTokenModel)
            .where(RefreshTokenModel.user_id == user.id)
        )
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred while resetting the password."
        ) from error

    login_link = request.app.url_path_for("login_user")

    background_tasks.add_task(
        email_sender.send_password_reset_complete_email,
        str(data.email),
        login_link.make_absolute_url(settings.BASE_APP_URL),
    )

    return MessageResponseSchema(message="Password reset successfully.")


@router.post(
    "/login/",
    response_model=UserLoginResponseSchema,
    summary="User Login",
    description=(
        "Authenticates a user by email and password and returns an access "
        "token and a refresh token. Send the access token in the "
        "Authorization header as Bearer <token>; use the refresh token to "
        "get a new access token or to log out. The refresh token is "
        "valid for 7 days. Inactive accounts are rejected with 403. "
        "Public, no authentication required."
    ),
    status_code=status.HTTP_201_CREATED,
    responses={
        201: {
            "description": "The user is authenticated.",
            "content": {
                "application/json": {
                    "examples": {
                        "logged_in": {
                            "summary": "Access and refresh tokens",
                            "value": {
                                "access_token": (
                                    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
                                    ".eyJ1c2VyX2lkIjoxfQ.access-signature"
                                ),
                                "refresh_token": (
                                    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
                                    ".eyJ1c2VyX2lkIjoxfQ.refresh-signature"
                                ),
                                "token_type": "bearer",
                            },
                        },
                    },
                },
            },
        },
        401: {
            "description": "Unauthorized - Invalid email or password.",
            "content": {
                "application/json": {
                    "example": {
                        "detail": "Invalid email or password."
                    }
                }
            },
        },
        403: {
            "description": "Forbidden - User account is not activated.",
            "content": {
                "application/json": {
                    "example": {
                        "detail": "User account is not activated."
                    }
                }
            },
        },
        500: {
            "description": (
                "Internal Server Error - An error "
                "occurred while processing the request."
            ),
            "content": {
                "application/json": {
                    "example": {
                        "detail": (
                            "An error occurred while processing the request."
                        )
                    }
                }
            },
        },
    },
)
async def login_user(
    login_data: UserLoginRequestSchema,
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[BaseAppSettings, Depends(get_settings)],
    jwt_manager: Annotated[
        JWTAuthManagerInterface,
        Depends(get_jwt_auth_manager)
    ]
) -> UserLoginResponseSchema:
    stmt = select(UserModel).filter_by(email=login_data.email)
    result = await db.execute(stmt)
    user = result.scalars().first()

    if not user or not user.verify_password(login_data.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is not activated.",
        )

    jwt_refresh_token = jwt_manager.create_refresh_token({"user_id": user.id})

    try:
        refresh_token = RefreshTokenModel.create(
            user_id=user.id,
            days_valid=settings.LOGIN_TIME_DAYS,
            token=jwt_refresh_token
        )
        db.add(refresh_token)
        await db.flush()
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred while processing the request.",
        ) from error

    jwt_access_token = jwt_manager.create_access_token({"user_id": user.id})
    return UserLoginResponseSchema(
        access_token=jwt_access_token,
        refresh_token=jwt_refresh_token,
    )


@router.post(
    "/refresh/",
    response_model=TokenRefreshResponseSchema,
    summary="Refresh Access Token",
    description=(
        "Issues a new access token for a valid refresh token that was "
        "returned by login and has not been revoked by logout or a "
        "password change. The refresh token itself stays the same. "
        "Public, no authentication required: the refresh token in the "
        "body is the credential."
    ),
    status_code=status.HTTP_200_OK,
    responses={
        200: {
            "description": "A new access token has been issued.",
            "content": {
                "application/json": {
                    "examples": {
                        "token_refreshed": {
                            "summary": "New access token",
                            "value": {
                                "access_token": (
                                    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
                                    ".eyJ1c2VyX2lkIjoxfQ.new-signature"
                                ),
                                "token_type": "bearer",
                            },
                        },
                    },
                },
            },
        },
        400: {
            "description": (
                "Bad Request - The provided refresh "
                "token is invalid or expired."
            ),
            "content": {
                "application/json": {
                    "example": {
                        "detail": "Token has expired."
                    }
                }
            },
        },
        401: {
            "description": "Unauthorized - Refresh token not found.",
            "content": {
                "application/json": {
                    "example": {
                        "detail": "Refresh token not found."
                    }
                }
            },
        },
        404: {
            "description": (
                "Not Found - The user associated "
                "with the token does not exist."
            ),
            "content": {
                "application/json": {
                    "example": {
                        "detail": "User not found."
                    }
                }
            },
        },
    },
)
async def refresh_access_token(
    token_data: TokenRefreshRequestSchema,
    db: Annotated[AsyncSession, Depends(get_db)],
    jwt_manager: Annotated[
        JWTAuthManagerInterface,
        Depends(get_jwt_auth_manager)
    ],
) -> TokenRefreshResponseSchema:
    try:
        decoded_token = jwt_manager.decode_refresh_token(
            token_data.refresh_token
        )
        user_id = decoded_token.get("user_id")
    except BaseSecurityError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from error

    stmt = select(RefreshTokenModel).filter_by(token=token_data.refresh_token)
    result = await db.execute(stmt)
    refresh_token_record = result.scalars().first()
    if not refresh_token_record:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token not found.",
        )

    stmt = select(UserModel).filter_by(id=user_id)
    result = await db.execute(stmt)
    user = result.scalars().first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    new_access_token = jwt_manager.create_access_token({"user_id": user_id})

    return TokenRefreshResponseSchema(access_token=new_access_token)


@router.get(
    "/me/",
    response_model=CurrentUserResponseSchema,
    summary="Get Current User",
    description=(
        "Retrieves details of the currently authenticated active user "
        "based on the provided access token: id, email and group "
        "(user, moderator or admin). Requires an authenticated active "
        "user."
    ),
    status_code=status.HTTP_200_OK,
    responses={
        200: {
            "description": "The current user.",
            "content": {
                "application/json": {
                    "examples": {
                        "current_user": {
                            "summary": "Regular user",
                            "value": {
                                "id": 1,
                                "email": "viewer@example.com",
                                "group": "user",
                            },
                        },
                    },
                },
            },
        },
        401: UNAUTHORIZED_RESPONSE,
    },
)
async def get_user_info(
    current_user: Annotated[UserModel, Depends(get_current_user)]
) -> CurrentUserResponseSchema:
    return CurrentUserResponseSchema.model_validate(current_user)


@router.post(
    "/logout/",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Logout User",
    description=(
        "Validates the provided refresh token and revokes it by deleting "
        "the corresponding token record from the database. The access "
        "token stays valid until it expires. Public, no authentication "
        "required: the refresh token in the body is the credential."
    ),
    responses={
        400: {
            "description": (
                "Bad Request – The refresh token is invalid, expired, "
                "or otherwise fails security verification."
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "invalid_refresh_token": {
                            "summary": "Invalid or Expired Refresh Token",
                            "value": {
                                "detail": "Invalid or expired refresh token."
                            },
                        },
                    }
                }
            },
        },
    },
)
async def logout_user(
    token_data: TokenRefreshRequestSchema,
    db: Annotated[AsyncSession, Depends(get_db)],
    jwt_manager: Annotated[
        JWTAuthManagerInterface,
        Depends(get_jwt_auth_manager)
    ],
) -> None:
    try:
        jwt_manager.verify_refresh_token_or_raise(token_data.refresh_token)
    except BaseSecurityError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from error

    await db.execute(
        delete(RefreshTokenModel).filter_by(token=token_data.refresh_token)
    )
    await db.commit()


@router.post(
    "/change-password/",
    response_model=MessageResponseSchema,
    summary="Change Password",
    description=(
        "Changes the authenticated user's password after verifying "
        "the current password, and revokes all existing refresh tokens "
        "for the user, so every device has to log in again. The new "
        "password follows the strength rules from registration, must "
        "match its confirmation and must differ from the old one. "
        "Requires an authenticated active user."
    ),
    responses={
        200: {
            "description": "The password has been changed.",
            "content": {
                "application/json": {
                    "examples": {
                        "password_changed": {
                            "summary": "Password changed",
                            "value": {
                                "message": "Password changed successfully.",
                            },
                        },
                    },
                },
            },
        },
        400: {
            "description": (
                "Bad Request – The provided current password does not match."
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "password_mismatch": {
                            "summary": "Old Password Mismatch",
                            "value": {
                                "detail": "Old password does not match"
                            },
                        },
                    }
                }
            },
        },
        401: UNAUTHORIZED_RESPONSE,
        500: {
            "description": (
                "Internal Server Error – Failed to update the password "
                "in the database."
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "database_error": {
                            "summary": "Database Error",
                            "value": {
                                "detail": (
                                    "An error occurred while changing "
                                    "the password."
                                )
                            },
                        },
                    }
                }
            },
        },
    },
)
async def change_password(
    change_data: ChangePasswordRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UserModel, Depends(get_current_user)]
) -> MessageResponseSchema:
    if not current_user.verify_password(change_data.old_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Old password does not match",
        )

    try:
        current_user.password = change_data.new_password
        await db.execute(
            delete(RefreshTokenModel)
            .where(RefreshTokenModel.user_id == current_user.id)
        )
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred while changing the password."
        ) from error

    return MessageResponseSchema(message="Password changed successfully.")
