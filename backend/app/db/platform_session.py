"""Dedicated platform-level SQLAlchemy engine & session factory (usable ONLY via require_super_admin)."""
from __future__ import annotations

from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


@lru_cache
def get_platform_engine() -> Engine:
    database_url = get_settings().database_url
    if not database_url:
        raise RuntimeError(
            "DATABASE_URL must be configured for platform-level Super Admin operations."
        )
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_recycle=180,
        pool_size=3,
        max_overflow=3,
        connect_args={
            "prepare_threshold": None,
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 5,
        },
    )


@lru_cache
def get_platform_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_platform_engine(), expire_on_commit=False)


def dispose_platform_engine() -> None:
    if get_platform_engine.cache_info().currsize > 0:
        get_platform_engine().dispose()
    get_platform_session_factory.cache_clear()
    get_platform_engine.cache_clear()
