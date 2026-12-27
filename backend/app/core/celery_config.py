"""Celery 配置 — 异步任务 + 定时调度

broker / result backend 从 settings.REDIS_URL 派生（db 0 / db 1），
Docker 部署时由 REDIS_URL=redis://redis:6379/0 自动指向容器内 Redis。
"""

from urllib.parse import urlparse, urlunparse

from celery import Celery
from celery.schedules import crontab

from app.core.config import settings


def _redis_url(db_index: int) -> str:
    """把 REDIS_URL 的 db 号替换为指定值"""
    parsed = urlparse(settings.REDIS_URL)
    return urlunparse(parsed._replace(path=f"/{db_index}"))


celery_app = Celery(
    "zhishu",
    broker=_redis_url(0),
    backend=_redis_url(1),
    # 显式加载定时任务模块（autodiscover 只覆盖 app.tasks 包本身）
    include=["app.tasks.evaluation_tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Shanghai",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=300,
    task_soft_time_limit=240,
)

# 定时任务调度
celery_app.conf.beat_schedule = {
    "generate-daily-evaluation-reports": {
        "task": "app.tasks.evaluation_tasks.generate_daily_reports",
        "schedule": crontab(hour=4, minute=0),  # 每天凌晨 4 点
    },
}

celery_app.autodiscover_tasks(["app.tasks"])
