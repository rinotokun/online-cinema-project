import os

from pathlib import Path

from celery.schedules import crontab
from pydantic_settings import BaseSettings, SettingsConfigDict


class BaseAppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    BASE_APP_URL: str = "http://127.0.0.1:8000"
    BASE_DIR: Path = Path(__file__).parent.parent

    PATH_TO_EMAIL_TEMPLATES_DIR: str = str(
        BASE_DIR / "notifications" / "templates"
    )
    ACTIVATION_EMAIL_TEMPLATE_NAME: str = "activation_request.html"
    ACTIVATION_COMPLETE_EMAIL_TEMPLATE_NAME: str = "activation_complete.html"
    PASSWORD_RESET_TEMPLATE_NAME: str = "password_reset_request.html"
    PASSWORD_RESET_COMPLETE_TEMPLATE_NAME: str = "password_reset_complete.html"
    COMMENT_REPLY_TEMPLATE_NAME: str = "comment_reply.html"
    COMMENT_LIKE_TEMPLATE_NAME: str = "comment_like.html"

    LOGIN_TIME_DAYS: int = 7

    EMAIL_HOST: str = os.getenv("EMAIL_HOST", "host")
    EMAIL_PORT: int = int(os.getenv("EMAIL_PORT", 25))
    EMAIL_HOST_USER: str = os.getenv("EMAIL_HOST_USER", "testuser")
    EMAIL_HOST_PASSWORD: str = os.getenv(
        "EMAIL_HOST_PASSWORD", "test_password"
    )
    EMAIL_USE_TLS: bool = os.getenv("EMAIL_USE_TLS", "False").lower() == "true"

    CELERY_ACCEPT_CONTENT: list[str] = ["json"]
    CELERY_TASK_SERIALIZER: str = "json"
    CELERY_RESULT_SERIALIZER: str = "json"

    CELERY_BROKER_URL: str = os.getenv("CELERY_BROKER_URL")
    CELERY_TIMEZONE: str = "Europe/Kyiv"
    CELERY_TASK_TIME_LIMIT: int = 30 * 60
    CELERY_TASK_IGNORE_RESULT: bool = True

    CELERY_BEAT_SCHEDULE: dict = {
        "cleanup_expired_tokens_every_day": {
            "task": "cleanup_expired_tokens",
            "schedule": crontab(hour=8, minute=0),
        }
    }


class Settings(BaseAppSettings):
    POSTGRES_USER: str
    POSTGRES_PASSWORD: str
    POSTGRES_HOST: str
    POSTGRES_DB_PORT: int
    POSTGRES_DB: str

    SECRET_KEY_ACCESS: str
    SECRET_KEY_REFRESH: str
    JWT_SIGNING_ALGORITHM: str

    DOCS_USERNAME: str
    DOCS_PASSWORD: str


class TestingSettings(BaseAppSettings):
    PATH_TO_DB: str = ":memory:"
    SECRET_KEY_ACCESS: str = "SECRET_KEY_ACCESS"
    SECRET_KEY_REFRESH: str = "SECRET_KEY_REFRESH"
    JWT_SIGNING_ALGORITHM: str = "HS256"
    CELERY_BROKER_URL: str = "CELERY_BROKER_URL"
    DOCS_USERNAME: str = "docs_user"
    DOCS_PASSWORD: str = "docs_password"
