from __future__ import annotations

import logging
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import health
from app.api.superadmin.router import router as superadmin_router
from app.api.v1.router import router as v1_router
from app.core.config import Settings, get_settings, validate_superadmin_startup_settings
from app.core.csrf import CSRFOriginMiddleware, get_allowed_origins
from app.core.logging import configure_logging, get_request_id, reset_request_id, set_request_id
from app.db import platform_session as platform_session_module
from app.db import session as db_session_module

logger = logging.getLogger("opsmind.app")

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._\-:]{1,128}$")
_DOC_PATHS: frozenset[str] = frozenset(
    {
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
        "/openapi.json",
    }
)


def _is_docs_path(path: str, api_prefix: str = "") -> bool:
    normalized = path.rstrip("/") or "/"
    if normalized in _DOC_PATHS:
        return True
    if api_prefix:
        prefix = api_prefix.rstrip("/")
        if normalized.startswith(prefix):
            stripped = normalized[len(prefix) :] or "/"
            if stripped in _DOC_PATHS:
                return True
    return False


def _resolve_request_id(raw_header: str | None) -> str:
    if raw_header:
        candidate = raw_header.strip()
        if _SAFE_REQUEST_ID_RE.match(candidate):
            return candidate
    return str(uuid.uuid4())


def _dispose_resources() -> None:
    if hasattr(db_session_module, "dispose_engine"):
        try:
            db_session_module.dispose_engine()
        except Exception as exc:
            logger.warning("Error disposing DB engine via dispose_engine: %s", exc)
    elif hasattr(db_session_module, "get_engine"):
        get_engine_fn = db_session_module.get_engine
        cache_info = (
            get_engine_fn.cache_info() if hasattr(get_engine_fn, "cache_info") else None
        )
        if cache_info is None or cache_info.currsize > 0:
            try:
                get_engine_fn().dispose()
            except Exception as exc:
                logger.warning("Error disposing DB engine on shutdown: %s", exc)
            if hasattr(get_engine_fn, "cache_clear"):
                get_engine_fn.cache_clear()

    if hasattr(health, "close_redis_client"):
        try:
            health.close_redis_client()
        except Exception as exc:
            logger.warning("Error closing health Redis client on shutdown: %s", exc)

    if hasattr(platform_session_module, "dispose_platform_engine"):
        try:
            platform_session_module.dispose_platform_engine()
        except Exception as exc:
            logger.warning("Error disposing platform DB engine on shutdown: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    validate_superadmin_startup_settings(settings)
    configure_logging(level=settings.log_level, json_output=settings.log_json)
    yield
    await run_in_threadpool(_dispose_resources)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    settings = settings_override or get_settings()
    validate_superadmin_startup_settings(settings)
    configure_logging(level=settings.log_level, json_output=settings.log_json)

    # F1-05: never publish Swagger/ReDoc/OpenAPI in production (endpoint enumeration).
    is_prod = str(settings.environment).lower() == "production"
    app = FastAPI(
        title=settings.app_name,
        debug=settings.debug,
        lifespan=lifespan,
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
    )

    allowed_origins = get_allowed_origins(settings)

    # Innermost middleware: CSRF origin enforcement on cookie-authenticated mutations
    app.add_middleware(
        CSRFOriginMiddleware,
        settings_getter=(lambda: settings_override) if settings_override is not None else get_settings,
    )

    # Middle middleware: CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Tenant-ID", "X-Request-ID", "X-Requested-With"],
        expose_headers=["X-Request-ID"],
    )

    # Outermost middleware: Request-ID correlation & HTTP security headers
    @app.middleware("http")
    async def request_context_and_security_headers(request: Request, call_next) -> Response:
        req_id = _resolve_request_id(request.headers.get("X-Request-ID"))
        request.state.request_id = req_id
        token = set_request_id(req_id)
        try:
            response: Response = await call_next(request)
        finally:
            reset_request_id(token)

        response.headers["X-Request-ID"] = req_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if not _is_docs_path(request.url.path, settings.api_prefix):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'none'; frame-ancestors 'none'",
            )
        if not settings.debug:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        req_id = (
            getattr(request.state, "request_id", None)
            or get_request_id()
            or _resolve_request_id(request.headers.get("X-Request-ID"))
        )
        logger.error(
            "Unhandled exception during %s %s: %s",
            request.method,
            request.url.path,
            exc,
            exc_info=(type(exc), exc, exc.__traceback__),
            extra={"request_id": req_id},
        )
        headers: dict[str, str] = {
            "X-Request-ID": req_id,
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "strict-origin-when-cross-origin",
        }
        if not _is_docs_path(request.url.path, settings.api_prefix):
            headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        origin = request.headers.get("origin")
        if origin and origin in allowed_origins:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Credentials"] = "true"
            headers["Vary"] = "Origin"
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error", "request_id": req_id},
            headers=headers,
        )

    app.include_router(health.router, prefix=settings.api_prefix)
    app.include_router(v1_router, prefix=settings.api_prefix)
    app.include_router(superadmin_router, prefix=settings.api_prefix)
    return app


app = create_app()
