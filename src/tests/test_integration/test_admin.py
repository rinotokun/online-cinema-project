from collections.abc import Awaitable, Callable
from unittest.mock import patch

import pytest

from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_settings
from database import (
    ActivationTokenModel,
    UserGroupEnum,
    UserGroupModel,
    UserModel,
)
from security.http import moderator_or_admin
from security.interfaces import JWTAuthManagerInterface
from tests.doubles.stubs.emails import StubEmailSender


USERS_URL = "/api/v1/admin/users"
NONEXISTENT_USER_ID = 999

ADMIN_REQUESTS = [
    pytest.param("PATCH", "group", {"group": "admin"}, id="change_group"),
    pytest.param("POST", "activate", None, id="activate"),
]


@pytest.fixture
def auth_headers(
    jwt_manager: JWTAuthManagerInterface,
) -> Callable[[UserModel], dict[str, str]]:
    def _auth_headers(user: UserModel) -> dict[str, str]:
        token = jwt_manager.create_access_token({"user_id": user.id})
        return {"Authorization": f"Bearer {token}"}

    return _auth_headers


@pytest.fixture
async def admin(
    create_user: Callable[..., Awaitable[UserModel]],
) -> UserModel:
    return await create_user("admin@example.com", group=UserGroupEnum.ADMIN)


async def get_group_and_status(
    db_session: AsyncSession, user_id: int
) -> tuple[UserGroupEnum, bool]:
    result = await db_session.execute(
        select(UserGroupModel.name, UserModel.is_active)
        .join(UserModel, UserModel.group_id == UserGroupModel.id)
        .where(UserModel.id == user_id)
    )
    group, is_active = result.one()
    return group, is_active


async def get_activation_token_owners(db_session: AsyncSession) -> list[int]:
    result = await db_session.execute(select(ActivationTokenModel.user_id))
    return list(result.scalars().all())


@pytest.mark.parametrize("method, action, body", ADMIN_REQUESTS)
async def test_admin_routes_reject_anonymous(
    client: AsyncClient,
    db_session: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
    method: str,
    action: str,
    body: dict[str, str] | None,
) -> None:
    target = await create_user("target@example.com", is_active=False)

    response = await client.request(
        method, f"{USERS_URL}/{target.id}/{action}/", json=body
    )

    assert (
        response.status_code == 401
    ), "Expected status code 401 without an access token."
    assert await get_group_and_status(db_session, target.id) == (
        UserGroupEnum.USER,
        False,
    ), "A rejected request must not change the user."


@pytest.mark.parametrize(
    "group", [UserGroupEnum.USER, UserGroupEnum.MODERATOR]
)
@pytest.mark.parametrize("method, action, body", ADMIN_REQUESTS)
async def test_admin_routes_reject_other_groups(
    client: AsyncClient,
    db_session: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
    auth_headers: Callable[[UserModel], dict[str, str]],
    method: str,
    action: str,
    body: dict[str, str] | None,
    group: UserGroupEnum,
) -> None:
    target = await create_user("target@example.com", is_active=False)
    current_user = await create_user("current@example.com", group=group)

    response = await client.request(
        method,
        f"{USERS_URL}/{target.id}/{action}/",
        json=body,
        headers=auth_headers(current_user),
    )

    assert (
        response.status_code == 403
    ), f"Expected status code 403 for the {group.value} group."
    assert await get_group_and_status(db_session, target.id) == (
        UserGroupEnum.USER,
        False,
    ), "A rejected request must not change the user."


@pytest.mark.parametrize("method, action, body", ADMIN_REQUESTS)
async def test_admin_routes_nonexistent_user(
    client: AsyncClient,
    admin: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    method: str,
    action: str,
    body: dict[str, str] | None,
) -> None:
    response = await client.request(
        method,
        f"{USERS_URL}/{NONEXISTENT_USER_ID}/{action}/",
        json=body,
        headers=auth_headers(admin),
    )

    assert (
        response.status_code == 404
    ), "Expected status code 404 for a nonexistent user."
    assert response.json()["detail"] == "User not found."


@pytest.mark.parametrize(
    "new_group", [UserGroupEnum.MODERATOR, UserGroupEnum.ADMIN]
)
async def test_change_group_success(
    client: AsyncClient,
    db_session: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
    admin: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    new_group: UserGroupEnum,
) -> None:
    other_user = await create_user("other@example.com")
    target = await create_user("target@example.com")

    response = await client.patch(
        f"{USERS_URL}/{target.id}/group/",
        json={"group": new_group.value},
        headers=auth_headers(admin),
    )

    assert response.status_code == 200, "Expected status code 200."
    assert response.json() == {
        "id": target.id,
        "email": target.email,
        "group": new_group.value,
    }, "The response must show the user with the new group."
    assert await get_group_and_status(db_session, target.id) == (
        new_group,
        True,
    ), "The new group must be saved in the database."
    assert await get_group_and_status(db_session, other_user.id) == (
        UserGroupEnum.USER,
        True,
    ), "Other users must keep their group."


async def test_admin_cannot_change_own_group(
    client: AsyncClient,
    db_session: AsyncSession,
    admin: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    response = await client.patch(
        f"{USERS_URL}/{admin.id}/group/",
        json={"group": "user"},
        headers=auth_headers(admin),
    )

    assert (
        response.status_code == 400
    ), "Expected status code 400 when an admin changes their own group."
    assert await get_group_and_status(db_session, admin.id) == (
        UserGroupEnum.ADMIN,
        True,
    ), "The admin must stay an admin."


async def test_change_group_unknown_group(
    client: AsyncClient,
    db_session: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
    admin: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    target = await create_user("target@example.com")

    response = await client.patch(
        f"{USERS_URL}/{target.id}/group/",
        json={"group": "boss"},
        headers=auth_headers(admin),
    )

    assert (
        response.status_code == 422
    ), "Expected status code 422 for an unknown group."
    assert response.json()["detail"][0]["loc"] == ["body", "group"]
    assert await get_group_and_status(db_session, target.id) == (
        UserGroupEnum.USER,
        True,
    ), "The group must not change."


async def test_activate_user_success(
    client: AsyncClient,
    db_session: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
    admin: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    email_sender_stub: StubEmailSender,
) -> None:
    other_user = await create_user("other@example.com", is_active=False)
    target = await create_user("target@example.com", is_active=False)
    db_session.add_all(
        [
            ActivationTokenModel(user_id=other_user.id),
            ActivationTokenModel(user_id=target.id),
        ]
    )
    await db_session.commit()

    with patch.object(
        email_sender_stub, "send_activation_complete_email"
    ) as mock_email:
        response = await client.post(
            f"{USERS_URL}/{target.id}/activate/",
            headers=auth_headers(admin),
        )

    assert response.status_code == 200, "Expected status code 200."
    assert await get_group_and_status(db_session, target.id) == (
        UserGroupEnum.USER,
        True,
    ), "The user must become active in the database."
    assert await get_group_and_status(db_session, other_user.id) == (
        UserGroupEnum.USER,
        False,
    ), "Other users must stay inactive."
    assert await get_activation_token_owners(db_session) == [
        other_user.id
    ], "Only the activation token of the activated user must be deleted."

    mock_email.assert_awaited_once()
    email, login_link = mock_email.await_args.args
    assert email == target.email, "The email went to the wrong address."
    assert (
        str(login_link)
        == f"{get_settings().BASE_APP_URL}/api/v1/accounts/login/"
    ), "The email must link to the login route."


async def test_activate_already_active_user(
    client: AsyncClient,
    create_user: Callable[..., Awaitable[UserModel]],
    admin: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    email_sender_stub: StubEmailSender,
) -> None:
    target = await create_user("target@example.com")

    with patch.object(
        email_sender_stub, "send_activation_complete_email"
    ) as mock_email:
        response = await client.post(
            f"{USERS_URL}/{target.id}/activate/",
            headers=auth_headers(admin),
        )

    assert (
        response.status_code == 400
    ), "Expected status code 400 for an active user."
    assert response.json()["detail"] == "User account is already active."
    mock_email.assert_not_awaited()


@pytest.mark.parametrize(
    "group", [UserGroupEnum.MODERATOR, UserGroupEnum.ADMIN]
)
def test_moderator_or_admin_allows(group: UserGroupEnum) -> None:
    user = UserModel(group=UserGroupModel(name=group))

    assert moderator_or_admin(user) is user


def test_moderator_or_admin_rejects_user() -> None:
    user = UserModel(group=UserGroupModel(name=UserGroupEnum.USER))

    with pytest.raises(HTTPException) as error:
        moderator_or_admin(user)

    assert error.value.status_code == 403
