import asyncio
from datetime import datetime, timezone

from celery import shared_task
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    ActivationTokenModel,
    PasswordResetTokenModel,
    get_celery_db,
)


async def clean_up_activation_and_reset_password_table(
    db: AsyncSession,
) -> None:
    today_utc = datetime.now(timezone.utc)

    await db.execute(
        delete(ActivationTokenModel).where(
            ActivationTokenModel.expires_at < today_utc
        )
    )
    await db.execute(
        delete(PasswordResetTokenModel).where(
            PasswordResetTokenModel.expires_at < today_utc
        )
    )
    await db.commit()


async def start_clean_up() -> None:
    async with get_celery_db() as session:
        await clean_up_activation_and_reset_password_table(session)


@shared_task(name="cleanup_expired_tokens")
def cleanup_expired_tokens() -> None:
    asyncio.run(start_clean_up())
