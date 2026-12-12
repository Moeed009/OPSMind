from __future__ import annotations

import asyncio
import base64
import io
import logging
import os
import time
from pathlib import Path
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
    "linkedin": "linkedin",
    "facebook": "facebook",
    "instagram": "instagram",
}

_SESSION_CACHE_MAX_SIZE = 512
_SESSION_CACHE_TTL_SECONDS = 1800.0
_SESSION_CACHE: dict[str, tuple[str, float] | str] = {}

SUPPORTED_ATTACHMENT_EXTENSIONS: frozenset[str] = frozenset({".pdf", ".docx", ".txt", ".md"})
MAX_GMAIL_ATTACHMENT_BYTES = 5 * 1024 * 1024
MAX_GMAIL_ATTACHMENTS_PER_EMAIL = 3
MAX_ATTACHMENT_TEXT_CHARS = 8_000


def _decode_base64_bytes(raw_b64: str) -> bytes:
    cleaned = raw_b64.strip()
    padded = cleaned + "=" * (-len(cleaned) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception:
        return base64.b64decode(padded.encode("ascii"))


def extract_attachment_text_from_bytes(filename: str, raw_bytes: bytes) -> str:
    """Extract clean UTF-8 text from PDF, DOCX, TXT, or MD attachment bytes."""
    ext = Path(filename or "").suffix.lower()
    if ext not in SUPPORTED_ATTACHMENT_EXTENSIONS or not raw_bytes:
        return ""
    if len(raw_bytes) > MAX_GMAIL_ATTACHMENT_BYTES:
        logger.warning("Skipping Gmail attachment '%s': exceeds 5 MB limit.", filename)
        return ""
    try:
        if ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw_bytes))
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
            extracted = "\n\n".join(p for p in pages if p)
        elif ext == ".docx":
            from docx import Document as DocxDocument

            docx_obj = DocxDocument(io.BytesIO(raw_bytes))
            paras = [p.text.strip() for p in docx_obj.paragraphs if p.text and p.text.strip()]
            for table in docx_obj.tables:
                for row in table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
                    if cells:
                        paras.append(" | ".join(cells))
            extracted = "\n\n".join(paras)
        else:
            extracted = raw_bytes.decode("utf-8", errors="replace")
    except Exception as exc:
        logger.warning("Could not parse Gmail attachment '%s': %s", filename, exc)
        return ""

    cleaned = extracted.replace("\x00", "").strip()
    return cleaned[:MAX_ATTACHMENT_TEXT_CHARS]


def _collect_gmail_attachment_refs(msg: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect supported attachment metadata from Composio Gmail message shapes."""
    refs: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def _add(item: dict[str, Any]) -> None:
        filename = str(
            item.get("filename") or item.get("fileName") or item.get("name") or ""
        ).strip()
        if not filename or Path(filename).suffix.lower() not in SUPPORTED_ATTACHMENT_EXTENSIONS:
            return
        body = item.get("body") if isinstance(item.get("body"), dict) else {}
        att_id = str(
            item.get("attachmentId")
            or item.get("attachment_id")
            or body.get("attachmentId")
            or item.get("id")
            or ""
        ).strip()
        inline_data = item.get("data") or body.get("data")
        file_path = item.get("file") or item.get("path") or item.get("file_path")
        key = (filename.lower(), att_id)
        if key in seen:
            return
        seen.add(key)
        refs.append(
            {
                "filename": filename,
                "mime_type": str(item.get("mimeType") or item.get("mime_type") or ""),
                "attachment_id": att_id,
                "data": inline_data if isinstance(inline_data, str) else None,
                "file_path": str(file_path) if isinstance(file_path, str) else None,
            }
        )

    for list_key in ("attachmentList", "attachments"):
        raw_list = msg.get(list_key)
        if isinstance(raw_list, list):
            for entry in raw_list:
                if isinstance(entry, dict):
                    _add(entry)

    payload = msg.get("payload")
    if isinstance(payload, dict):
        stack: list[dict[str, Any]] = [payload]
        while stack:
            part = stack.pop()
            subparts = part.get("parts")
            if isinstance(subparts, list):
                stack.extend(p for p in subparts if isinstance(p, dict))
            _add(part)

    return refs[:MAX_GMAIL_ATTACHMENTS_PER_EMAIL]


def _fetch_gmail_attachment_bytes(
    user_id: str,
    message_id: str,
    ref: dict[str, Any],
) -> bytes | None:
    if ref.get("data"):
        try:
            return _decode_base64_bytes(ref["data"])
        except Exception as exc:
            logger.warning("Failed decoding inline attachment '%s': %s", ref["filename"], exc)

    file_path = ref.get("file_path")
    if file_path and os.path.isfile(file_path):
        try:
            return Path(file_path).read_bytes()
        except Exception as exc:
            logger.warning("Failed reading local attachment '%s': %s", file_path, exc)

    att_id = ref.get("attachment_id")
    if not att_id or not message_id:
        return None

    try:
        res = execute_tool(
            user_id=user_id,
            tool_slug="GMAIL_GET_ATTACHMENT",
            arguments={
                "message_id": message_id,
                "attachment_id": att_id,
                "file_name": ref["filename"],
                "user_id": "me",
            },
        )
    except Exception as exc:
        logger.warning("GMAIL_GET_ATTACHMENT failed for '%s': %s", ref["filename"], exc)
        return None

    data = _extract_tool_data(res)
    if not isinstance(data, dict):
        return None

    # Composio may return a local file path, base64 data, or nested response_data.
    nested = data.get("response_data") if isinstance(data.get("response_data"), dict) else {}
    for candidate_path in (
        data.get("file"),
        data.get("file_path"),
        data.get("path"),
        nested.get("file"),
    ):
        if isinstance(candidate_path, str) and os.path.isfile(candidate_path):
            try:
                return Path(candidate_path).read_bytes()
            except Exception:
                pass

    b64_payload = data.get("data") or nested.get("data")
    if isinstance(b64_payload, str) and b64_payload.strip():
        try:
            return _decode_base64_bytes(b64_payload)
        except Exception as exc:
            logger.warning("Failed decoding fetched attachment '%s': %s", ref["filename"], exc)
    return None


def _extract_gmail_message_attachments(
    user_id: str,
    message_id: str,
    msg: dict[str, Any],
) -> list[dict[str, Any]]:
    refs = _collect_gmail_attachment_refs(msg)
    if not refs:
        return []
    extracted: list[dict[str, Any]] = []
    for ref in refs:
        raw_bytes = _fetch_gmail_attachment_bytes(user_id, message_id, ref)
        if not raw_bytes:
            continue
        text = extract_attachment_text_from_bytes(ref["filename"], raw_bytes)
        if not text:
            continue
        extracted.append(
            {
                "filename": ref["filename"],
                "mime_type": ref["mime_type"] or "application/octet-stream",
                "text": text,
                "char_count": len(text),
            }
        )
    return extracted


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
    _SESSION_CACHE.pop(user_id, None)
    _SESSION_CACHE[user_id] = (session_id, expires_at)
    return session_id


def _put_cached_session_id(user_id: str, session_id: str) -> None:
    now = time.monotonic()
    _SESSION_CACHE.pop(user_id, None)
    _SESSION_CACHE[user_id] = (session_id, now + _SESSION_CACHE_TTL_SECONDS)
    _prune_session_cache(now)


def is_composio_configured() -> bool:
    settings = get_settings()
    key = os.environ.get("COMPOSIO_API_KEY") or settings.composio_api_key
    if key and key.strip() and not os.environ.get("COMPOSIO_API_KEY"):
        os.environ["COMPOSIO_API_KEY"] = key.strip()
    return bool(key and key.strip())


def get_composio_client() -> Composio:
    is_composio_configured()
    return Composio()


def get_or_create_session(user_id: str):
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
    if not connected_account_id or not is_composio_configured():
        return False
    try:
        get_composio_client().connected_accounts.revoke(connected_account_id)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Composio revoke failed for %s: %s", connected_account_id, type(exc).__name__)
        return False


def execute_tool(user_id: str, tool_slug: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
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
    if provider == "gmail":
        res = execute_tool(
            user_id=user_id,
            tool_slug="GMAIL_FETCH_EMAILS",
            arguments={"max_results": 10, "include_payload": True},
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
            body_text = str(msg.get("messageText") or msg.get("snippet") or "")
            attachments = _extract_gmail_message_attachments(user_id, ext_id, msg)
            attachment_blocks = [
                f"--- Attachment: {att['filename']} ---\n{att['text']}"
                for att in attachments
            ]
            attachment_text = "\n\n".join(attachment_blocks)
            combined_body = (
                f"{body_text}\n\n{attachment_text}".strip()
                if attachment_text
                else body_text
            )
            payload_dict: dict[str, Any] = {
                "subject": msg.get("subject") or "Inbound Email",
                "body": combined_body,
                "message": combined_body,
                "from_email": msg.get("sender") or msg.get("from"),
                "thread_id": msg.get("threadId"),
            }
            if attachments:
                payload_dict["attachments"] = attachments
                payload_dict["attachment_text"] = attachment_text
            events.append(
                {
                    "external_id": ext_id,
                    "event_type": "email.received",
                    "payload": payload_dict,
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
    if provider in (
        "google_calendar",
        "google_sheets",
        "slack",
        "hubspot",
        "zoho_books",
        "linkedin",
        "facebook",
        "instagram",
    ):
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


