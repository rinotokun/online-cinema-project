from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from celery_app.celery import app
from celery_app.tasks import (
    clean_up_activation_and_reset_password_table,
    cleanup_expired_tokens,
    start_clean_up,
)
from database import (
    ActivationTokenModel,
    PasswordResetTokenModel,
    UserModel,
)


async def create_tokens(
    db_session: AsyncSession, user_id: int, expires_at: datetime
) -> None:
    db_session.add_all(
        [
            ActivationTokenModel(user_id=user_id, expires_at=expires_at),
            PasswordResetTokenModel(user_id=user_id, expires_at=expires_at),
        ]
    )
    await db_session.commit()


async def get_token_owners(
    db_session: AsyncSession,
    model: type[ActivationTokenModel] | type[PasswordResetTokenModel],
) -> list[int]:
    result = await db_session.execute(select(model.user_id))
    return list(result.scalars().all())


async def test_clean_up_deletes_only_expired_tokens(
    db_session: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
) -> None:
    now = datetime.now(timezone.utc)
    expired_user = await create_user("expired@example.com")
    valid_user = await create_user("valid@example.com")
    valid_user_id = valid_user.id

    await create_tokens(db_session, expired_user.id, now - timedelta(days=1))
    await create_tokens(db_session, valid_user_id, now + timedelta(days=1))

    await clean_up_activation_and_reset_password_table(db_session)
    # Drops uncommitted changes, so a missing commit fails the test.
    await db_session.rollback()

    assert await get_token_owners(db_session, ActivationTokenModel) == [
        valid_user_id
    ], "Only the expired activation token must be deleted."
    assert await get_token_owners(db_session, PasswordResetTokenModel) == [
        valid_user_id
    ], "Only the expired password reset token must be deleted."


async def test_start_clean_up_runs_with_its_own_session(
    db_session: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
) -> None:
    user = await create_user("expired@example.com")
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    await create_tokens(db_session, user.id, yesterday)

    await start_clean_up()

    assert (
        await get_token_owners(db_session, ActivationTokenModel) == []
    ), "The expired activation token must be deleted."
    assert (
        await get_token_owners(db_session, PasswordResetTokenModel) == []
    ), "The expired password reset token must be deleted."


def test_beat_schedule_uses_cleanup_task_name() -> None:
    scheduled_tasks = [
        entry["task"] for entry in app.conf.beat_schedule.values()
    ]

    assert (
        cleanup_expired_tokens.name in scheduled_tasks
    ), "Beat must send the task under the name it is registered with."
