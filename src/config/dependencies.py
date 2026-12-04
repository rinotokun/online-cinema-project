import os

from config.settings import Settings, BaseAppSettings


def get_settings() -> BaseAppSettings:
    return Settings()
