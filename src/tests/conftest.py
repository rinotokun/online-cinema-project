from typing import AsyncGenerator

import pytest_asyncio

from httpx import AsyncClient, ASGITransport
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_settings, get_accounts_email_notificator
from database import (
    reset_database,
    get_db_contextmanager,
    UserGroupEnum,
    UserGroupModel,
)
from main import app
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
