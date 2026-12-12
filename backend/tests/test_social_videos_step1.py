"""Step 1 tests: SocialVideo model, Alembic migration & RLS, per-platform config, and storage helpers."""

from __future__ import annotations

import tempfile
import uuid
from pathlib import Path

import httpx

from app.core.config import Settings
from app.db.enums import SocialVideoStatus
from app.db.models import SocialVideo
from app.services import supabase_storage


def test_social_video_model_schema_and_status_enum():
    assert {s.value for s in SocialVideoStatus} == {"ready", "failed", "deleted"}
    cols = set(SocialVideo.__table__.columns.keys())
    assert {
        "id",
        "tenant_id",
        "department_id",
        "filename",
        "storage_path",
        "mime_type",
        "size_bytes",
        "content_hash",
        "duration_seconds",
        "width",
        "height",
        "video_codec",
        "audio_codec",
        "aspect_ratio_warning",
        "platform_warnings",
        "platform_validation",
        "status",
        "published_platforms",
        "last_published_at",
        "uploaded_by",
    }.issubset(cols)
    assert "expires_at" not in cols
    assert "signed_url" not in cols

    fk_targets = {fk.target_fullname for fk in SocialVideo.__table__.foreign_keys}
    assert "departments.tenant_id" in fk_targets
    assert "departments.id" in fk_targets
    assert "tenants.id" in fk_targets


def test_migration_u5d6e7f8a9b1_revises_head_and_enables_rls():
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "versions"
        / "20261212_1630_u5d6e7f8a9b1_add_social_videos_table.py"
    )
    src = mig_path.read_text(encoding="utf-8")
    assert 'revision: str = "u5d6e7f8a9b1"' in src
    assert 'down_revision: str | Sequence[str] | None = "t4c5d6e7f8a0"' in src
    assert "ENABLE ROW LEVEL SECURITY" in src
    assert "FORCE ROW LEVEL SECURITY" in src
    assert "CREATE POLICY tenant_isolation ON social_videos" in src
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON social_videos TO opsmind_app" in src
    assert "uq_social_videos_active_hash" in src
    assert "status <> 'deleted'" in src


def test_per_platform_social_video_config_defaults():
    s = Settings(_env_file=None)
    assert s.social_video_max_size_mb == 50
    assert s.social_video_signed_url_ttl_seconds == 900
    assert s.social_video_retention_days == 30
    assert s.facebook_video_min_duration_seconds > 0
    assert s.facebook_video_max_duration_seconds >= s.facebook_video_min_duration_seconds
    assert s.instagram_reel_min_duration_seconds > 0
    assert s.instagram_reel_max_duration_seconds >= s.instagram_reel_min_duration_seconds
    assert s.instagram_container_poll_timeout_seconds > 0


def test_storage_upload_stream_and_signed_url_helpers(monkeypatch):
    captured: list[tuple[str, str, bytes]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read()
        captured.append((request.method, str(request.url), body))
        if "/object/sign/" in str(request.url):
            return httpx.Response(200, json={"signedURL": "/object/sign/knowledge-docs/test?token=tok123"})
        return httpx.Response(200, json={"Key": "ok"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    fake_settings = Settings(
        _env_file=None,
        supabase_url="https://proj.supabase.co",
        supabase_service_role_key="service-role-test",
        supabase_knowledge_bucket="knowledge-docs",
    )
    monkeypatch.setattr(supabase_storage, "get_settings", lambda: fake_settings)

    tid, did, vid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp:
        tmp.write(b"\x00\x00\x00\x18ftypmp42demo-video-bytes")
        tmp_path = Path(tmp.name)

    try:
        obj_path = supabase_storage.upload_social_video_file(
            tenant_id=tid,
            department_id=did,
            video_id=vid,
            file_path=tmp_path,
            http_client=client,
        )
        assert obj_path == f"social-videos/{tid}/{did}/{vid}.mp4"

        signed = supabase_storage.create_signed_storage_url(obj_path, expires_in=600, http_client=client)
        assert signed == "https://proj.supabase.co/storage/v1/object/sign/knowledge-docs/test?token=tok123"

        deleted = supabase_storage.delete_social_video_object(obj_path, http_client=client)
        assert deleted is True
        assert [c[0] for c in captured] == ["POST", "POST", "DELETE"]
        assert captured[0][2].startswith(b"\x00\x00\x00\x18ftypmp42")
    finally:
        tmp_path.unlink(missing_ok=True)
        client.close()
