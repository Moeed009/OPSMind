"""Step 3 tests: uploaded video workflow actions, Reels polling, idempotency, URL stripping, HITL, cleanup."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.core.celery_app import celery_app
from app.core.config import Settings
from app.db.enums import ActionStatus, SocialVideoStatus
from app.db.models.action_log import ActionLog
from app.db.models.audit_log import AuditLog
from app.db.models.social_video import SocialVideo
from app.services import composio_service, supabase_storage
from app.services import social_video_cleanup as cleanup_mod
from app.services.supabase_storage import StorageUploadError
from app.workflows import actions as actions_mod
from app.workflows.actions import ActionDispatcher, _strip_signed_urls
from app.workflows.definition import WorkflowDefinition
from app.workflows.dept_executor import _build_approval_payload


def _make_video(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    duration: str = "12.00",
    width: int = 1080,
    height: int = 1920,
    status: SocialVideoStatus = SocialVideoStatus.READY,
    published_platforms: dict[str, Any] | None = None,
    last_published_at: datetime | None = None,
    storage_deleted_at: datetime | None = None,
) -> SocialVideo:
    vid = uuid.uuid4()
    return SocialVideo(
        id=vid,
        tenant_id=tenant_id,
        department_id=department_id,
        filename="promo.mp4",
        storage_path=f"social-videos/{tenant_id}/{department_id}/{vid}.mp4",
        mime_type="video/mp4",
        size_bytes=2_000_000,
        content_hash="a" * 64,
        duration_seconds=Decimal(duration),
        width=width,
        height=height,
        video_codec="h264",
        audio_codec="aac",
        aspect_ratio_warning=None,
        platform_warnings={},
        platform_validation={},
        status=status,
        published_platforms=dict(published_platforms or {}),
        last_published_at=last_published_at,
        storage_deleted_at=storage_deleted_at,
        created_at=datetime.now(UTC),
    )


class _FakeActionDb:
    def __init__(
        self,
        *,
        video: SocialVideo | None = None,
        existing_log: ActionLog | None = None,
    ):
        self.video = video
        self.existing_log = existing_log
        self.added: list[object] = []

    def scalar(self, stmt):
        sql = str(stmt)
        if "FROM social_videos" in sql:
            return self.video
        if "FROM action_logs" in sql:
            return self.existing_log
        return None

    def add(self, obj):
        self.added.append(obj)
        if isinstance(obj, ActionLog):
            self.existing_log = obj

    def flush(self):
        return None


def _patch_composio_and_conn(monkeypatch, calls: list[tuple[str, dict[str, Any]]], responder):
    fake_conn = SimpleNamespace(id=uuid.uuid4(), department_id=uuid.uuid4())
    monkeypatch.setattr(ActionDispatcher, "_active_connection", classmethod(lambda cls, *a, **kw: fake_conn))
    monkeypatch.setattr(composio_service, "is_composio_configured", lambda: True)

    def _exec(*, user_id: str, tool_slug: str, arguments: dict[str, Any], **_kw):
        calls.append((tool_slug, dict(arguments)))
        return responder(tool_slug, arguments)

    monkeypatch.setattr(composio_service, "execute_tool", _exec)
    return fake_conn


def test_ai_generated_default_flow_unchanged_for_facebook_and_instagram(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []
    ai_video_calls: list[str] = []

    def responder(slug: str, args: dict[str, Any]):
        if slug == "FACEBOOK_LIST_MANAGED_PAGES":
            return {"response": {"data": {"data": [{"id": "page_1"}]}}}
        if slug == "FACEBOOK_CREATE_VIDEO_POST":
            return {"response": {"data": {"id": "fb_ai_1"}}}
        if slug == "INSTAGRAM_GET_USER_INFO":
            return {"response": {"data": {"id": "ig_u1"}}}
        if slug == "INSTAGRAM_CREATE_MEDIA_CONTAINER":
            return {"response": {"data": {"id": "c_ai_1"}}}
        if slug == "INSTAGRAM_CREATE_POST":
            return {"response": {"data": {"id": "ig_ai_1"}}}
        return {"response": {"data": {}}}

    _patch_composio_and_conn(monkeypatch, calls, responder)
    monkeypatch.setattr(
        ActionDispatcher,
        "_ensure_social_video_url",
        classmethod(lambda cls, tid, did, txt, explicit=None: ai_video_calls.append(txt) or "https://cdn.test/ai.mp4"),
    )

    tid, did = uuid.uuid4(), uuid.uuid4()
    fb_res = ActionDispatcher.dispatch(
        _FakeActionDb(),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="facebook.create_post",
        config={"message": "AI FB post", "auto_generate_video": True},
        context={},
        department_id=did,
    )
    assert fb_res.success is True
    assert fb_res.external_ref == "fb_ai_1"

    ig_res = ActionDispatcher.dispatch(
        _FakeActionDb(),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="instagram.create_post",
        config={"caption": "AI IG reel"},
        context={},
        department_id=did,
    )
    assert ig_res.success is True
    assert ig_res.external_ref == "ig_ai_1"
    assert len(ai_video_calls) == 2
    assert all(slug != "INSTAGRAM_GET_POST_STATUS" for slug, _ in calls)


def test_uploaded_facebook_publish_records_published_platforms_and_strips_signed_url(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []
    signed = "https://proj.supabase.co/storage/v1/object/sign/knowledge-docs/v.mp4?token=secret-jwt"

    def responder(slug: str, _args: dict[str, Any]):
        if slug == "FACEBOOK_LIST_MANAGED_PAGES":
            return {"response": {"data": {"data": [{"id": "page_9"}]}}}
        if slug == "FACEBOOK_CREATE_VIDEO_POST":
            return {"response": {"data": {"id": "fb_up_1", "file_url": signed}}}
        return {"response": {"data": {}}}

    _patch_composio_and_conn(monkeypatch, calls, responder)
    monkeypatch.setattr(supabase_storage, "create_signed_storage_url", lambda path, **kw: signed)

    tid, did, rid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    video = _make_video(tenant_id=tid, department_id=did)
    db = _FakeActionDb(video=video)

    res = ActionDispatcher.dispatch(
        db,
        tenant_id=tid,
        run_id=rid,
        run_step_id=uuid.uuid4(),
        action_type="facebook.create_post",
        config={"message": "Launch day!", "video_source": "uploaded", "selection_mode": "specific", "video_id": str(video.id)},
        context={},
        department_id=did,
    )
    assert res.success is True
    assert res.external_ref == "fb_up_1"
    assert res.response_data["video_id"] == str(video.id)
    assert res.response_data["post_id"] == "fb_up_1"
    assert "secret-jwt" not in str(res.response_data)
    assert "facebook" in video.published_platforms
    assert video.published_platforms["facebook"]["post_id"] == "fb_up_1"
    assert video.last_published_at is not None

    fb_call = next(args for slug, args in calls if slug == "FACEBOOK_CREATE_VIDEO_POST")
    assert fb_call["file_url"] == signed

    audits = [a for a in db.added if isinstance(a, AuditLog) and a.action == "social_video.published"]
    assert len(audits) == 1
    assert "secret-jwt" not in str(audits[0].details)
    assert db.existing_log is not None
    assert "secret-jwt" not in str(db.existing_log.response)


def test_uploaded_instagram_polls_container_status_before_publish(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []
    poll_states = iter(["IN_PROGRESS", "FINISHED"])
    signed = "https://proj.supabase.co/storage/v1/object/sign/knowledge-docs/reel.mp4?token=ig-secret"

    def responder(slug: str, _args: dict[str, Any]):
        if slug == "INSTAGRAM_GET_USER_INFO":
            return {"response": {"data": {"id": "ig_u9"}}}
        if slug == "INSTAGRAM_CREATE_MEDIA_CONTAINER":
            return {"response": {"data": {"id": "creation_42"}}}
        if slug == "INSTAGRAM_GET_POST_STATUS":
            return {"response": {"data": {"status_code": next(poll_states)}}}
        if slug == "INSTAGRAM_CREATE_POST":
            return {"response": {"data": {"id": "ig_post_42"}}}
        return {"response": {"data": {}}}

    _patch_composio_and_conn(monkeypatch, calls, responder)
    monkeypatch.setattr(supabase_storage, "create_signed_storage_url", lambda path, **kw: signed)
    monkeypatch.setattr(actions_mod.time, "sleep", lambda _s: None)

    tid, did = uuid.uuid4(), uuid.uuid4()
    video = _make_video(tenant_id=tid, department_id=did)
    db = _FakeActionDb(video=video)

    res = ActionDispatcher.dispatch(
        db,
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="instagram.create_post",
        config={"caption": "New Reel!", "video_source": "uploaded", "selection_mode": "next_unpublished"},
        context={},
        department_id=did,
    )
    assert res.success is True
    assert res.external_ref == "ig_post_42"
    slugs = [s for s, _ in calls]
    assert slugs.index("INSTAGRAM_CREATE_MEDIA_CONTAINER") < slugs.index("INSTAGRAM_GET_POST_STATUS")
    assert slugs.count("INSTAGRAM_GET_POST_STATUS") == 2
    assert slugs[-1] == "INSTAGRAM_CREATE_POST"
    assert "ig-secret" not in str(res.response_data)
    assert "instagram" in video.published_platforms


def test_uploaded_instagram_poll_error_and_timeout_raise_clear_errors(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []
    signed = "https://proj.supabase.co/storage/v1/object/sign/knowledge-docs/r.mp4?token=tok"

    def err_responder(slug: str, _args: dict[str, Any]):
        if slug == "INSTAGRAM_GET_USER_INFO":
            return {"response": {"data": {"id": "ig_u9"}}}
        if slug == "INSTAGRAM_CREATE_MEDIA_CONTAINER":
            return {"response": {"data": {"id": "c_err"}}}
        if slug == "INSTAGRAM_GET_POST_STATUS":
            return {"response": {"data": {"status_code": "ERROR"}}}
        return {"response": {"data": {}}}

    _patch_composio_and_conn(monkeypatch, calls, err_responder)
    monkeypatch.setattr(supabase_storage, "create_signed_storage_url", lambda path, **kw: signed)

    tid, did = uuid.uuid4(), uuid.uuid4()
    video = _make_video(tenant_id=tid, department_id=did)
    res_err = ActionDispatcher.dispatch(
        _FakeActionDb(video=video),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="instagram.create_post",
        config={"caption": "Reel", "video_source": "uploaded", "video_id": str(video.id)},
        context={},
        department_id=did,
    )
    assert res_err.success is False
    assert "ERROR" in (res_err.error or "")
    assert all(s != "INSTAGRAM_CREATE_POST" for s, _ in calls)

    # Timeout case
    calls.clear()

    def slow_responder(slug: str, _args: dict[str, Any]):
        if slug == "INSTAGRAM_GET_USER_INFO":
            return {"response": {"data": {"id": "ig_u9"}}}
        if slug == "INSTAGRAM_CREATE_MEDIA_CONTAINER":
            return {"response": {"data": {"id": "c_slow"}}}
        if slug == "INSTAGRAM_GET_POST_STATUS":
            return {"response": {"data": {"status_code": "IN_PROGRESS"}}}
        return {"response": {"data": {}}}

    _patch_composio_and_conn(monkeypatch, calls, slow_responder)
    monkeypatch.setattr(
        actions_mod,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            instagram_container_poll_timeout_seconds=1,
            instagram_container_poll_interval_seconds=0.01,
        ),
    )
    ticks = iter([0.0, 2.0])
    monkeypatch.setattr(actions_mod.time, "monotonic", lambda: next(ticks, 2.0))
    res_to = ActionDispatcher.dispatch(
        _FakeActionDb(video=video),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="instagram.create_post",
        config={"caption": "Reel", "video_source": "uploaded", "video_id": str(video.id)},
        context={},
        department_id=did,
    )
    assert res_to.success is False
    assert "Timed out" in (res_to.error or "")


def test_uploaded_video_revalidated_for_target_platform_at_publish(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []
    _patch_composio_and_conn(monkeypatch, calls, lambda s, a: {"response": {"data": {"id": "ig_u1"}}})
    monkeypatch.setattr(
        actions_mod,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            facebook_video_max_duration_seconds=120.0,
            instagram_reel_max_duration_seconds=60.0,
        ),
    )

    tid, did = uuid.uuid4(), uuid.uuid4()
    video = _make_video(tenant_id=tid, department_id=did, duration="75.00")
    res = ActionDispatcher.dispatch(
        _FakeActionDb(video=video),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="instagram.create_post",
        config={"caption": "Too long for IG", "video_source": "uploaded", "video_id": str(video.id)},
        context={},
        department_id=did,
    )
    assert res.success is False
    assert "not valid for instagram" in (res.error or "").lower()
    assert all(s != "INSTAGRAM_CREATE_MEDIA_CONTAINER" for s, _ in calls)


def test_missing_storage_object_returns_clear_reupload_error(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []
    _patch_composio_and_conn(
        monkeypatch,
        calls,
        lambda s, a: {"response": {"data": {"data": [{"id": "p1"}]}}},
    )
    monkeypatch.setattr(
        supabase_storage,
        "create_signed_storage_url",
        lambda path, **kw: (_ for _ in ()).throw(StorageUploadError("Signed URL failed (HTTP 404).")),
    )

    tid, did = uuid.uuid4(), uuid.uuid4()
    video = _make_video(tenant_id=tid, department_id=did)
    res = ActionDispatcher.dispatch(
        _FakeActionDb(video=video),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="facebook.create_post",
        config={"message": "Hello", "video_source": "uploaded", "video_id": str(video.id)},
        context={},
        department_id=did,
    )
    assert res.success is False
    assert res.error == "Uploaded video file is missing from storage; please re-upload."


def test_next_unpublished_empty_queue_skips_cleanly():
    tid, did = uuid.uuid4(), uuid.uuid4()
    res = ActionDispatcher.dispatch(
        _FakeActionDb(video=None),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="facebook.create_post",
        config={"message": "Daily post", "video_source": "uploaded", "selection_mode": "next_unpublished"},
        context={},
        department_id=did,
    )
    assert res.success is True
    assert res.response_data["skipped"] is True
    assert "skipped:" in res.response_data["status"]


def test_idempotency_short_circuit_shows_skipped_already_published(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []
    _patch_composio_and_conn(monkeypatch, calls, lambda s, a: {"response": {"data": {"id": "fb_new"}}})

    tid, did = uuid.uuid4(), uuid.uuid4()
    video = _make_video(tenant_id=tid, department_id=did)
    prior = ActionLog(
        tenant_id=tid,
        run_id=uuid.uuid4(),
        action_type="facebook.create_post",
        idempotency_key=f"social_video:{tid}:{did}:{video.id}:facebook.create_post",
        status=ActionStatus.SUCCEEDED,
        external_ref="fb_original_1",
        response={"ok": True, "post_id": "fb_original_1"},
        attempts=1,
    )
    res = ActionDispatcher.dispatch(
        _FakeActionDb(video=video, existing_log=prior),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="facebook.create_post",
        config={"message": "Repeat", "video_source": "uploaded", "video_id": str(video.id)},
        context={},
        department_id=did,
    )
    assert res.success is True
    assert res.idempotent_replay is True
    assert res.response_data["skipped"] is True
    assert res.response_data["status"] == "skipped: already published"
    assert res.response_data["message"] == "skipped: already published"
    assert calls == []


def test_failed_action_log_does_not_block_legitimate_retry(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []
    signed = "https://proj.supabase.co/storage/v1/object/sign/knowledge-docs/v.mp4?token=retry-tok"

    def responder(slug: str, _args: dict[str, Any]):
        if slug == "FACEBOOK_LIST_MANAGED_PAGES":
            return {"response": {"data": {"data": [{"id": "p1"}]}}}
        if slug == "FACEBOOK_CREATE_VIDEO_POST":
            return {"response": {"data": {"id": "fb_retry_ok"}}}
        return {"response": {"data": {}}}

    _patch_composio_and_conn(monkeypatch, calls, responder)
    monkeypatch.setattr(supabase_storage, "create_signed_storage_url", lambda path, **kw: signed)

    tid, did = uuid.uuid4(), uuid.uuid4()
    video = _make_video(tenant_id=tid, department_id=did)
    failed_prior = ActionLog(
        tenant_id=tid,
        run_id=uuid.uuid4(),
        action_type="facebook.create_post",
        idempotency_key=f"social_video:{tid}:{did}:{video.id}:facebook.create_post",
        status=ActionStatus.FAILED,
        error="transient 502",
        attempts=1,
    )
    db = _FakeActionDb(video=video, existing_log=failed_prior)
    res = ActionDispatcher.dispatch(
        db,
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="facebook.create_post",
        config={"message": "Retry publish", "video_source": "uploaded", "video_id": str(video.id)},
        context={},
        department_id=did,
    )
    assert res.success is True
    assert res.idempotent_replay is False
    assert res.external_ref == "fb_retry_ok"
    assert failed_prior.status == ActionStatus.SUCCEEDED
    assert failed_prior.attempts == 2


def test_force_republish_and_replay_scope_idempotency_by_run_id(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []
    signed = "https://proj.supabase.co/storage/v1/object/sign/knowledge-docs/v.mp4?token=tok"
    _patch_composio_and_conn(
        monkeypatch,
        calls,
        lambda s, a: {"response": {"data": {"id": "fb_forced"}}},
    )
    monkeypatch.setattr(supabase_storage, "create_signed_storage_url", lambda path, **kw: signed)

    tid, did, rid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    video = _make_video(tenant_id=tid, department_id=did)
    db = _FakeActionDb(video=video, existing_log=None)

    res = ActionDispatcher.dispatch(
        db,
        tenant_id=tid,
        run_id=rid,
        run_step_id=uuid.uuid4(),
        action_type="facebook.create_post",
        config={"message": "Force!", "video_source": "uploaded", "video_id": str(video.id), "force_republish": True},
        context={},
        department_id=did,
    )
    assert res.success is True
    assert db.existing_log is not None
    assert db.existing_log.idempotency_key.endswith(f":run:{rid}")


def test_strip_signed_urls_removes_tokens_from_nested_responses():
    dirty = {
        "ok": True,
        "post_id": "123",
        "signed_url": "https://x.supabase.co/storage/v1/object/sign/b/k?token=abc",
        "video_url": "https://x.supabase.co/storage/v1/object/sign/b/k?token=abc",
        "nested": [{"url": "https://x.supabase.co/storage/v1/object/sign/b/k?token=xyz"}],
    }
    clean = _strip_signed_urls(dirty)
    assert "signed_url" not in clean
    assert "video_url" not in clean
    assert clean["nested"][0]["url"] == "[REDACTED_SIGNED_URL]"
    assert clean["post_id"] == "123"


def test_hitl_approval_payload_includes_social_video_preview_without_signed_url():
    tid, did = uuid.uuid4(), uuid.uuid4()
    video = _make_video(tenant_id=tid, department_id=did)
    defn = WorkflowDefinition.model_validate(
        {
            "trigger": {"type": "manual"},
            "nodes": [
                {"id": "approval_1", "type": "approval", "role": "reviewer"},
                {
                    "id": "act_fb",
                    "type": "action",
                    "action": "facebook.create_post",
                    "params": {"video_source": "uploaded", "video_id": str(video.id)},
                },
                {
                    "id": "act_ig",
                    "type": "action",
                    "action": "instagram.create_post",
                    "params": {"video_source": "uploaded", "video_id": str(video.id)},
                },
            ],
            "edges": [
                {"source": "approval_1", "target": "act_fb"},
                {"source": "act_fb", "target": "act_ig"},
            ],
        }
    )
    run = SimpleNamespace(tenant_id=tid, department_id=did)
    payload = _build_approval_payload(
        {"agent_1": {"text": "Draft caption"}},
        db=_FakeActionDb(video=video),
        run=run,
        defn=defn,
    )
    preview = payload["social_video_preview"]
    assert preview["video_id"] == str(video.id)
    assert preview["filename"] == "promo.mp4"
    assert preview["duration_seconds"] == 12.0
    assert preview["width"] == 1080 and preview["height"] == 1920
    assert preview["platforms"] == ["facebook", "instagram"]
    assert "signed" not in str(preview)


def test_cleanup_deletes_expired_published_keeps_unpublished_and_retries_pending_storage_delete(monkeypatch):
    tid, did = uuid.uuid4(), uuid.uuid4()
    now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    expired_vid = _make_video(
        tenant_id=tid,
        department_id=did,
        published_platforms={"facebook": {"post_id": "1"}},
        last_published_at=now - timedelta(days=40),
    )
    pending_retry_vid = _make_video(
        tenant_id=tid,
        department_id=did,
        status=SocialVideoStatus.DELETED,
        storage_deleted_at=None,
    )

    deleted_paths: list[str] = []
    monkeypatch.setattr(
        cleanup_mod,
        "delete_social_video_object",
        lambda path, **kw: deleted_paths.append(path) or True,
    )

    class _FakeCleanupDb:
        def __init__(self):
            self._calls = 0

        def scalars(self, _stmt):
            self._calls += 1
            rows = [expired_vid] if self._calls == 1 else [pending_retry_vid]
            return SimpleNamespace(all=lambda: rows)

        def flush(self):
            return None

        def commit(self):
            return None

    stats = cleanup_mod._cleanup_in_session(_FakeCleanupDb(), retention_days=30, now=now)
    assert stats == {
        "expired_marked": 1,
        "storage_deleted": 1,
        "storage_failed": 0,
        "retried_deleted": 1,
        "retried_failed": 0,
    }
    assert expired_vid.status == SocialVideoStatus.DELETED
    assert expired_vid.storage_deleted_at == now
    assert pending_retry_vid.storage_deleted_at == now
    assert set(deleted_paths) == {expired_vid.storage_path, pending_retry_vid.storage_path}


def test_migration_v6e7f8a9b0c2_revises_u5d6e7f8a9b1_and_beat_schedule_registered():
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "versions"
        / "20261212_1700_v6e7f8a9b0c2_add_social_video_storage_deleted_at.py"
    )
    src = mig_path.read_text(encoding="utf-8")
    assert 'revision: str = "v6e7f8a9b0c2"' in src
    assert 'down_revision: str | Sequence[str] | None = "u5d6e7f8a9b1"' in src
    assert "storage_deleted_at" in src

    sched = celery_app.conf.beat_schedule
    assert "cleanup-expired-social-videos" in sched
    assert sched["cleanup-expired-social-videos"]["task"] == "opsmind.cleanup_expired_social_videos"
    assert sched["cleanup-expired-social-videos"]["schedule"] == 86400.0


def test_uploaded_facebook_failure_never_falls_back_to_link_post(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []
    signed = "https://proj.supabase.co/storage/v1/object/sign/knowledge-docs/v.mp4?token=fb-secret"

    def responder(slug: str, _args: dict[str, Any]):
        if slug == "FACEBOOK_LIST_MANAGED_PAGES":
            return {"response": {"data": {"data": [{"id": "page_9"}]}}}
        if slug == "FACEBOOK_CREATE_VIDEO_POST":
            return {"response": {"successful": False, "error": "Meta rejected video"}}
        return {"response": {"data": {"id": "should_never_happen"}}}

    _patch_composio_and_conn(monkeypatch, calls, responder)
    monkeypatch.setattr(supabase_storage, "create_signed_storage_url", lambda path, **kw: signed)

    tid, did = uuid.uuid4(), uuid.uuid4()
    video = _make_video(tenant_id=tid, department_id=did)
    db = _FakeActionDb(video=video)

    res = ActionDispatcher.dispatch(
        db,
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="facebook.create_post",
        config={"message": "Launch!", "video_source": "uploaded", "video_id": str(video.id)},
        context={},
        department_id=did,
    )
    assert res.success is False
    assert all(slug != "FACEBOOK_CREATE_POST" for slug, _ in calls)
    assert "facebook" not in video.published_platforms
    assert "fb-secret" not in str(res.response_data)
    assert "fb-secret" not in str(db.existing_log.response if db.existing_log else "")


def test_claim_before_publish_commits_before_composio_and_blocks_crash_double_post(monkeypatch):
    events: list[str] = []
    signed = "https://proj.supabase.co/storage/v1/object/sign/knowledge-docs/v.mp4?token=claim-tok"

    class _TrackingDb(_FakeActionDb):
        def commit(self):
            events.append(f"db_commit:{self.video.published_platforms.get('instagram', {}).get('status')}")

    def responder(slug: str, args: dict[str, Any]):
        events.append(f"composio:{slug}")
        if slug == "INSTAGRAM_GET_USER_INFO":
            return {"response": {"data": {"id": "ig_u1"}}}
        if slug == "INSTAGRAM_CREATE_MEDIA_CONTAINER":
            return {"response": {"data": {"id": "c_1"}}}
        if slug == "INSTAGRAM_GET_POST_STATUS":
            assert list(args.keys()) == ["creation_id"]
            return {"response": {"data": {"status_code": "FINISHED"}}}
        if slug == "INSTAGRAM_CREATE_POST":
            return {"response": {"data": {"id": "ig_post_1"}}}
        return {"response": {"data": {}}}

    calls: list[tuple[str, dict[str, Any]]] = []
    _patch_composio_and_conn(monkeypatch, calls, responder)
    monkeypatch.setattr(supabase_storage, "create_signed_storage_url", lambda path, **kw: signed)

    tid, did = uuid.uuid4(), uuid.uuid4()
    video = _make_video(tenant_id=tid, department_id=did)
    db = _TrackingDb(video=video)

    res = ActionDispatcher.dispatch(
        db,
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="instagram.create_post",
        config={"caption": "Reel!", "video_source": "uploaded", "video_id": str(video.id)},
        context={},
        department_id=did,
    )
    assert res.success is True
    # Claim commit MUST happen BEFORE any Composio call (row lock released before 90s poll!)
    assert events[0] == "db_commit:publishing"
    assert events[1].startswith("composio:")
    assert video.published_platforms["instagram"]["status"] == "published"

    # Simulate a crashed worker that committed 'publishing' and died before finalizing:
    # A second run MUST NOT silently double-post!
    crashed_video = _make_video(
        tenant_id=tid,
        department_id=did,
        published_platforms={
            "instagram": {
                "status": "publishing",
                "run_id": str(uuid.uuid4()),
                "claimed_at": (datetime.now(UTC) - timedelta(minutes=10)).isoformat(),
                "claim_expires_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
            }
        },
    )
    calls.clear()
    res_crash = ActionDispatcher.dispatch(
        _FakeActionDb(video=crashed_video),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="instagram.create_post",
        config={"caption": "Retry after crash", "video_source": "uploaded", "video_id": str(crashed_video.id)},
        context={},
        department_id=did,
    )
    assert res_crash.success is False
    assert "did not confirm completion" in (res_crash.error or "")
    assert calls == []


def test_pre_publish_failure_releases_publishing_claim_for_retry(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []
    _patch_composio_and_conn(
        monkeypatch,
        calls,
        lambda s, a: {"response": {"data": {"data": [{"id": "p1"}]}}},
    )
    monkeypatch.setattr(
        supabase_storage,
        "create_signed_storage_url",
        lambda path, **kw: (_ for _ in ()).throw(StorageUploadError("HTTP 404 not found")),
    )

    tid, did = uuid.uuid4(), uuid.uuid4()
    video = _make_video(tenant_id=tid, department_id=did)
    res = ActionDispatcher.dispatch(
        _FakeActionDb(video=video),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="facebook.create_post",
        config={"message": "Hello", "video_source": "uploaded", "video_id": str(video.id)},
        context={},
        department_id=did,
    )
    assert res.success is False
    # Claim was released so the video is not stuck in 'publishing'
    assert "facebook" not in video.published_platforms


def test_ambiguous_network_error_keeps_publishing_claim_to_prevent_double_post(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []
    signed = "https://proj.supabase.co/storage/v1/object/sign/knowledge-docs/v.mp4?token=amb-tok"

    def fb_timeout_responder(slug: str, _args: dict[str, Any]):
        if slug == "FACEBOOK_LIST_MANAGED_PAGES":
            return {"response": {"data": {"data": [{"id": "page_1"}]}}}
        if slug == "FACEBOOK_CREATE_VIDEO_POST":
            raise TimeoutError("socket read timed out mid-publish")
        return {"response": {"data": {}}}

    _patch_composio_and_conn(monkeypatch, calls, fb_timeout_responder)
    monkeypatch.setattr(supabase_storage, "create_signed_storage_url", lambda path, **kw: signed)

    tid, did = uuid.uuid4(), uuid.uuid4()
    video_fb = _make_video(tenant_id=tid, department_id=did)
    res_fb = ActionDispatcher.dispatch(
        _FakeActionDb(video=video_fb),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="facebook.create_post",
        config={"message": "Launch", "video_source": "uploaded", "video_id": str(video_fb.id)},
        context={},
        department_id=did,
    )
    assert res_fb.success is False
    assert video_fb.published_platforms["facebook"]["status"] == "publishing"

    # Same guarantee for Instagram publish mid-call connection drop
    def ig_drop_responder(slug: str, _args: dict[str, Any]):
        if slug == "INSTAGRAM_GET_USER_INFO":
            return {"response": {"data": {"id": "ig_1"}}}
        if slug == "INSTAGRAM_CREATE_MEDIA_CONTAINER":
            return {"response": {"data": {"id": "c_1"}}}
        if slug == "INSTAGRAM_GET_POST_STATUS":
            return {"response": {"data": {"status_code": "FINISHED"}}}
        if slug == "INSTAGRAM_CREATE_POST":
            raise ConnectionError("connection reset after sending publish request")
        return {"response": {"data": {}}}

    _patch_composio_and_conn(monkeypatch, calls, ig_drop_responder)
    video_ig = _make_video(tenant_id=tid, department_id=did)
    res_ig = ActionDispatcher.dispatch(
        _FakeActionDb(video=video_ig),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="instagram.create_post",
        config={"caption": "Reel", "video_source": "uploaded", "video_id": str(video_ig.id)},
        context={},
        department_id=did,
    )
    assert res_ig.success is False
    assert video_ig.published_platforms["instagram"]["status"] == "publishing"


def test_finalize_failure_after_publish_logs_post_id_and_runs_best_effort_reconcile(monkeypatch, caplog):
    calls: list[tuple[str, dict[str, Any]]] = []
    signed = "https://proj.supabase.co/storage/v1/object/sign/knowledge-docs/v.mp4?token=secret-fin"

    def responder(slug: str, _args: dict[str, Any]):
        if slug == "FACEBOOK_LIST_MANAGED_PAGES":
            return {"response": {"data": {"data": [{"id": "page_1"}]}}}
        if slug == "FACEBOOK_CREATE_VIDEO_POST":
            return {"response": {"data": {"id": "fb_live_999"}}}
        return {"response": {"data": {}}}

    _patch_composio_and_conn(monkeypatch, calls, responder)
    monkeypatch.setattr(supabase_storage, "create_signed_storage_url", lambda path, **kw: signed)
    monkeypatch.setattr(
        ActionDispatcher,
        "_record_social_video_published",
        classmethod(lambda cls, *a, **kw: (_ for _ in ()).throw(RuntimeError("db commit failed"))),
    )
    reconciled_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        ActionDispatcher,
        "_best_effort_reconcile_published_post",
        classmethod(lambda cls, **kw: reconciled_calls.append(kw) or False),
    )

    tid, did = uuid.uuid4(), uuid.uuid4()
    video = _make_video(tenant_id=tid, department_id=did)
    with caplog.at_level("ERROR", logger="opsmind.actions"):
        res = ActionDispatcher.dispatch(
            _FakeActionDb(video=video),
            tenant_id=tid,
            run_id=uuid.uuid4(),
            run_step_id=uuid.uuid4(),
            action_type="facebook.create_post",
            config={"message": "Launch", "video_source": "uploaded", "video_id": str(video.id)},
            context={},
            department_id=did,
        )

    assert res.success is False
    assert "fb_live_999" in (res.error or "")
    assert len(reconciled_calls) == 1
    assert reconciled_calls[0]["post_id"] == "fb_live_999"
    # Claim MUST remain 'publishing' so no double-post can happen
    assert video.published_platforms["facebook"]["status"] == "publishing"
    # External post_id logged, and zero signed URLs in logs
    log_text = "\n".join(r.getMessage() for r in caplog.records)
    assert "fb_live_999" in log_text
    assert "secret-fin" not in log_text


def test_instagram_status_parser_handles_nested_and_logs_missing_key(monkeypatch, caplog):
    assert ActionDispatcher._extract_instagram_status_code({"response": {"data": {"status_code": "FINISHED"}}})[0] == "FINISHED"
    assert ActionDispatcher._extract_instagram_status_code({"response": {"data": {"status": "IN_PROGRESS"}}})[0] == "IN_PROGRESS"
    assert ActionDispatcher._extract_instagram_status_code({"response": {"data": {"data": {"status_code": "ERROR"}}}})[0] == "ERROR"
    code, keys = ActionDispatcher._extract_instagram_status_code({"response": {"data": {"unexpected_field": 1}}})
    assert code == "" and keys == ["unexpected_field"]

    # Poll with missing status_code logs warning with key names and times out cleanly
    fake_svc = SimpleNamespace(
        execute_tool=lambda **_kw: {"response": {"data": {"foo_key": "bar"}}}
    )
    monkeypatch.setattr(
        actions_mod,
        "get_settings",
        lambda: Settings(_env_file=None, instagram_container_poll_timeout_seconds=1, instagram_container_poll_interval_seconds=0.01),
    )
    ticks = iter([0.0, 2.0])
    monkeypatch.setattr(actions_mod.time, "monotonic", lambda: next(ticks, 2.0))
    with caplog.at_level("WARNING", logger="opsmind.actions"):
        try:
            ActionDispatcher._poll_instagram_container_status(
                fake_svc, composio_uid="u", creation_id="c_1"
            )
            raise AssertionError("Expected timeout")
        except actions_mod.DefinitePrePublishError as exc:
            assert "Timed out" in str(exc)
            assert "attempts=1" in str(exc)
            assert "missing_status_key_attempts=1" in str(exc)
    assert any("foo_key" in r.getMessage() and "attempt=1" in r.getMessage() for r in caplog.records)


def test_force_republish_overrides_expired_claim_never_active_claim(monkeypatch):
    calls: list[tuple[str, dict[str, Any]]] = []
    signed = "https://proj.supabase.co/storage/v1/object/sign/knowledge-docs/v.mp4?token=fr-tok"

    def responder(slug: str, _args: dict[str, Any]):
        if slug == "FACEBOOK_LIST_MANAGED_PAGES":
            return {"response": {"data": {"data": [{"id": "page_1"}]}}}
        if slug == "FACEBOOK_CREATE_VIDEO_POST":
            return {"response": {"data": {"id": "fb_recovered_1"}}}
        return {"response": {"data": {}}}

    _patch_composio_and_conn(monkeypatch, calls, responder)
    monkeypatch.setattr(supabase_storage, "create_signed_storage_url", lambda path, **kw: signed)

    tid, did = uuid.uuid4(), uuid.uuid4()
    # 1. Active (unexpired) claim MUST NOT be overridden even when force_republish=True via run input
    active_claimed = _make_video(
        tenant_id=tid,
        department_id=did,
        published_platforms={
            "facebook": {
                "status": "publishing",
                "run_id": str(uuid.uuid4()),
                "claimed_at": datetime.now(UTC).isoformat(),
                "claim_expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            }
        },
    )
    res_active = ActionDispatcher.dispatch(
        _FakeActionDb(video=active_claimed),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="facebook.create_post",
        config={"message": "Force!", "video_source": "uploaded", "video_id": str(active_claimed.id)},
        context={"trigger": {"force_republish": True}},
        department_id=did,
    )
    assert res_active.success is False
    assert "currently being published" in (res_active.error or "")
    assert calls == []

    # 2. Expired claim IS overridden when force_republish=True via run input
    expired_claimed = _make_video(
        tenant_id=tid,
        department_id=did,
        published_platforms={
            "facebook": {
                "status": "publishing",
                "run_id": str(uuid.uuid4()),
                "claimed_at": (datetime.now(UTC) - timedelta(minutes=10)).isoformat(),
                "claim_expires_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
            }
        },
    )
    res_exp = ActionDispatcher.dispatch(
        _FakeActionDb(video=expired_claimed),
        tenant_id=tid,
        run_id=uuid.uuid4(),
        run_step_id=uuid.uuid4(),
        action_type="facebook.create_post",
        config={"message": "Force recover!", "video_source": "uploaded", "video_id": str(expired_claimed.id)},
        context={"trigger": {"force_republish": True}},
        department_id=did,
    )
    assert res_exp.success is True
    assert res_exp.external_ref == "fb_recovered_1"
    assert expired_claimed.published_platforms["facebook"]["status"] == "published"


def test_best_effort_reconcile_writes_succeeded_action_log_and_published_platforms(monkeypatch):
    from contextlib import nullcontext

    from app.db import rls as rls_mod
    from app.db import session as session_mod

    tid, did, rid, step_id, conn_id = (
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
    )
    video = _make_video(tenant_id=tid, department_id=did)
    idem_key = f"social_video:{tid}:{did}:{video.id}:facebook.create_post"

    class _SepDb(_FakeActionDb):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def begin(self):
            return nullcontext()

    sep_db = _SepDb(video=video, existing_log=None)
    monkeypatch.setattr(session_mod, "get_session_factory", lambda: (lambda: sep_db))
    monkeypatch.setattr(rls_mod, "set_rls_context", lambda db, **kw: None)

    ok = ActionDispatcher._best_effort_reconcile_published_post(
        tenant_id=tid,
        department_id=did,
        video_id=video.id,
        platform="facebook",
        post_id="fb_rec_777",
        run_id=rid,
        run_step_id=step_id,
        connection_id=conn_id,
        action_type="facebook.create_post",
        idempotency_key=idem_key,
    )
    assert ok is True
    assert video.published_platforms["facebook"]["status"] == "published"
    assert video.published_platforms["facebook"]["post_id"] == "fb_rec_777"
    assert video.published_platforms["facebook"]["reconciled"] is True
    assert video.last_published_at is not None

    action_logs = [a for a in sep_db.added if isinstance(a, ActionLog)]
    assert len(action_logs) == 1
    assert action_logs[0].status == ActionStatus.SUCCEEDED
    assert action_logs[0].idempotency_key == idem_key
    assert action_logs[0].external_ref == "fb_rec_777"
    assert "signed" not in str(action_logs[0].response)



