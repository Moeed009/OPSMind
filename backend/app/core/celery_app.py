
from __future__ import annotations

import logging

from celery import Celery

from app.core.config import get_settings

logger = logging.getLogger("opsmind.celery")
settings = get_settings()

celery_app = Celery(
    "opsmind",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.workflows.tasks"],
)
celery_app.set_default()

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=600,
    task_soft_time_limit=300,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "poll-all-active-connectors": {
            "task": "opsmind.poll_all_connectors",
            "schedule": 120.0,
            "options": {"expires": 115},
        },
        "schedule-department-workflows": {
            "task": "opsmind.schedule_department_workflows",
            "schedule": 60.0,
            "options": {"expires": 55},
        },
        "platform-monitor": {
            "task": "opsmind.platform_monitor",
            "schedule": 60.0,
            "options": {"expires": 55},
        },
        "process-storage-cleanup": {
            "task": "opsmind.process_storage_cleanup",
            "schedule": 60.0,
            "options": {"expires": 55},
        },
        "reembed-missing-chunks": {
            "task": "opsmind.reembed_missing_chunks",
            "schedule": 900.0,
            "options": {"expires": 850},
        },
        "cleanup-expired-social-videos": {
            "task": "opsmind.cleanup_expired_social_videos",
            "schedule": 86400.0,
            "options": {"expires": 3600},
        },
    },
)
