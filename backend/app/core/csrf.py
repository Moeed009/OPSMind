from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlsplit

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import Settings, get_settings

CSRF_SAFE_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
CSRF_EXEMPT_PATHS: frozenset[str] = frozenset(
    {
        "/billing/webhook",
        "/api/v1/billing/webhook",
        "/connections/oauth/callback",
    }
)
DEV_LOCALHOST_ORIGINS: tuple[str, ...] = (
    "https://localhost:5173",
    "https://127.0.0.1:5173",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)


def get_allowed_origins(settings: Settings) -> list[str]:
    origins: set[str] = set()
    if settings.frontend_url and settings.frontend_url.strip():
        origins.add(settings.frontend_url.strip().rstrip("/"))
    if settings.environment.lower() != "production":
        origins.update(DEV_LOCALHOST_ORIGINS)
    return sorted(origins)


def _extract_origin(header_value: str) -> str | None:
    cleaned = header_value.strip()
    if not cleaned or cleaned.lower() == "null":
        return None
    parsed = urlsplit(cleaned)
    if not parsed.scheme or not parsed.netloc:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def _is_exempt_path(path: str, api_prefix: str = "") -> bool:
    normalized = path.rstrip("/") or "/"
    if normalized in CSRF_EXEMPT_PATHS:
        return True
    if api_prefix:
        prefix = api_prefix.rstrip("/")
        if normalized.startswith(prefix):
            stripped = normalized[len(prefix) :] or "/"
            if stripped in CSRF_EXEMPT_PATHS:
                return True
    return False


class CSRFOriginMiddleware(BaseHTTPMiddleware):
    """Enforces Origin/Referer validation on state-changing cookie-authenticated requests."""

    def __init__(self, app, settings_getter: Callable[[], Settings] = get_settings) -> None:
        super().__init__(app)
        self._get_settings = settings_getter

    async def dispatch(self, request: Request, call_next) -> Response:
        if request.method.upper() in CSRF_SAFE_METHODS:
            return await call_next(request)

        settings = self._get_settings()
        if _is_exempt_path(request.url.path, settings.api_prefix):
            return await call_next(request)

        has_auth_cookie = bool(
            request.cookies.get(settings.auth_access_cookie_name)
            or request.cookies.get(settings.auth_refresh_cookie_name)
            or request.cookies.get(settings.superadmin_access_cookie_name)
            or request.cookies.get(settings.superadmin_refresh_cookie_name)
        )
        if not has_auth_cookie:
            return await call_next(request)

        origin_hdr = request.headers.get("origin")
        referer_hdr = request.headers.get("referer")

        # F1-13: with neither Origin nor Referer we cannot prove the request is same-site. Require
        # a custom header that a cross-site form/page cannot send without a CORS preflight
        # (the SPA always sends it; browsers also always send Origin on fetch POSTs).
        if origin_hdr is None and referer_hdr is None:
            if request.headers.get("x-requested-with"):
                return await call_next(request)
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "CSRF check failed: Origin or X-Requested-With header required"},
            )

        candidate_raw = origin_hdr if origin_hdr is not None else (referer_hdr or "")
        candidate_origin = _extract_origin(candidate_raw)
        allowed = {o.lower() for o in get_allowed_origins(settings)}

        if candidate_origin is None or candidate_origin not in allowed:
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "CSRF origin check failed"},
            )

        return await call_next(request)
