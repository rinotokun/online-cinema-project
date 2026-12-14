from typing import Annotated

from fastapi import APIRouter, Depends, status, HTTPException
from fastapi.requests import Request
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from config import (
    get_accounts_email_notificator,
    get_settings,
    BaseAppSettings,
)
from database import get_db, UserModel, UserGroupModel, ActivationTokenModel
from notifications import EmailSenderInterface
from schemas import (
    UserGroupSchema,
    CurrentUserResponseSchema,
    MessageResponseSchema,
)
from security.http import admin_only

router = APIRouter()


@router.patch(
    "/users/{user_id}/group/",
    response_model=CurrentUserResponseSchema,
    summary="Change user group",
    description=(
        "Changes the group of a specified user. "
        "Accessible only to users with the `ADMIN` group. "
        "An administrator cannot change their own group."
    ),
    responses={
        400: {
            "description": "Invalid request or attempt to change own group",
            "content": {
                "application/json": {
                    "examples": {
                        "self_group_change": {
                            "summary": "Admin changing own group",
                            "value": {
                                "detail": (
                                    "Admin cannot change his own group."
                                )
                            },
                        }
                    }
                }
            },
        },
        403: {
            "description": "Insufficient permissions",
            "content": {
                "application/json": {
                    "examples": {
                        "not_admin": {
                            "summary": "User is not an admin",
                            "value": {
                                "detail": "Access is denied for your group."
                            },
                        }
                    }
                }
            },
        },
        404: {
            "description": "Target user not found",
            "content": {
                "application/json": {
                    "examples": {
                        "user_not_found": {
                            "summary": "User does not exist",
                            "value": {"detail": "User not found."},
                        }
                    }
                }
            },
        },
        500: {
            "description": "Group lookup or database error",
            "content": {
                "application/json": {
                    "examples": {
                        "group_not_found": {
                            "summary": "Target group missing in DB",
                            "value": {"detail": "User group not found."},
                        },
                        "db_error": {
                            "summary": "Failed to commit group update",
                            "value": {
                                "detail": (
                                    "An error occurred while changing "
                                    "the user's group."
                                )
                            },
                        },
                    }
                }
            },
        },
    },
)
async def change_user_group(
    user_id: int,
    group: UserGroupSchema,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: Annotated[UserModel, Depends(admin_only)]
) -> CurrentUserResponseSchema:
    if user_id == admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Admin cannot change his own group."
        )

    result_user = await db.execute(
        select(UserModel)
        .where(UserModel.id == user_id)
    )
    db_user = result_user.scalar_one_or_none()
    if not db_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found."
        )

    result_group = await db.execute(
        select(UserGroupModel)
        .where(UserGroupModel.name == group.group)
    )
    db_group = result_group.scalar_one_or_none()
    if not db_group:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="User group not found."
        )

    try:
        db_user.group = db_group
        await db.commit()
        await db.refresh(db_user)
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred while changing the user's group."
        ) from error
    else:
        return CurrentUserResponseSchema.model_validate(db_user)


@router.post(
    "/users/{user_id}/activate/",
    response_model=MessageResponseSchema,
    dependencies=[Depends(admin_only)],
    summary="Manual account activation",
    description=(
        "Manually activates a user account by ID, deletes pending "
        "activation tokens, and sends a confirmation email with a login "
        "link. Accessible only to administrators."
    ),
    responses={
        400: {
            "description": "User account is already active",
            "content": {
                "application/json": {
                    "examples": {
                        "already_active": {
                            "summary": "Account already active",
                            "value": {
                                "detail": (
                                    "User account is already active."
                                )
                            },
                        }
                    }
                }
            },
        },
        403: {
            "description": "Insufficient permissions",
            "content": {
                "application/json": {
                    "examples": {
                        "not_admin": {
                            "summary": "User is not an admin",
                            "value": {
                                "detail": "Access is denied for your group."
                            },
                        }
                    }
                }
            },
        },
        404: {
            "description": "Target user not found",
            "content": {
                "application/json": {
                    "examples": {
                        "user_not_found": {
                            "summary": "User does not exist",
                            "value": {"detail": "User not found."},
                        }
                    }
                }
            },
        },
        500: {
            "description": "Database error during activation",
            "content": {
                "application/json": {
                    "examples": {
                        "activation_error": {
                            "summary": "Failed to activate account",
                            "value": {
                                "detail": (
                                    "An error occurred while activating "
                                    "the user account."
                                )
                            },
                        }
                    }
                }
            },
        },
    },
)
async def manual_account_activation(
    user_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[BaseAppSettings, Depends(get_settings)],
    email_sender: Annotated[
        EmailSenderInterface, Depends(get_accounts_email_notificator)
    ],
) -> MessageResponseSchema:
    result_user = await db.execute(
        select(UserModel)
        .where(UserModel.id == user_id)
    )
    db_user = result_user.scalar_one_or_none()
    if not db_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found."
        )
    if db_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User account is already active.",
        )

    try:
        db_user.is_active = True
        await db.execute(
            delete(ActivationTokenModel)
            .where(ActivationTokenModel.user_id == db_user.id)
        )
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred while activating the user account."
        ) from error
    else:
        login_link = request.app.url_path_for("login_user")
        await email_sender.send_activation_complete_email(
            str(db_user.email),
            login_link.make_absolute_url(settings.BASE_APP_URL)
        )

        return MessageResponseSchema(
            message="User account activated successfully."
        )
