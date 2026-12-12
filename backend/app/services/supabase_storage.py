from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path

import httpx

from app.core.config import get_settings

logger = logging.getLogger("opsmind.services.supabase_storage")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

_default_storage_http_client: httpx.Client | None = None


def set_default_storage_http_client(client: httpx.Client | None) -> None:
    global _default_storage_http_client
    _default_storage_http_client = client


class StorageUploadError(RuntimeError):
    pass


def _sanitize_filename(filename: str, fallback: str = "document.txt") -> str:
    raw_name = Path(filename or fallback).name.strip() or fallback
    cleaned = _SAFE_FILENAME_RE.sub("_", raw_name).strip("._")
    return (cleaned or fallback)[:120]


def build_knowledge_storage_path(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID | None,
    document_id: uuid.UUID,
    content_hash: str,
    filename: str,
) -> str:
    safe_name = _sanitize_filename(filename, fallback="document.txt")
    dept_segment = str(department_id) if department_id is not None else "company_shared"
    return f"{tenant_id}/{dept_segment}/{document_id}/{content_hash[:16]}_{safe_name}"


def upload_knowledge_doc_to_supabase_storage(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID | None,
    document_id: uuid.UUID,
    content_hash: str,
    filename: str,
    mime_type: str,
    data: bytes,
    http_client: httpx.Client | None = None,
) -> str:
    settings = get_settings()
    base_url = (settings.supabase_url or "").rstrip("/")
    service_key = (settings.supabase_service_role_key or "").strip()
    bucket = (settings.supabase_knowledge_bucket or "knowledge-docs").strip()

    if not base_url or not service_key:
        raise StorageUploadError(
            "Supabase Storage credentials (SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY) are not configured."
        )

    object_path = build_knowledge_storage_path(
        tenant_id=tenant_id,
        department_id=department_id,
        document_id=document_id,
        content_hash=content_hash,
        filename=filename,
    )
    url = f"{base_url}/storage/v1/object/{bucket}/{object_path}"
    headers = {
        "Authorization": f"Bearer {service_key}",
        "apikey": service_key,
        "Content-Type": mime_type or "application/octet-stream",
        "x-upsert": "true",
    }

    resolved_client = http_client if http_client is not None else _default_storage_http_client
    try:
        if resolved_client is not None:
            resp = resolved_client.post(url, content=data, headers=headers, timeout=30.0)
        else:
            with httpx.Client(timeout=30.0) as client:
                resp = client.post(url, content=data, headers=headers)
    except httpx.HTTPError as exc:
        raise StorageUploadError(f"Supabase Storage transport error: {type(exc).__name__}") from exc

    if resp.status_code >= 400:
        raise StorageUploadError(f"Supabase Storage upload rejected ({resp.status_code}).")

    return object_path


def delete_knowledge_doc_from_supabase_storage(
    *,
    storage_path: str,
    http_client: httpx.Client | None = None,
) -> bool:
    cleaned_path = (storage_path or "").strip().lstrip("/")
    if not cleaned_path:
        return False

    settings = get_settings()
    base_url = (settings.supabase_url or "").rstrip("/")
    service_key = (settings.supabase_service_role_key or "").strip()
    bucket = (settings.supabase_knowledge_bucket or "knowledge-docs").strip()
    if not base_url or not service_key:
        return False

    url = f"{base_url}/storage/v1/object/{bucket}/{cleaned_path}"
    headers = {
        "Authorization": f"Bearer {service_key}",
        "apikey": service_key,
    }
    resolved_client = http_client if http_client is not None else _default_storage_http_client
    try:
        if resolved_client is not None:
            resp = resolved_client.delete(url, headers=headers, timeout=15.0)
        else:
            with httpx.Client(timeout=15.0) as client:
                resp = client.delete(url, headers=headers)
        return resp.status_code < 400
    except Exception as exc:
        logger.warning("Best-effort Supabase Storage delete failed for %s: %s", cleaned_path, type(exc).__name__)
        return False


def delete_storage_batch(
    paths: list[str], *, http_client: httpx.Client | None = None
) -> str | None:
    settings = get_settings()
    base_url = (settings.supabase_url or "").rstrip("/")
    key = (settings.supabase_service_role_key or "").strip()
    bucket = (settings.supabase_knowledge_bucket or "knowledge-docs").strip()
    if not base_url or not key:
        return "not_configured"
    url = f"{base_url}/storage/v1/object/{bucket}"
    headers = {"Authorization": f"Bearer {key}", "apikey": key, "Content-Type": "application/json"}
    client = http_client if http_client is not None else _default_storage_http_client
    try:
        if client is not None:
            resp = client.request("DELETE", url, json={"prefixes": paths}, headers=headers)
        else:
            with httpx.Client(timeout=15.0) as own:
                resp = own.request("DELETE", url, json={"prefixes": paths}, headers=headers)
    except httpx.TimeoutException:
        return "timeout"
    except httpx.HTTPError as exc:
        logger.warning("Storage cleanup transport error: %s", type(exc).__name__)
        return "transport_error"
    return None if resp.status_code < 400 else f"http_{resp.status_code}"


def build_social_video_storage_path(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    video_id: uuid.UUID,
) -> str:
    return f"social-videos/{tenant_id}/{department_id}/{video_id}.mp4"


def upload_social_video_file(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    video_id: uuid.UUID,
    file_path: Path,
    http_client: httpx.Client | None = None,
) -> str:
    """Stream an MP4 from a temp file to private Supabase Storage and return its UUID-based object path."""
    settings = get_settings()
    base_url = (settings.supabase_url or "").rstrip("/")
    service_key = (settings.supabase_service_role_key or "").strip()
    bucket = (settings.supabase_knowledge_bucket or "knowledge-docs").strip()
    if not base_url or not service_key:
        raise StorageUploadError(
            "Supabase Storage credentials (SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY) are not configured."
        )

    object_path = build_social_video_storage_path(
        tenant_id=tenant_id,
        department_id=department_id,
        video_id=video_id,
    )
    upload_url = f"{base_url}/storage/v1/object/{bucket}/{object_path}"
    headers = {
        "Authorization": f"Bearer {service_key}",
        "apikey": service_key,
        "Content-Type": "video/mp4",
        "x-upsert": "true",
    }

    def _file_chunks():
        with file_path.open("rb") as fh:
            while chunk := fh.read(1024 * 1024):
                yield chunk

    resolved_client = http_client if http_client is not None else _default_storage_http_client
    try:
        if resolved_client is not None:
            resp = resolved_client.post(upload_url, content=_file_chunks(), headers=headers, timeout=120.0)
        else:
            with httpx.Client(timeout=120.0) as client:
                resp = client.post(upload_url, content=_file_chunks(), headers=headers)
    except Exception as exc:
        raise StorageUploadError(f"Video upload transport error: {type(exc).__name__}") from exc

    if resp.status_code >= 400:
        raise StorageUploadError(f"Video upload failed (HTTP {resp.status_code}).")
    return object_path


def create_signed_storage_url(
    object_path: str,
    *,
    expires_in: int | None = None,
    http_client: httpx.Client | None = None,
) -> str:
    """Generate a short-lived signed HTTPS URL on demand. Never store or log the returned URL."""
    settings = get_settings()
    base_url = (settings.supabase_url or "").rstrip("/")
    service_key = (settings.supabase_service_role_key or "").strip()
    bucket = (settings.supabase_knowledge_bucket or "knowledge-docs").strip()
    if not base_url or not service_key:
        raise StorageUploadError(
            "Supabase Storage credentials (SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY) are not configured."
        )
    ttl = int(expires_in if expires_in is not None else settings.social_video_signed_url_ttl_seconds)
    cleaned = object_path.strip().lstrip("/")
    if not cleaned:
        raise StorageUploadError("Storage object path is required.")

    sign_url = f"{base_url}/storage/v1/object/sign/{bucket}/{cleaned}"
    headers = {
        "Authorization": f"Bearer {service_key}",
        "apikey": service_key,
        "Content-Type": "application/json",
    }
    resolved_client = http_client if http_client is not None else _default_storage_http_client
    try:
        if resolved_client is not None:
            resp = resolved_client.post(sign_url, json={"expiresIn": ttl}, headers=headers, timeout=15.0)
        else:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(sign_url, json={"expiresIn": ttl}, headers=headers)
    except Exception as exc:
        raise StorageUploadError(f"Signed URL transport error: {type(exc).__name__}") from exc

    if resp.status_code >= 400:
        raise StorageUploadError(f"Could not sign storage URL (HTTP {resp.status_code}).")

    body = resp.json() if resp.content else {}
    signed = str(body.get("signedURL") or body.get("signedUrl") or "").strip()
    if not signed:
        raise StorageUploadError("Supabase Storage did not return a signed URL.")
    if signed.startswith("http://") or signed.startswith("https://"):
        return signed
    if signed.startswith("/storage/v1/"):
        return f"{base_url}{signed}"
    return f"{base_url}/storage/v1/{signed.lstrip('/')}"


def delete_social_video_object(
    storage_path: str | None,
    *,
    http_client: httpx.Client | None = None,
) -> bool:
    return delete_knowledge_doc_from_supabase_storage(
        storage_path=storage_path,
        http_client=http_client,
    )


def upload_social_video_and_get_url(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID | None,
    filename: str,
    data: bytes,
    expires_in: int = 3600,
    http_client: httpx.Client | None = None,
) -> str:
    """Upload a generated social MP4 to Supabase Storage and return a signed HTTPS download URL."""
    settings = get_settings()
    base_url = (settings.supabase_url or "").rstrip("/")
    service_key = (settings.supabase_service_role_key or "").strip()
    bucket = (settings.supabase_knowledge_bucket or "knowledge-docs").strip()

    if not base_url or not service_key:
        raise StorageUploadError(
            "Supabase Storage credentials (SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY) are not configured."
        )

    safe_name = _sanitize_filename(filename, fallback="social_reel.mp4")
    dept_segment = str(department_id) if department_id is not None else "company"
    object_path = f"social-videos/{tenant_id}/{dept_segment}/{uuid.uuid4().hex}_{safe_name}"

    upload_url = f"{base_url}/storage/v1/object/{bucket}/{object_path}"
    sign_url = f"{base_url}/storage/v1/object/sign/{bucket}/{object_path}"
    auth_headers = {
        "Authorization": f"Bearer {service_key}",
        "apikey": service_key,
    }
    upload_headers = {**auth_headers, "Content-Type": "video/mp4", "x-upsert": "true"}

    resolved_client = http_client if http_client is not None else _default_storage_http_client
    try:
        if resolved_client is not None:
            up_resp = resolved_client.post(upload_url, content=data, headers=upload_headers, timeout=60.0)
            if up_resp.status_code >= 400:
                raise StorageUploadError(f"Video upload failed (HTTP {up_resp.status_code}).")
            sign_resp = resolved_client.post(
                sign_url,
                json={"expiresIn": expires_in},
                headers={**auth_headers, "Content-Type": "application/json"},
                timeout=15.0,
            )
        else:
            with httpx.Client(timeout=60.0) as client:
                up_resp = client.post(upload_url, content=data, headers=upload_headers)
                if up_resp.status_code >= 400:
                    raise StorageUploadError(f"Video upload failed (HTTP {up_resp.status_code}).")
                sign_resp = client.post(
                    sign_url,
                    json={"expiresIn": expires_in},
                    headers={**auth_headers, "Content-Type": "application/json"},
                    timeout=15.0,
                )
    except StorageUploadError:
        raise
    except Exception as exc:
        raise StorageUploadError(f"Video upload transport error: {type(exc).__name__}") from exc

    if sign_resp.status_code >= 400:
        raise StorageUploadError(f"Could not sign video URL (HTTP {sign_resp.status_code}).")

    body = sign_resp.json() if sign_resp.content else {}
    signed = str(body.get("signedURL") or body.get("signedUrl") or "").strip()
    if not signed:
        raise StorageUploadError("Supabase Storage did not return a signed video URL.")
    if signed.startswith("http://") or signed.startswith("https://"):
        return signed
    if signed.startswith("/storage/v1/"):
        return f"{base_url}{signed}"
    return f"{base_url}/storage/v1/{signed.lstrip('/')}"
