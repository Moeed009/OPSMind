from __future__ import annotations

import logging
import tempfile
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.api.deps import TenantCtx
from app.core.config import get_settings
from app.db.enums import DepartmentType, Role, SocialVideoStatus
from app.db.models.audit_log import AuditLog
from app.db.models.department import Department
from app.db.models.social_video import SocialVideo
from app.services.billing import enforce_plan_limit
from app.services.department_workflows import _require_dept_role
from app.services.social_video_validator import (
    probe_mp4_with_ffmpeg,
    sanitize_video_filename,
    stream_upload_to_tempfile,
    validate_social_video,
)
from app.services.supabase_storage import (
    StorageUploadError,
    create_signed_storage_url,
    delete_social_video_object,
    upload_social_video_file,
)

logger = logging.getLogger("opsmind.api.social_videos")

router = APIRouter(prefix="/departments/{department_id}/social-videos", tags=["social-videos"])

_WRITE_ROLES = {Role.OWNER, Role.ADMIN, Role.BUILDER}
_READ_ROLES = {Role.OWNER, Role.ADMIN, Role.BUILDER, Role.REVIEWER, Role.VIEWER}


class SocialVideoOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    department_id: uuid.UUID
    filename: str
    mime_type: str
    size_bytes: int
    duration_seconds: float
    width: int
    height: int
    video_codec: str
    audio_codec: str | None = None
    aspect_ratio_warning: str | None = None
    platform_warnings: dict[str, str] = Field(default_factory=dict)
    platform_validation: dict[str, Any] = Field(default_factory=dict)
    status: str
    is_published: bool
    published_platforms: dict[str, Any] = Field(default_factory=dict)
    last_published_at: datetime | None = None
    created_at: datetime


class SocialVideoPreviewUrlOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    expires_in: int


def _to_out(video: SocialVideo) -> SocialVideoOut:
    pub = video.published_platforms if isinstance(video.published_platforms, dict) else {}
    warns = video.platform_warnings if isinstance(video.platform_warnings, dict) else {}
    p_val = video.platform_validation if isinstance(video.platform_validation, dict) else {}
    return SocialVideoOut(
        id=video.id,
        department_id=video.department_id,
        filename=video.filename,
        mime_type=video.mime_type,
        size_bytes=int(video.size_bytes),
        duration_seconds=float(video.duration_seconds),
        width=int(video.width),
        height=int(video.height),
        video_codec=video.video_codec,
        audio_codec=video.audio_codec,
        aspect_ratio_warning=video.aspect_ratio_warning,
        platform_warnings={str(k): str(v) for k, v in warns.items()},
        platform_validation=p_val,
        status=video.status.value if hasattr(video.status, "value") else str(video.status),
        is_published=bool(pub),
        published_platforms=pub,
        last_published_at=video.last_published_at,
        created_at=video.created_at,
    )


def _require_marketing_department(tc: TenantCtx, department_id: uuid.UUID) -> Department:
    dept = tc.db.scalar(
        select(Department).where(
            Department.tenant_id == tc.tenant_id,
            Department.id == department_id,
        )
    )
    if dept is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Department not found.")
    if dept.department_type != DepartmentType.MARKETING:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Social video uploads are only available in the Social Marketing department.",
        )
    return dept


@router.get("", response_model=list[SocialVideoOut])
def list_social_videos(department_id: uuid.UUID, tc: TenantCtx) -> list[SocialVideoOut]:
    _require_dept_role(
        tc.db,
        tenant_id=tc.tenant_id,
        user_id=tc.user.id,
        tenant_role=tc.role,
        department_id=department_id,
        allowed_roles=_READ_ROLES,
    )
    _require_marketing_department(tc, department_id)
    rows = tc.db.scalars(
        select(SocialVideo)
        .where(
            SocialVideo.tenant_id == tc.tenant_id,
            SocialVideo.department_id == department_id,
            SocialVideo.status != SocialVideoStatus.DELETED,
        )
        .order_by(SocialVideo.created_at.desc())
    ).all()
    return [_to_out(v) for v in rows]


@router.post("", response_model=SocialVideoOut, status_code=status.HTTP_201_CREATED)
async def upload_social_video(
    department_id: uuid.UUID,
    tc: TenantCtx,
    file: Annotated[UploadFile, File(...)],
) -> SocialVideoOut:
    _require_dept_role(
        tc.db,
        tenant_id=tc.tenant_id,
        user_id=tc.user.id,
        tenant_role=tc.role,
        department_id=department_id,
        allowed_roles=_WRITE_ROLES,
        require_active_dept=True,
    )
    _require_marketing_department(tc, department_id)
    enforce_plan_limit(tc.db, tc.tenant_id, "social_videos")

    settings = get_settings()
    max_bytes = max(1, int(settings.social_video_max_size_mb)) * 1024 * 1024
    safe_filename = sanitize_video_filename(file.filename)
    video_id = uuid.uuid4()

    with tempfile.TemporaryDirectory(prefix="coreflow_vid_") as tmp_dir:
        tmp_path = Path(tmp_dir) / f"{video_id}.mp4"
        size_bytes, content_hash = await run_in_threadpool(
            stream_upload_to_tempfile, file.file, tmp_path, max_bytes=max_bytes
        )

        dup = tc.db.scalar(
            select(SocialVideo.id).where(
                SocialVideo.tenant_id == tc.tenant_id,
                SocialVideo.department_id == department_id,
                SocialVideo.content_hash == content_hash,
                SocialVideo.status != SocialVideoStatus.DELETED,
            )
        )
        if dup is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This exact video has already been uploaded to this department.",
            )

        probe = await run_in_threadpool(probe_mp4_with_ffmpeg, tmp_path)
        validation = validate_social_video(probe, size_bytes, settings)

        try:
            storage_path = await run_in_threadpool(
                upload_social_video_file,
                tenant_id=tc.tenant_id,
                department_id=department_id,
                video_id=video_id,
                file_path=tmp_path,
            )
        except StorageUploadError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc

    video = SocialVideo(
        id=video_id,
        tenant_id=tc.tenant_id,
        department_id=department_id,
        filename=safe_filename,
        storage_path=storage_path,
        mime_type="video/mp4",
        size_bytes=size_bytes,
        content_hash=content_hash,
        duration_seconds=Decimal(f"{validation.probe.duration_seconds:.2f}"),
        width=validation.probe.width,
        height=validation.probe.height,
        video_codec=validation.probe.video_codec,
        audio_codec=validation.probe.audio_codec,
        aspect_ratio_warning=validation.aspect_ratio_warning,
        platform_warnings=validation.platform_warnings,
        platform_validation=validation.platform_validation,
        status=SocialVideoStatus.READY,
        published_platforms={},
        uploaded_by=tc.user.id,
    )
    try:
        tc.db.add(video)
        tc.db.add(
            AuditLog(
                tenant_id=tc.tenant_id,
                actor_user_id=tc.user.id,
                action="social_video.uploaded",
                entity_type="social_video",
                entity_id=str(video_id),
                details={
                    "department_id": str(department_id),
                    "filename": safe_filename,
                    "size_bytes": size_bytes,
                    "duration_seconds": validation.probe.duration_seconds,
                    "resolution": f"{validation.probe.width}x{validation.probe.height}",
                },
            )
        )
        tc.db.flush()
    except IntegrityError as exc:
        await run_in_threadpool(delete_social_video_object, storage_path)
        err_text = str(getattr(exc, "orig", exc)).lower()
        if "uq_social_videos_active_hash" in err_text or "content_hash" in err_text:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This exact video has already been uploaded to this department.",
            ) from exc
        raise
    except Exception:
        await run_in_threadpool(delete_social_video_object, storage_path)
        raise

    return _to_out(video)


@router.get("/{video_id}/preview-url", response_model=SocialVideoPreviewUrlOut)
def get_social_video_preview_url(
    department_id: uuid.UUID,
    video_id: uuid.UUID,
    tc: TenantCtx,
) -> SocialVideoPreviewUrlOut:
    _require_dept_role(
        tc.db,
        tenant_id=tc.tenant_id,
        user_id=tc.user.id,
        tenant_role=tc.role,
        department_id=department_id,
        allowed_roles=_READ_ROLES,
    )
    _require_marketing_department(tc, department_id)
    video = tc.db.scalar(
        select(SocialVideo).where(
            SocialVideo.tenant_id == tc.tenant_id,
            SocialVideo.department_id == department_id,
            SocialVideo.id == video_id,
            SocialVideo.status != SocialVideoStatus.DELETED,
        )
    )
    if video is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Social video not found.")

    settings = get_settings()
    ttl = int(settings.social_video_signed_url_ttl_seconds)
    try:
        signed_url = create_signed_storage_url(video.storage_path, expires_in=ttl)
    except StorageUploadError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    return SocialVideoPreviewUrlOut(url=signed_url, expires_in=ttl)


@router.delete("/{video_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_social_video(
    department_id: uuid.UUID,
    video_id: uuid.UUID,
    tc: TenantCtx,
) -> Response:
    _require_dept_role(
        tc.db,
        tenant_id=tc.tenant_id,
        user_id=tc.user.id,
        tenant_role=tc.role,
        department_id=department_id,
        allowed_roles=_WRITE_ROLES,
        require_active_dept=True,
    )
    _require_marketing_department(tc, department_id)
    video = tc.db.scalar(
        select(SocialVideo)
        .where(
            SocialVideo.tenant_id == tc.tenant_id,
            SocialVideo.department_id == department_id,
            SocialVideo.id == video_id,
            SocialVideo.status != SocialVideoStatus.DELETED,
        )
        .with_for_update()
    )
    if video is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Social video not found.")

    storage_path = video.storage_path
    video.status = SocialVideoStatus.DELETED
    tc.db.add(
        AuditLog(
            tenant_id=tc.tenant_id,
            actor_user_id=tc.user.id,
            action="social_video.deleted",
            entity_type="social_video",
            entity_id=str(video.id),
            details={
                "department_id": str(department_id),
                "filename": video.filename,
            },
        )
    )
    tc.db.flush()
    if hasattr(tc.db, "commit"):
        tc.db.commit()

    # Delete storage object ONLY after DB commit succeeds so a DB rollback can never
    # leave a READY row pointing to a missing storage object.
    try:
        storage_deleted = delete_social_video_object(storage_path)
    except Exception:
        storage_deleted = False
    if storage_deleted:
        video.storage_deleted_at = datetime.now(UTC)
        tc.db.flush()
        if hasattr(tc.db, "commit"):
            tc.db.commit()
    else:
        logger.warning(
            "Social video storage delete did not confirm removal for video_id=%s path=%s",
            video.id,
            storage_path,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
