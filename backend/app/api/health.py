import threading

import redis
from fastapi import APIRouter, Response, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.db.session import get_engine

router = APIRouter(tags=["health"])

_redis_lock = threading.Lock()
_redis_client: redis.Redis | None = None
_redis_client_url: str | None = None


class HealthResponse(BaseModel):
    status: str
    app: str


class ReadinessResponse(BaseModel):
    status: str
    database: bool
    redis: bool


def get_redis_client() -> redis.Redis:
    
    global _redis_client, _redis_client_url
    url = get_settings().redis_url
    with _redis_lock:
        if _redis_client is None or _redis_client_url != url:
            if _redis_client is not None:
                try:
                    _redis_client.close()
                except redis.RedisError:
                    pass
            _redis_client = redis.Redis.from_url(
                url,
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            _redis_client_url = url
        return _redis_client


def close_redis_client() -> None:
    global _redis_client, _redis_client_url
    with _redis_lock:
        if _redis_client is not None:
            try:
                _redis_client.close()
            except redis.RedisError:
                pass
            _redis_client = None
            _redis_client_url = None


def check_database() -> bool:
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except (SQLAlchemyError, RuntimeError):
        return False


def check_redis() -> bool:
    try:
        return bool(get_redis_client().ping())
    except redis.RedisError:
        return False


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    settings = get_settings()
    return HealthResponse(status="ok", app=settings.app_name)


@router.get("/health/ready", response_model=ReadinessResponse)
def ready(response: Response) -> ReadinessResponse:
    database_ok = check_database()
    redis_ok = check_redis()
    is_ready = database_ok and redis_ok
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(
        status="ready" if is_ready else "degraded",
        database=database_ok,
        redis=redis_ok,
    )
