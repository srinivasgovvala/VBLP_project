"""Celery application configuration for asynchronous individual email delivery."""

import os
from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("personalized_mailer")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
