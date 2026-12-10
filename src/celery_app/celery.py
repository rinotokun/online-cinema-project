from celery import Celery

from config import get_settings

settings = get_settings()

app = Celery("src")
app.config_from_object(settings, namespace="CELERY")
app.autodiscover_tasks(["celery_app"])
