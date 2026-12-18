from typing import Annotated

from fastapi import Request, HTTPException, status, Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import joinedload
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_jwt_auth_manager
from database import UserModel, get_db, UserGroupEnum
from exceptions import BaseSecurityError
from security.interfaces import JWTAuthManagerInterface


bearer_scheme = HTTPBearer(auto_error=False)


def get_token(
    request: Request,
    _credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme)
    ] = None,
) -> str:
    authorization: str = request.headers.get("Authorization")

    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization header is missing"
        )

    scheme, _, token = authorization.partition(" ")

    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=(
                "Invalid Authorization header "
                "format. Expected 'Bearer <token>'"
            )
        )

    return token


async def get_current_user(
    token: Annotated[str, Depends(get_token)],
    db: Annotated[AsyncSession, Depends(get_db)],
    jwt_manager: Annotated[
        JWTAuthManagerInterface,
        Depends(get_jwt_auth_manager)
    ]
) -> UserModel:
    try:
        decoded_token = jwt_manager.decode_access_token(token)
        user_id = decoded_token.get("user_id")
    except BaseSecurityError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(error),
        ) from error

    stmt_user_db = (
        select(UserModel)
        .options(joinedload(UserModel.group))
        .where(UserModel.id == user_id)
    )
    result_user_db = await db.execute(stmt_user_db)
    user_db = result_user_db.scalars().first()
    if not user_db or not user_db.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Failed to confirm credentials.",
        )

    return user_db


class CheckUserGroup:
    def __init__(self, groups: list[UserGroupEnum]) -> None:
        self.groups = groups

    def __call__(
        self,
        current_user: Annotated[UserModel, Depends(get_current_user)]
    ) -> UserModel:
        if current_user.group.name not in self.groups:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access is denied for your group."
            )

        return current_user


moderator_or_admin = CheckUserGroup(
    [UserGroupEnum.MODERATOR, UserGroupEnum.ADMIN]
)
admin_only = CheckUserGroup([UserGroupEnum.ADMIN])
