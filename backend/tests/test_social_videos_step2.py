"""Step 2 unit & API tests: granular coverage for every validation, RBAC, quota, dedupe, and failure path."""

from __future__ import annotations

import io
import subprocess
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.api import deps
from app.api.v1 import social_videos as sv_api
from app.core.config import Settings
from app.core.security import AuthUser
from app.db.enums import DepartmentType, Role, SocialVideoStatus
from app.db.models.audit_log import AuditLog
from app.db.models.social_video import SocialVideo
from app.main import app
from app.services import social_video_validator as validator_mod
from app.services.social_video_validator import (
    VideoProbeResult,
    parse_ffmpeg_probe_output,
    probe_mp4_with_ffmpeg,
    sanitize_video_filename,
    stream_upload_to_tempfile,
    validate_social_video,
    validate_video_for_platform,
)

client = TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"})


class _FakeSocialDb:
    def __init__(
        self,
        *,
        dept_type=DepartmentType.MARKETING,
        existing_hash: str | None = None,
        videos=None,
        fail_flush: Exception | None = None,
    ):
        self.dept_type = dept_type
        self.existing_hash = existing_hash
        self.videos: list[SocialVideo] = list(videos or [])
        self.added: list[object] = []
        self.fail_flush = fail_flush
        self.committed = False

    def scalar(self, stmt):
        sql = str(stmt)
        if "FROM departments" in sql:
            if self.dept_type is None:
                return None
            return SimpleNamespace(id=uuid.uuid4(), department_type=self.dept_type)
        if "social_videos.content_hash =" in sql:
            return uuid.uuid4() if self.existing_hash else None
        if "FROM social_videos" in sql:
            return next((v for v in self.videos if v.status != SocialVideoStatus.DELETED), None)
        return None

    def scalars(self, _stmt):
        return SimpleNamespace(all=lambda: [v for v in self.videos if v.status != SocialVideoStatus.DELETED])

    def add(self, obj):
        if isinstance(obj, SocialVideo) and obj.created_at is None:
            obj.created_at = datetime.now(UTC)
        self.added.append(obj)
        if isinstance(obj, SocialVideo):
            self.videos.append(obj)

    def flush(self):
        if self.fail_flush is not None:
            raise self.fail_flush

    def commit(self):
        self.committed = True


def _override_tc(db, *, role: Role = Role.ADMIN, tenant_id: uuid.UUID | None = None):
    tid = tenant_id or uuid.uuid4()
    tc = deps.TenantContext(
        user=AuthUser(id=uuid.uuid4(), email="user@coreflow.test"),
        tenant_id=tid,
        role=role,
        db=db,
    )
    app.dependency_overrides[deps.get_tenant_context] = lambda: tc
    return tc


def _patch_api_deps(monkeypatch, deleted_paths: list[str] | None = None):
    valid_probe = VideoProbeResult("mov,mp4", "h264", "aac", 1080, 1920, 12.0)
    monkeypatch.setattr(sv_api, "probe_mp4_with_ffmpeg", lambda p: valid_probe)
    monkeypatch.setattr(
        sv_api,
        "upload_social_video_file",
        lambda **kw: f"social-videos/{kw['tenant_id']}/{kw['department_id']}/{kw['video_id']}.mp4",
    )
    monkeypatch.setattr(
        sv_api,
        "delete_social_video_object",
        lambda path, **kw: (deleted_paths.append(path) if deleted_paths is not None else None) or True,
    )
    monkeypatch.setattr(
        sv_api,
        "create_signed_storage_url",
        lambda path, **kw: "https://storage.test/signed?token=secret-tok",
    )
    monkeypatch.setattr(sv_api, "enforce_plan_limit", lambda db, tid, res: None)

    def fake_role_check(db, *, tenant_role, allowed_roles, **kw):
        if tenant_role not in allowed_roles:
            raise HTTPException(403, "Forbidden")

    monkeypatch.setattr(sv_api, "_require_dept_role", fake_role_check)


def _sample_video(dept_id: uuid.UUID) -> SocialVideo:
    return SocialVideo(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        department_id=dept_id,
        filename="sample.mp4",
        storage_path="social-videos/t/d/id.mp4",
        mime_type="video/mp4",
        size_bytes=100,
        content_hash="abc123",
        duration_seconds=Decimal("10.00"),
        width=1080,
        height=1920,
        video_codec="h264",
        audio_codec="aac",
        platform_warnings={},
        platform_validation={
            "facebook": {"valid": True, "errors": [], "warnings": []},
            "instagram": {"valid": True, "errors": [], "warnings": []},
        },
        status=SocialVideoStatus.READY,
        published_platforms={},
        created_at=datetime.now(UTC),
    )


# ---------------------------------------------------------------------------
# Validator & streaming unit tests
# ---------------------------------------------------------------------------


def test_sanitize_filename_strips_traversal_and_special_chars():
    assert sanitize_video_filename("../../secret\\My Promo (Final)!.mov") == "My_Promo_Final.mp4"
    assert sanitize_video_filename("   ") == "video.mp4"
    long_name = "a" * 200 + ".mp4"
    assert len(sanitize_video_filename(long_name)) <= 114


def test_streaming_upload_hashes_and_aborts_oversize_and_empty(tmp_path):
    dest = tmp_path / "out.mp4"
    size, digest = stream_upload_to_tempfile(io.BytesIO(b"hello-mp4"), dest, max_bytes=1024)
    assert size == 9 and len(digest) == 64

    with pytest.raises(HTTPException) as exc_empty:
        stream_upload_to_tempfile(io.BytesIO(b""), tmp_path / "e.mp4", max_bytes=1024)
    assert exc_empty.value.status_code == 422

    # Abort strictly while streaming at max_bytes + 1
    with pytest.raises(HTTPException) as exc_big:
        stream_upload_to_tempfile(
            io.BytesIO(b"A" * 2048), tmp_path / "big.mp4", max_bytes=1024, chunk_size=512
        )
    assert exc_big.value.status_code == 413


def test_ffmpeg_probe_handles_phone_rotation_and_valid_9_16():
    rotated_stderr = (
        "Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'reel.mp4':\n"
        "  Duration: 00:00:15.50, start: 0.000000, bitrate: 3500 kb/s\n"
        "  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p, 1920x1080, 3400 kb/s, 30 fps\n"
        "    Side data:\n"
        "      displaymatrix: rotation of -90.00 degrees\n"
        "  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 48000 Hz, stereo, fltp, 128 kb/s\n"
    )
    probe = parse_ffmpeg_probe_output(rotated_stderr)
    assert probe.width == 1080 and probe.height == 1920
    assert probe.video_codec == "h264" and probe.audio_codec == "aac"
    assert probe.duration_seconds == 15.5

    res = validate_social_video(probe, size_bytes=5_000_000, settings=Settings(_env_file=None))
    assert res.aspect_ratio_warning is None
    assert res.platform_warnings == {}
    assert res.platform_validation["facebook"]["valid"] is True
    assert res.platform_validation["instagram"]["valid"] is True


def test_validation_rejects_hevc_h265_with_actionable_error():
    settings = Settings(_env_file=None)
    hevc_probe = VideoProbeResult("mov,mp4", "hevc", "aac", 1080, 1920, 12.0)
    with pytest.raises(HTTPException) as exc:
        validate_social_video(hevc_probe, 2_000_000, settings)
    assert exc.value.status_code == 422
    assert "H.264" in exc.value.detail and "iPhone" in exc.value.detail


def test_validation_rejects_unsupported_container_video_and_audio_codecs():
    settings = Settings(_env_file=None)
    with pytest.raises(HTTPException) as exc_c:
        validate_social_video(VideoProbeResult("matroska,webm", "h264", "aac", 1080, 1920, 12.0), 2_000_000, settings)
    assert exc_c.value.status_code == 422

    with pytest.raises(HTTPException) as exc_v:
        validate_social_video(VideoProbeResult("mov,mp4", "vp9", "aac", 1080, 1920, 12.0), 2_000_000, settings)
    assert exc_v.value.status_code == 422

    with pytest.raises(HTTPException) as exc_a:
        validate_social_video(VideoProbeResult("mov,mp4", "h264", "opus", 1080, 1920, 12.0), 2_000_000, settings)
    assert exc_a.value.status_code == 422


def test_validation_corrupt_or_truncated_mp4_returns_422(tmp_path):
    # File without ftyp magic bytes -> rejected before spawning ffmpeg
    no_ftyp = tmp_path / "not_mp4.mp4"
    no_ftyp.write_bytes(b"not a real video file at all")
    with pytest.raises(HTTPException) as exc_magic:
        probe_mp4_with_ffmpeg(no_ftyp)
    assert exc_magic.value.status_code == 422

    # Truncated/corrupt file WITH valid ftyp box -> runs real bundled ffmpeg and fails cleanly with 422
    corrupt = tmp_path / "corrupt.mp4"
    corrupt.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom\xde\xad\xbe\xef")
    with pytest.raises(HTTPException) as exc_corrupt:
        probe_mp4_with_ffmpeg(corrupt)
    assert exc_corrupt.value.status_code == 422


def test_validation_ffmpeg_subprocess_timeout_returns_422(tmp_path, monkeypatch):
    sample = tmp_path / "slow.mp4"
    sample.write_bytes(b"\x00\x00\x00\x18ftypmp42content")

    def fake_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=kwargs.get("timeout", 15))

    monkeypatch.setattr(validator_mod.subprocess, "run", fake_run)
    with pytest.raises(HTTPException) as exc:
        probe_mp4_with_ffmpeg(sample, timeout_seconds=0.1)
    assert exc.value.status_code == 422
    assert "Timed out" in exc.value.detail


def test_validation_per_platform_results_and_warnings():
    settings = Settings(_env_file=None)
    # Non-9:16 warns Instagram Reels may crop/reject
    wide = validate_social_video(VideoProbeResult("mov,mp4", "h264", "aac", 1920, 1080, 12.0), 2_000_000, settings)
    assert wide.aspect_ratio_warning is not None
    assert "Instagram Reels may crop or reject" in wide.aspect_ratio_warning
    assert wide.platform_validation["facebook"]["valid"] is True
    assert wide.platform_validation["instagram"]["valid"] is True
    assert len(wide.platform_validation["instagram"]["warnings"]) == 1

    # Divergent limits: valid for Facebook, invalid for Instagram -> allowed with structured platform_validation
    custom = Settings(
        _env_file=None,
        facebook_video_max_duration_seconds=120.0,
        instagram_reel_max_duration_seconds=60.0,
    )
    div = validate_social_video(VideoProbeResult("mov,mp4", "h264", "aac", 1080, 1920, 75.0), 2_000_000, custom)
    assert div.platform_validation["facebook"]["valid"] is True
    assert div.platform_validation["instagram"]["valid"] is False
    assert div.platform_validation["instagram"]["errors"]
    assert "instagram" in div.platform_warnings
    assert "facebook" not in div.platform_warnings

    # Violates both platforms -> 422
    with pytest.raises(HTTPException) as exc_both:
        validate_social_video(VideoProbeResult("mov,mp4", "h264", "aac", 1080, 1920, 1.0), 2_000_000, settings)
    assert exc_both.value.status_code == 422


def test_validate_video_for_platform_helper_blocks_invalid_target_platform():
    custom = Settings(
        _env_file=None,
        facebook_video_max_duration_seconds=120.0,
        instagram_reel_max_duration_seconds=60.0,
    )
    probe = VideoProbeResult("mov,mp4", "h264", "aac", 1080, 1920, 75.0)
    fb_ok, fb_errs = validate_video_for_platform(probe, 2_000_000, "facebook", custom)
    ig_ok, ig_errs = validate_video_for_platform(probe, 2_000_000, "instagram", custom)
    assert fb_ok is True and fb_errs == []
    assert ig_ok is False and any("duration" in e for e in ig_errs)


# ---------------------------------------------------------------------------
# API route unit tests (1 test per scenario)
# ---------------------------------------------------------------------------


def test_upload_success_writes_audit_log_without_signed_url(monkeypatch):
    dept_id = uuid.uuid4()
    _patch_api_deps(monkeypatch)
    db = _FakeSocialDb()
    _override_tc(db, role=Role.BUILDER)
    try:
        r = client.post(
            f"/departments/{dept_id}/social-videos",
            files={"file": ("demo.mp4", b"\x00\x00\x00\x18ftypmp42content", "video/mp4")},
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["filename"] == "demo.mp4"
        assert body["status"] == "ready"
        assert body["is_published"] is False
        assert body["platform_validation"]["facebook"]["valid"] is True
        assert body["platform_validation"]["instagram"]["valid"] is True
        assert "signed" not in str(body)
        audits = [a for a in db.added if isinstance(a, AuditLog) and a.action == "social_video.uploaded"]
        assert len(audits) == 1
        assert "signed" not in str(audits[0].details)
    finally:
        app.dependency_overrides.clear()


def test_preview_url_allowed_for_all_dept_roles_and_not_persisted(monkeypatch):
    dept_id = uuid.uuid4()
    _patch_api_deps(monkeypatch)
    vid = _sample_video(dept_id)
    db = _FakeSocialDb(videos=[vid])
    try:
        for role in (Role.VIEWER, Role.REVIEWER, Role.BUILDER, Role.ADMIN, Role.OWNER):
            _override_tc(db, role=role)
            r = client.get(f"/departments/{dept_id}/social-videos/{vid.id}/preview-url")
            assert r.status_code == 200
            assert r.json()["url"] == "https://storage.test/signed?token=secret-tok"
            assert "signed" not in str(vid.published_platforms)
    finally:
        app.dependency_overrides.clear()


def test_rbac_blocks_viewer_and_reviewer_on_upload_and_delete(monkeypatch):
    dept_id = uuid.uuid4()
    _patch_api_deps(monkeypatch)
    vid = _sample_video(dept_id)
    db = _FakeSocialDb(videos=[vid])
    try:
        for ro_role in (Role.VIEWER, Role.REVIEWER):
            _override_tc(db, role=ro_role)
            up_r = client.post(
                f"/departments/{dept_id}/social-videos",
                files={"file": ("x.mp4", b"ftyp123", "video/mp4")},
            )
            assert up_r.status_code == 403
            del_r = client.delete(f"/departments/{dept_id}/social-videos/{vid.id}")
            assert del_r.status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_non_marketing_department_rejected_with_400(monkeypatch):
    dept_id = uuid.uuid4()
    _patch_api_deps(monkeypatch)
    _override_tc(_FakeSocialDb(dept_type=DepartmentType.FINANCE), role=Role.ADMIN)
    try:
        assert client.get(f"/departments/{dept_id}/social-videos").status_code == 400
        assert (
            client.post(
                f"/departments/{dept_id}/social-videos",
                files={"file": ("x.mp4", b"ftyp123", "video/mp4")},
            ).status_code
            == 400
        )
    finally:
        app.dependency_overrides.clear()


def test_missing_or_cross_tenant_department_returns_404(monkeypatch):
    dept_id = uuid.uuid4()
    _patch_api_deps(monkeypatch)
    _override_tc(_FakeSocialDb(dept_type=None), role=Role.ADMIN)
    try:
        assert client.get(f"/departments/{dept_id}/social-videos").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_duplicate_content_hash_returns_409_and_integrity_error_maps_to_409(monkeypatch):
    dept_id = uuid.uuid4()
    deleted_paths: list[str] = []
    _patch_api_deps(monkeypatch, deleted_paths=deleted_paths)
    try:
        # Pre-check dedupe -> 409 before storage upload
        _override_tc(_FakeSocialDb(existing_hash="dup"), role=Role.ADMIN)
        r_dup = client.post(
            f"/departments/{dept_id}/social-videos",
            files={"file": ("dup.mp4", b"ftyp123", "video/mp4")},
        )
        assert r_dup.status_code == 409

        # Concurrent race hitting partial unique index -> IntegrityError mapped to 409 + storage cleanup
        race_exc = IntegrityError(
            "INSERT INTO social_videos ...",
            {},
            Exception('duplicate key value violates unique constraint "uq_social_videos_active_hash"'),
        )
        _override_tc(_FakeSocialDb(fail_flush=race_exc), role=Role.ADMIN)
        r_race = client.post(
            f"/departments/{dept_id}/social-videos",
            files={"file": ("race.mp4", b"ftyp123", "video/mp4")},
        )
        assert r_race.status_code == 409
        assert len(deleted_paths) == 1
    finally:
        app.dependency_overrides.clear()


def test_quota_exceeded_returns_402(monkeypatch):
    dept_id = uuid.uuid4()
    _patch_api_deps(monkeypatch)
    monkeypatch.setattr(
        sv_api,
        "enforce_plan_limit",
        lambda db, tid, res: (_ for _ in ()).throw(HTTPException(402, "Plan limit reached")),
    )
    _override_tc(_FakeSocialDb(), role=Role.ADMIN)
    try:
        r = client.post(
            f"/departments/{dept_id}/social-videos",
            files={"file": ("q.mp4", b"ftyp123", "video/mp4")},
        )
        assert r.status_code == 402
    finally:
        app.dependency_overrides.clear()


def test_orphan_storage_object_deleted_when_db_flush_fails(monkeypatch):
    dept_id = uuid.uuid4()
    deleted_paths: list[str] = []
    _patch_api_deps(monkeypatch, deleted_paths=deleted_paths)
    _override_tc(_FakeSocialDb(fail_flush=RuntimeError("db down")), role=Role.ADMIN)
    try:
        with pytest.raises(RuntimeError):
            client.post(
                f"/departments/{dept_id}/social-videos",
                files={"file": ("orphan.mp4", b"ftyp123", "video/mp4")},
            )
        assert len(deleted_paths) == 1
    finally:
        app.dependency_overrides.clear()


def test_delete_commits_deleted_before_storage_delete_and_handles_storage_failure(monkeypatch):
    dept_id = uuid.uuid4()
    call_order: list[str] = []
    _patch_api_deps(monkeypatch)
    vid = _sample_video(dept_id)
    db = _FakeSocialDb(videos=[vid])

    orig_commit = db.commit

    def tracked_commit():
        call_order.append("db_commit")
        orig_commit()

    db.commit = tracked_commit  # type: ignore[method-assign]

    def fail_storage_delete(path, **kw):
        call_order.append("storage_delete")
        return False

    monkeypatch.setattr(sv_api, "delete_social_video_object", fail_storage_delete)
    _override_tc(db, role=Role.ADMIN)
    try:
        r = client.delete(f"/departments/{dept_id}/social-videos/{vid.id}")
        assert r.status_code == 204
        assert call_order == ["db_commit", "storage_delete"]
        assert vid.status == SocialVideoStatus.DELETED
        assert any(isinstance(a, AuditLog) and a.action == "social_video.deleted" for a in db.added)
        # Deleted video is rejected on preview-url
        assert client.get(f"/departments/{dept_id}/social-videos/{vid.id}/preview-url").status_code == 404
    finally:
        app.dependency_overrides.clear()
