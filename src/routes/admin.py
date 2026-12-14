from typing import Annotated

from fastapi import APIRouter, Depends, status, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db, UserModel, UserGroupModel
from schemas import UserGroupSchema, CurrentUserResponseSchema
from security.http import admin_only

router = APIRouter()


@router.patch(
    "/users/{user_id}/group/",
    response_model=CurrentUserResponseSchema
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
