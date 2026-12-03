"""Batch 2 regressions: expression safety, model allowlist, company-wide connection uniqueness."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import create_engine, delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.exceptions import AIProviderUnavailableError
from app.core.config import get_settings
from app.db.enums import ConnectionStatus, Region
from app.db.models import Connection, Tenant
from app.workflows.expression import UnsafeExpressionError, evaluate_expression, validate_expression


def test_expression_type_mismatch_is_false_not_crash() -> None:  # F2-17
    assert evaluate_expression("trigger.amount > 5", {"trigger": {"amount": "ten"}}) is False
    assert evaluate_expression("trigger.amount > 5", {"trigger": {"amount": 10}}) is True


def test_expression_length_is_capped() -> None:  # F2-17
    with pytest.raises(UnsafeExpressionError, match="exceeds"):
        validate_expression("1 == 1 and " * 300 + "1 == 1")


def test_unconfigured_model_override_is_rejected(monkeypatch) -> None:  # F3-13
    from app.ai.providers.dept_providers import GroqHttpProvider

    prov = GroqHttpProvider(api_key="test-key", default_model="openai/gpt-oss-20b")
    with pytest.raises(AIProviderUnavailableError, match="not enabled"):
        asyncio.run(prov.generate(system_prompt="s", user_content="u", model_override="some/expensive-model"))


def test_duplicate_live_company_wide_connection_is_rejected() -> None:  # F1-11
    engine = create_engine(get_settings().database_url, pool_pre_ping=True)
    tid = uuid.uuid4()
    try:
        with Session(engine) as db, db.begin():
            db.add(Tenant(id=tid, name="Uniq", slug=f"uniq-{tid.hex[:8]}", region=Region.US))
            db.flush()
            db.add(Connection(tenant_id=tid, provider="slack", display_name="A", external_account_id="T1",
                              status=ConnectionStatus.HEALTHY))
        with pytest.raises(IntegrityError):
            with Session(engine) as db, db.begin():
                db.add(Connection(tenant_id=tid, provider="slack", display_name="B", external_account_id="T1",
                                  status=ConnectionStatus.HEALTHY))
        # A revoked historical row for the same account is allowed.
        with Session(engine) as db, db.begin():
            db.add(Connection(tenant_id=tid, provider="slack", display_name="old", external_account_id="T1",
                              status=ConnectionStatus.REVOKED))
    finally:
        with Session(engine) as db, db.begin():
            db.execute(delete(Connection).where(Connection.tenant_id == tid))
            db.execute(delete(Tenant).where(Tenant.id == tid))
        engine.dispose()


def test_beat_engine_is_cached() -> None:  # F1-08
    from app.workflows.tasks import _beat_engine

    assert _beat_engine() is _beat_engine()


def test_timer_resume_skips_rows_locked_by_another_worker() -> None:  # F2-12
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select, text

    from app.db.enums import RunStatus
    from app.db.models import Run
    from app.workflows.scheduler import resume_due_timer_runs

    engine = create_engine(get_settings().database_url, pool_pre_ping=True)
    tid = uuid.uuid4()
    try:
        with Session(engine) as db, db.begin():
            db.add(Tenant(id=tid, name="Lock", slug=f"lock-{tid.hex[:8]}", region=Region.US))
            db.flush()
            wf, ver = uuid.uuid4(), uuid.uuid4()
            db.execute(text("INSERT INTO workflows (id, tenant_id, name) VALUES (:w, :t, 'L')"), {"w": wf, "t": tid})
            db.execute(
                text("INSERT INTO workflow_versions (id, tenant_id, workflow_id, version_number, status, definition) "
                     "VALUES (:v, :t, :w, 1, 'archived', '{}'::jsonb)"),
                {"v": ver, "t": tid, "w": wf},
            )
            run_id = uuid.uuid4()
            past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
            db.execute(
                text("INSERT INTO runs (id, tenant_id, workflow_id, workflow_version_id, trigger_source, status, "
                     "trace_id, input, resume_context) VALUES (:r, :t, :w, :v, 'manual', 'waiting_timer', 'x', "
                     "'{}'::jsonb, CAST(:rc AS jsonb))"),
                {"r": run_id, "t": tid, "w": wf, "v": ver, "rc": f'{{"waiting_node_id": "w", "resume_at": "{past}"}}'},
            )

        with Session(engine) as holder, holder.begin():
            holder.scalar(select(Run).where(Run.id == run_id).with_for_update())  # another worker holds it
            with Session(engine) as beat, beat.begin():
                due = [rid for _t, rid in resume_due_timer_runs(beat)]
                assert run_id not in due  # skipped, not blocked or double-processed
        with Session(engine) as beat, beat.begin():
            assert run_id in [rid for _t, rid in resume_due_timer_runs(beat)]
            assert beat.get(Run, run_id).status == RunStatus.QUEUED
    finally:
        with Session(engine) as db, db.begin():
            for table in ("runs", "workflow_versions", "workflows"):
                db.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": tid})
            db.execute(delete(Tenant).where(Tenant.id == tid))
        engine.dispose()


def test_vector_leg_runs_when_query_has_no_fts_lexemes() -> None:  # F3-10
    from unittest.mock import MagicMock, patch

    from app.services import retrieval

    hit = MagicMock()
    with (
        patch.object(retrieval, "_extract_safe_lexemes", return_value=[]),
        patch.object(retrieval, "_search_fts_candidates") as fts,
        patch.object(retrieval, "_search_vector_candidates", return_value=[(uuid.uuid4(), hit)]) as vec,
        patch.object(retrieval, "fuse_rrf_candidates", side_effect=lambda f, v, **kw: [c for _i, c in v]),
    ):
        out = retrieval.search_knowledge_chunks(
            MagicMock(), tenant_id=uuid.uuid4(), department_id=uuid.uuid4(),
            query="¿cuál es la política?", query_embedding=[0.1] * 384,
        )
    fts.assert_not_called()
    vec.assert_called_once()
    assert out == [hit]


def test_failed_indexing_removes_uploaded_storage_blob() -> None:  # F3-09
    from unittest.mock import MagicMock, patch

    from app.api.v1 import knowledge

    tc = MagicMock()
    tc.role = "owner"
    with (
        patch.object(knowledge, "upload_knowledge_doc_to_supabase_storage", return_value="t/d/x.txt"),
        patch.object(knowledge, "delete_knowledge_doc_from_supabase_storage") as delete_blob,
        patch.object(knowledge, "chunk_text", side_effect=RuntimeError("indexer crashed")),
        patch("app.services.department.is_company_admin", return_value=True),
    ):
        with pytest.raises(RuntimeError, match="indexer crashed"):
            knowledge._persist_knowledge_document(
                tc, clean_title="Policy", clean_content="text", scope="company_shared",
                department_id=None, source_url=None, mime_type="text/plain",
                raw_bytes=b"text", upload_filename="x.txt",
            )
    delete_blob.assert_called_once_with(storage_path="t/d/x.txt")


def test_reembed_task_skips_when_embeddings_not_configured(monkeypatch) -> None:  # F3-10
    from app.services import embeddings
    from app.workflows.tasks import reembed_missing_chunks_task

    monkeypatch.setattr(embeddings.GeminiEmbeddingService, "is_configured", lambda self: False)
    assert reembed_missing_chunks_task.run() == {"skipped": "embeddings_not_configured"}


def test_cookie_auth_mutation_without_origin_or_header_is_blocked() -> None:  # F1-13
    from fastapi.testclient import TestClient

    from app.core.config import get_settings
    from app.main import app

    cookie = {get_settings().auth_access_cookie_name: "x"}
    bare = TestClient(app, cookies=cookie)
    r = bare.post("/departments", json={})
    assert r.status_code == 403
    assert "CSRF" in r.json()["detail"]

    with_header = TestClient(app, cookies=cookie, headers={"X-Requested-With": "XMLHttpRequest"})
    assert "CSRF" not in with_header.post("/departments", json={}).text  # passes CSRF (then auth decides)

    evil = TestClient(app, cookies=cookie, headers={"Origin": "https://evil.example"})
    assert evil.post("/departments", json={}).status_code == 403


def test_workflow_lifecycle_mutations_are_audited() -> None:  # F2-13
    import inspect

    from app.services import department_workflows as dw

    for name in (
        "create_department_workflow", "update_department_workflow", "delete_department_workflow",
        "submit_workflow_for_review", "review_workflow", "activate_department_workflow",
        "pause_department_workflow", "resume_department_workflow", "restore_workflow_version",
        "run_department_workflow_now",
    ):
        assert hasattr(getattr(dw, name), "__wrapped__"), name  # wrapped by @_audited
    assert "AuditLog(" in inspect.getsource(dw._audited)
