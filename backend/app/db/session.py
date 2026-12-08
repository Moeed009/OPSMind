from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    database_url = get_settings().app_database_url
    if not database_url:
        raise RuntimeError(
            "APP_DATABASE_URL must point to the Supabase PostgreSQL app-role connection."
        )
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_recycle=180,
        pool_size=10,
        max_overflow=10,
        connect_args={
            "prepare_threshold": None,
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 5,
        },
    )


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def dispose_engine() -> None:
    if get_engine.cache_info().currsize > 0:
        get_engine().dispose()
    get_session_factory.cache_clear()
    get_engine.cache_clear()

