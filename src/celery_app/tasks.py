from celery import shared_task


@shared_task(name="cleanup_expired_tokens")
def cleanup_expired_tokens() -> None:
    ...
