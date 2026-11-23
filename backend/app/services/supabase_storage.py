"""Supabase Storage client for private HR CV and Knowledge Hub document binary persistence."""
from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path

import httpx

from app.core.config import get_settings

logger = logging.getLogger("opsmind.services.supabase_storage")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

# Module-level hook allowing tests to inject a custom/mocked httpx.Client
_default_storage_http_client: httpx.Client | None = None


def set_default_storage_http_client(client: httpx.Client | None) -> None:
    """Configure an optional default `httpx.Client` for Supabase Storage tests."""
    global _default_storage_http_client
    _default_storage_http_client = client


class StorageUploadError(RuntimeError):
    """Raised when uploading a binary to Supabase Storage fails."""


def _sanitize_filename(filename: str, fallback: str = "document.txt") -> str:
    raw_name = Path(filename or fallback).name.strip() or fallback
    cleaned = _SAFE_FILENAME_RE.sub("_", raw_name).strip("._")
    return (cleaned or fallback)[:120]


def build_cv_storage_path(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    candidate_id: uuid.UUID,
    content_hash: str,
    filename: str,
) -> str:
    safe_name = Path(filename or "cv.pdf").name.replace(" ", "_")
    return f"{tenant_id}/{department_id}/{candidate_id}/{content_hash}_{safe_name}"


def build_knowledge_storage_path(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID | None,
    document_id: uuid.UUID,
    content_hash: str,
    filename: str,
) -> str:
    """Build a tenant- and department-scoped object path inside the `knowledge-docs` bucket."""
    safe_name = _sanitize_filename(filename, fallback="document.txt")
    dept_segment = str(department_id) if department_id is not None else "company_shared"
    return f"{tenant_id}/{dept_segment}/{document_id}/{content_hash[:16]}_{safe_name}"


def upload_cv_to_supabase_storage(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    candidate_id: uuid.UUID,
    content_hash: str,
    filename: str,
    mime_type: str,
    data: bytes,
    http_client: httpx.Client | None = None,
) -> str:
    """Upload a validated CV binary to the private Supabase Storage bucket and return its path."""
    settings = get_settings()
    base_url = (settings.supabase_url or "").rstrip("/")
    service_key = (settings.supabase_service_role_key or "").strip()
    bucket = (settings.supabase_cv_bucket or "hr-cvs").strip()

    if not base_url or not service_key:
        raise StorageUploadError("Supabase Storage credentials are not configured.")

    object_path = build_cv_storage_path(
        tenant_id=tenant_id,
        department_id=department_id,
        candidate_id=candidate_id,
        content_hash=content_hash,
        filename=filename,
    )
    url = f"{base_url}/storage/v1/object/{bucket}/{object_path}"
    headers = {
        "Authorization": f"Bearer {service_key}",
        "apikey": service_key,
        "Content-Type": mime_type,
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
    """Upload a Knowledge Hub document binary to the `knowledge-docs` Supabase Storage bucket and return its object path."""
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
    """Best-effort delete of a Knowledge Hub object from the `knowledge-docs` bucket."""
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
