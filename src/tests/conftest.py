from collections.abc import Awaitable, Callable
from typing import AsyncGenerator

import pytest
import pytest_asyncio

from httpx import AsyncClient, ASGITransport
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import (
    get_settings,
    get_accounts_email_notificator,
    get_jwt_auth_manager,
)
from database import (
    reset_database,
    get_db_contextmanager,
    UserGroupEnum,
    UserGroupModel,
    UserModel,
)
from main import app
from security.interfaces import JWTAuthManagerInterface
from tests.doubles.stubs.emails import StubEmailSender


@pytest_asyncio.fixture(scope="function")
async def email_sender_stub() -> StubEmailSender:
    return StubEmailSender()


@pytest_asyncio.fixture(scope="function")
async def client(
    email_sender_stub: StubEmailSender,
) -> AsyncGenerator[AsyncClient, None]:
    app.dependency_overrides[get_accounts_email_notificator] = (
        lambda: email_sender_stub
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as async_client:
        yield async_client

    app.dependency_overrides.clear()


@pytest_asyncio.fixture(scope="function")
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    async with get_db_contextmanager() as session:
        yield session


@pytest_asyncio.fixture(scope="function", autouse=True)
async def reset_db() -> AsyncGenerator[None, None]:
    await reset_database()
    yield


@pytest_asyncio.fixture(scope="function")
async def seed_user_groups(
    db_session: AsyncSession,
) -> AsyncGenerator[AsyncSession, None]:
    result = await db_session.execute(select(UserGroupModel.name))
    existing_names = list(result.scalars().all())

    missing_groups = [
        {"name": group.value}
        for group in UserGroupEnum
        if group.value not in existing_names
    ]

    if missing_groups:
        await db_session.execute(insert(UserGroupModel).values(missing_groups))

    await db_session.commit()
    yield db_session


@pytest.fixture(scope="function")
def jwt_manager() -> JWTAuthManagerInterface:
    return get_jwt_auth_manager(get_settings())


@pytest.fixture(scope="function")
def auth_headers(
    jwt_manager: JWTAuthManagerInterface,
) -> Callable[[UserModel], dict[str, str]]:
    def _auth_headers(user: UserModel) -> dict[str, str]:
        token = jwt_manager.create_access_token({"user_id": user.id})
        return {"Authorization": f"Bearer {token}"}

    return _auth_headers


@pytest.fixture(scope="function")
def user_password() -> str:
    return "StrongPassword123!"


@pytest_asyncio.fixture(scope="function")
async def create_user(
    db_session: AsyncSession,
    seed_user_groups: AsyncSession,
    user_password: str,
) -> Callable[..., Awaitable[UserModel]]:
    result = await db_session.execute(select(UserGroupModel))
    user_groups = {group.name: group for group in result.scalars().all()}

    async def _create_user(
        email: str,
        is_active: bool = True,
        group: UserGroupEnum = UserGroupEnum.USER,
    ) -> UserModel:
        user = UserModel.create(
            email=email,
            raw_password=user_password,
            group_id=user_groups[group].id,
        )
        user.is_active = is_active
        db_session.add(user)
        await db_session.commit()
        return user

    return _create_user


@pytest_asyncio.fixture(scope="function")
async def active_user(
    create_user: Callable[..., Awaitable[UserModel]],
) -> UserModel:
    return await create_user("active_user@example.com")


@pytest_asyncio.fixture(scope="function")
async def moderator(
    create_user: Callable[..., Awaitable[UserModel]],
) -> UserModel:
    return await create_user(
        "moderator@example.com", group=UserGroupEnum.MODERATOR
    )


@pytest_asyncio.fixture(scope="function")
async def user_tokens(
    client: AsyncClient,
    active_user: UserModel,
    user_password: str,
) -> dict[str, str]:
    response = await client.post(
        "/api/v1/accounts/login/",
        json={"email": active_user.email, "password": user_password},
    )
    assert response.status_code == 201, "Login in the fixture failed."
    return response.json()
