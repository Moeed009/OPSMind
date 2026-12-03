
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

from composio import Composio

from app.core.config import get_settings

logger = logging.getLogger("opsmind.composio")

PROVIDER_TO_TOOLKIT: dict[str, str] = {
    "gmail": "gmail",
    "google_drive": "googledrive",
    "google_calendar": "googlecalendar",
    "google_sheets": "googlesheets",
    "slack": "slack",
    "hubspot": "hubspot",
    "zoho_books": "zoho_books",
}

_SESSION_CACHE_MAX_SIZE = 512
_SESSION_CACHE_TTL_SECONDS = 1800.0
_SESSION_CACHE: dict[str, tuple[str, float] | str] = {}


def _prune_session_cache(now: float | None = None) -> None:
    ts = time.monotonic() if now is None else now
    expired_keys = [
        k
        for k, v in list(_SESSION_CACHE.items())
        if isinstance(v, tuple) and len(v) == 2 and v[1] <= ts
    ]
    for k in expired_keys:
        _SESSION_CACHE.pop(k, None)
    while len(_SESSION_CACHE) > _SESSION_CACHE_MAX_SIZE:
        oldest_key = next(iter(_SESSION_CACHE), None)
        if oldest_key is None:
            break
        _SESSION_CACHE.pop(oldest_key, None)


def _get_cached_session_id(user_id: str) -> str | None:
    now = time.monotonic()
    entry = _SESSION_CACHE.get(user_id)
    if entry is None:
        return None
    if isinstance(entry, str):
        return entry
    session_id, expires_at = entry
    if expires_at <= now:
        _SESSION_CACHE.pop(user_id, None)
        return None
    # Refresh LRU order
    _SESSION_CACHE.pop(user_id, None)
    _SESSION_CACHE[user_id] = (session_id, expires_at)
    return session_id


def _put_cached_session_id(user_id: str, session_id: str) -> None:
    now = time.monotonic()
    _SESSION_CACHE.pop(user_id, None)
    _SESSION_CACHE[user_id] = (session_id, now + _SESSION_CACHE_TTL_SECONDS)
    _prune_session_cache(now)


def is_composio_configured() -> bool:
    """Checks whether COMPOSIO_API_KEY is present in environment or settings."""
    settings = get_settings()
    key = os.environ.get("COMPOSIO_API_KEY") or settings.composio_api_key
    if key and key.strip() and not os.environ.get("COMPOSIO_API_KEY"):
        os.environ["COMPOSIO_API_KEY"] = key.strip()
    return bool(key and key.strip())


def get_composio_client() -> Composio:
    """Returns a Composio SDK instance reading COMPOSIO_API_KEY from environment."""
    is_composio_configured()
    return Composio()


def get_or_create_session(user_id: str):
    """Creates or resumes a Composio session for the given tenant/user identifier."""
    composio = get_composio_client()
    cached_session_id = _get_cached_session_id(user_id)
    if cached_session_id:
        try:
            return composio.use(cached_session_id)
        except Exception:
            _SESSION_CACHE.pop(user_id, None)
    session = composio.create(user_id=user_id)
    _put_cached_session_id(user_id, session.session_id)
    return session


def toolkit_for_provider(provider: str) -> str:
    return PROVIDER_TO_TOOLKIT.get(provider, provider)


def authorize_provider(user_id: str, provider: str, callback_url: str | None = None) -> dict[str, str]:
    """Initiates Composio managed authorization for a toolkit and returns a Connect Link."""
    toolkit = toolkit_for_provider(provider)
    session = get_or_create_session(user_id)
    conn_req = session.authorize(toolkit, callback_url=callback_url)
    return {
        "session_id": session.session_id,
        "connected_account_id": str(conn_req.id or ""),
        "authorize_url": str(conn_req.redirect_url or ""),
        "toolkit": toolkit,
    }


def get_toolkit_connection_state(user_id: str, provider: str) -> dict[str, Any]:
    """Checks whether a toolkit is active/connected in the user's Composio session."""
    toolkit = toolkit_for_provider(provider)
    session = get_or_create_session(user_id)
    details = session.toolkits(toolkits=[toolkit])
    for item in details.items:
        if item.slug.lower() == toolkit.lower():
            conn = item.connection
            acc = conn.connected_account if conn else None
            return {
                "slug": item.slug,
                "name": item.name,
                "is_active": bool(conn and conn.is_active),
                "connected_account_id": acc.id if acc else None,
                "status": acc.status if acc else None,
            }
    return {
        "slug": toolkit,
        "name": provider,
        "is_active": False,
        "connected_account_id": None,
        "status": None,
    }


def revoke_connected_account(connected_account_id: str) -> bool:
    """Best-effort revoke of a Composio connected account (F3-16). Returns True on success."""
    if not connected_account_id or not is_composio_configured():
        return False
    try:
        get_composio_client().connected_accounts.revoke(connected_account_id)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Composio revoke failed for %s: %s", connected_account_id, type(exc).__name__)
        return False


def search_tools(user_id: str, query: str) -> dict[str, Any]:
    """Discovers tools in the user's Composio session by semantic query."""
    session = get_or_create_session(user_id)
    res = session.search(query=query)
    return res.model_dump(mode="json") if hasattr(res, "model_dump") else {"result": str(res)}


def execute_tool(user_id: str, tool_slug: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Executes a tool within the user's Composio session and returns the structured response."""
    session = get_or_create_session(user_id)
    res = session.execute(tool_slug, arguments=arguments or {})
    dumped = res.model_dump(mode="json") if hasattr(res, "model_dump") else {"raw": str(res)}
    return {
        "session_id": session.session_id,
        "tool_slug": tool_slug,
        "result_type": getattr(res, "result_type", dumped.get("result_type")),
        "response": dumped,
    }


def _extract_tool_data(res: dict[str, Any]) -> dict[str, Any] | None:
    """Return data dict from a Composio tool response, or None if the execution reported failure."""
    if not isinstance(res, dict):
        return None
    resp = res.get("response") if isinstance(res.get("response"), dict) else {}
    data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
    if (
        str(res.get("result_type") or "").lower() == "failed"
        or res.get("error")
        or resp.get("error")
        or resp.get("successful") is False
        or data.get("successful") is False
    ):
        logger.warning("Composio tool %s returned failure: %s", res.get("tool_slug"), resp.get("error") or res.get("error"))
        return None
    return data


def fetch_provider_events(user_id: str, provider: str) -> list[dict[str, Any]]:
    """Fetches recent inbound events for a provider via the user's Composio session.

    Providers without inbound event polling (google_calendar, google_sheets, slack,
    hubspot, zoho_books) cleanly return `[]` so the connection remains CONNECTED.
    """
    if provider == "gmail":
        res = execute_tool(
            user_id=user_id,
            tool_slug="GMAIL_FETCH_EMAILS",
            arguments={"max_results": 10},
        )
        data = _extract_tool_data(res)
        if data is None:
            return []
        messages = data.get("messages") or []
        events: list[dict[str, Any]] = []
        for idx, msg in enumerate(messages):
            if not isinstance(msg, dict):
                continue
            ext_id = str(msg.get("messageId") or msg.get("id") or f"gmail_{idx}")
            body_text = msg.get("messageText") or msg.get("snippet") or ""
            events.append(
                {
                    "external_id": ext_id,
                    "event_type": "email.received",
                    "payload": {
                        "subject": msg.get("subject") or "Inbound Email",
                        "body": body_text,
                        "message": body_text,
                        "from_email": msg.get("sender") or msg.get("from"),
                        "thread_id": msg.get("threadId"),
                    },
                }
            )
        return events
    if provider == "google_drive":
        res = execute_tool(
            user_id=user_id,
            tool_slug="GOOGLEDRIVE_FIND_FILE",
            arguments={"page_size": 10},
        )
        data = _extract_tool_data(res)
        if data is None:
            return []
        files = data.get("files") or []
        return [
            {
                "external_id": str(f.get("id") or f"drive_{i}"),
                "event_type": "drive.file_created",
                "payload": {
                    "subject": f.get("name") or "Drive Document",
                    "message": f"Uploaded file: {f.get('name', 'Document')} ({f.get('mimeType', '')})",
                },
            }
            for i, f in enumerate(files)
            if isinstance(f, dict)
        ]
    if provider in ("google_calendar", "google_sheets", "slack", "hubspot", "zoho_books"):
        return []
    return []


def _extract_gmail_email_from_tool_res(res: Any) -> str | None:
    resp = res.get("response") if isinstance(res, dict) else {}
    data = resp.get("data") if isinstance(resp, dict) else {}
    if isinstance(data, dict):
        email = (
            data.get("emailAddress")
            or data.get("email")
            or (data.get("response_data") or {}).get("emailAddress")
            or ""
        )
        email_str = str(email).strip()
        if "@" in email_str:
            return email_str
    return None


def resolve_gmail_address(user_id: str) -> str | None:
    """Resolve the connected Gmail email address for a Composio user/department scope."""
    has_running_loop = False
    try:
        asyncio.get_running_loop()
        has_running_loop = True
    except RuntimeError:
        pass

    for attempt in range(2):
        try:
            res = execute_tool(
                user_id=user_id,
                tool_slug="GMAIL_GET_PROFILE",
                arguments={"user_id": "me"},
            )
            email_str = _extract_gmail_email_from_tool_res(res)
            if email_str:
                return email_str
        except Exception as exc:
            logger.warning("Could not resolve Gmail address for %s (attempt %d): %s", user_id, attempt + 1, exc)
        if attempt == 0 and not has_running_loop:
            time.sleep(1.0)
    return None


async def resolve_gmail_address_async(user_id: str) -> str | None:
    """Async variant of `resolve_gmail_address` using threadpool + `asyncio.sleep`."""
    for attempt in range(2):
        try:
            res = await asyncio.to_thread(
                execute_tool,
                user_id,
                "GMAIL_GET_PROFILE",
                {"user_id": "me"},
            )
            email_str = _extract_gmail_email_from_tool_res(res)
            if email_str:
                return email_str
        except Exception as exc:
            logger.warning("Could not resolve Gmail address for %s (attempt %d): %s", user_id, attempt + 1, exc)
        if attempt == 0:
            await asyncio.sleep(1.0)
    return None


