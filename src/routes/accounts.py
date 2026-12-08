from datetime import datetime, timezone
from typing import Annotated, cast

from fastapi import APIRouter, Depends, status, HTTPException
from fastapi.requests import Request
from sqlalchemy import select, delete
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from config import (
    get_accounts_email_notificator,
    get_settings,
    BaseAppSettings,
)
from database import (
    get_db,
    UserModel,
    UserGroupModel,
    UserGroupEnum,
    ActivationTokenModel,
)
from notifications import EmailSenderInterface
from schemas import (
    UserRegistrationRequestSchema,
    UserRegistrationResponseSchema,
    UserActivationRequestSchema,
    MessageResponseSchema,
    ResendActivationRequest,
)

router = APIRouter()


@router.post(
    "/register/",
    response_model=UserRegistrationResponseSchema,
    summary="User Registration",
    description="Register a new user with an email and password.",
    status_code=status.HTTP_201_CREATED,
    responses={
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

        await email_sender.send_activation_email(
            new_user.email, activation_link
        )
        return UserRegistrationResponseSchema.model_validate(new_user)


@router.post(
    "/activate/",
    response_model=MessageResponseSchema,
    summary="Activate User Account",
    description=(
        "Activate a user's account using their email and activation token."
    ),
    status_code=status.HTTP_200_OK,
    responses={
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
    db: Annotated[AsyncSession, Depends(get_db)],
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

    login_link = "http://127.0.0.1/accounts/login/"

    await email_sender.send_activation_complete_email(
        str(activation_data.email), login_link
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
        "a new token is generated, and an activation email is sent."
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

    await email_sender.send_activation_email(str(data.email), activation_link)

    return MessageResponseSchema(
        message=(
            "If you are registered, you will receive "
            "an email with instructions."
        )
    )
