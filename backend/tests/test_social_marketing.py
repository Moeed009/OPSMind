"""Unit tests for Social Marketing department, LinkedIn/Facebook/Instagram actions, and Auto-Post template."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

from app.ai.exceptions import AIProviderUnavailableError
from app.ai.services.workflow_copilot import WorkflowCopilotService
from app.db.enums import DepartmentType
from app.services import composio_service
from app.services.department import DEPARTMENT_TEMPLATES
from app.services.platform_constants import ACTIVE_CONNECTOR_PROVIDERS
from app.workflows.action_registry import ACTION_REGISTRY
from app.workflows.actions import ActionDispatcher
from app.workflows.definition import WorkflowDefinition
from app.workflows.template_seed import APPROVED_TEMPLATE_KEYS, BUILTIN_EVAL_CASES, SEED_TEMPLATES


def test_social_marketing_department_and_template_are_valid():
    assert DepartmentType.MARKETING.value == "marketing"
    assert "marketing" in DEPARTMENT_TEMPLATES
    tpl = DEPARTMENT_TEMPLATES["marketing"]
    assert tpl["name"] == "Social Marketing"
    assert set(tpl["recommended_providers"]) == {"linkedin", "facebook", "instagram"}

    for provider in ("linkedin", "facebook", "instagram"):
        assert provider in composio_service.PROVIDER_TO_TOOLKIT
        assert provider in ACTIVE_CONNECTOR_PROVIDERS
        assert f"{provider}.create_post" in ACTION_REGISTRY

    assert "social_auto_post" in APPROVED_TEMPLATE_KEYS
    assert "social_auto_post" in BUILTIN_EVAL_CASES
    seed = next(t for t in SEED_TEMPLATES if t["key"] == "social_auto_post")
    validated = WorkflowDefinition.model_validate(seed["definition"])
    assert validated.trigger.type == "schedule"
    action_slugs = {n.action for n in validated.nodes if n.type == "action"}
    assert action_slugs == {"linkedin.create_post", "facebook.create_post", "instagram.create_post"}


def test_social_actions_dispatch_via_composio(monkeypatch):
    fake_conn = SimpleNamespace(id=uuid.uuid4(), department_id=uuid.uuid4())
    called_tools: list[str] = []

    monkeypatch.setattr(
        ActionDispatcher,
        "_active_connection",
        classmethod(lambda cls, db, tenant_id, provider, department_id=None, explicit_connection_id=None: fake_conn),
    )
    monkeypatch.setattr(composio_service, "is_composio_configured", lambda: True)

    def fake_execute_tool(*, user_id: str, tool_slug: str, arguments: dict):
        called_tools.append(tool_slug)
        if tool_slug == "LINKEDIN_GET_MY_INFO":
            return {"response": {"data": {"sub": "abc123"}}}
        if tool_slug == "LINKEDIN_CREATE_LINKED_IN_POST":
            assert arguments["author"] == "urn:li:person:abc123"
            assert "Coreflow" in arguments["commentary"]
            return {"response": {"data": {"id": "urn:li:share:1"}}}
        if tool_slug == "FACEBOOK_LIST_MANAGED_PAGES":
            return {"response": {"data": {"data": [{"id": "page_99"}]}}}
        if tool_slug == "FACEBOOK_CREATE_VIDEO_POST":
            assert arguments["page_id"] == "page_99"
            assert arguments["file_url"] == "https://storage.test/social_reel.mp4"
            return {"response": {"data": {"id": "fb_vid_1"}}}
        if tool_slug == "INSTAGRAM_GET_USER_INFO":
            return {"response": {"data": {"id": "ig_77"}}}
        if tool_slug == "INSTAGRAM_CREATE_MEDIA_CONTAINER":
            assert arguments["ig_user_id"] == "ig_77"
            assert arguments["media_type"] == "REELS"
            assert arguments["video_url"] == "https://storage.test/social_reel.mp4"
            return {"response": {"data": {"id": "container_1"}}}
        if tool_slug == "INSTAGRAM_CREATE_POST":
            assert arguments["creation_id"] == "container_1"
            return {"response": {"data": {"id": "ig_post_1"}}}
        raise AssertionError(f"Unexpected tool: {tool_slug}")

    monkeypatch.setattr(composio_service, "execute_tool", fake_execute_tool)
    monkeypatch.setattr(
        ActionDispatcher,
        "_ensure_social_video_url",
        classmethod(lambda cls, tid, did, txt, explicit=None: "https://storage.test/social_reel.mp4"),
    )

    ctx = {"agent_1": {"text": "Coreflow automates enterprise operations safely."}}
    tid, did = uuid.uuid4(), fake_conn.department_id

    _, li_ref, li_res = ActionDispatcher._run_linkedin(None, tid, "linkedin.create_post", {}, ctx, did)
    assert li_ref == "urn:li:share:1" and li_res["ok"]

    _, fb_ref, fb_res = ActionDispatcher._run_facebook(
        None, tid, "facebook.create_post", {"post_type": "video", "auto_generate_video": True}, ctx, did
    )
    assert fb_ref == "fb_vid_1" and fb_res["media_type"] == "video"

    _, ig_ref, ig_res = ActionDispatcher._run_instagram(
        None, tid, "instagram.create_post", {"media_type": "REELS", "auto_generate_video": True}, ctx, did
    )
    assert ig_ref == "ig_post_1" and ig_res["media_type"] == "REELS"

    assert called_tools == [
        "LINKEDIN_GET_MY_INFO",
        "LINKEDIN_CREATE_LINKED_IN_POST",
        "FACEBOOK_LIST_MANAGED_PAGES",
        "FACEBOOK_CREATE_VIDEO_POST",
        "INSTAGRAM_GET_USER_INFO",
        "INSTAGRAM_CREATE_MEDIA_CONTAINER",
        "INSTAGRAM_CREATE_POST",
    ]


def test_generate_social_reel_mp4_produces_valid_video_bytes():
    from app.services.social_video import generate_social_reel_mp4

    mp4_bytes = generate_social_reel_mp4(
        "Automate your operations with Coreflow!\n"
        "- AI Workflow Copilot builds workflows from a prompt.\n"
        "- Human-in-the-loop approvals keep every action safe.\n"
        "Try Coreflow today. #Coreflow #AI #Automation"
    )
    assert len(mp4_bytes) > 10_000
    assert b"ftyp" in mp4_bytes[:64]


def test_copilot_generates_social_marketing_schedule_workflow(monkeypatch):
    class UnavailableProvider:
        provider_name = "groq"

        def is_configured(self) -> bool:
            return False

        async def generate(self, **kwargs):
            raise AIProviderUnavailableError("No provider")

    class FakeDb:
        def scalar(self, _stmt):
            return SimpleNamespace(name="Social Marketing", department_type="marketing")

        def scalars(self, _stmt):
            return SimpleNamespace(all=lambda: ["linkedin", "facebook", "instagram"])

    monkeypatch.setattr("app.ai.services.workflow_copilot.require_ai_mode", lambda db: "default")
    svc = WorkflowCopilotService(providers={"groq": UnavailableProvider()})
    res = asyncio.run(
        svc.generate(
            FakeDb(),
            tenant_id=uuid.uuid4(),
            department_id=uuid.uuid4(),
            prompt="Roz daily LinkedIn, Facebook aur Instagram par automatic post krein",
        )
    )
    validated = WorkflowDefinition.model_validate(res.definition)
    assert validated.trigger.type == "schedule"
    assert validated.trigger.mode == "daily"
    actions = {n.action for n in validated.nodes if n.type == "action"}
    assert actions == {"linkedin.create_post", "facebook.create_post", "instagram.create_post"}


def test_social_uploaded_video_suite_template_is_valid():
    assert "social_uploaded_video_suite" in APPROVED_TEMPLATE_KEYS
    assert "social_uploaded_video_suite" in BUILTIN_EVAL_CASES
    seed = next(t for t in SEED_TEMPLATES if t["key"] == "social_uploaded_video_suite")
    validated = WorkflowDefinition.model_validate(seed["definition"])
    assert validated.trigger.type == "schedule"
    assert any(n.type == "approval" for n in validated.nodes)
    by_action = {n.action: n for n in validated.nodes if n.type == "action"}
    assert set(by_action.keys()) == {"linkedin.create_post", "facebook.create_post", "instagram.create_post"}
    assert by_action["facebook.create_post"].params["video_source"] == "uploaded"
    assert by_action["facebook.create_post"].params["selection_mode"] == "next_unpublished"
    assert by_action["instagram.create_post"].params["video_source"] == "uploaded"
    assert by_action["instagram.create_post"].params["selection_mode"] == "next_unpublished"


def test_copilot_generates_uploaded_video_social_workflow(monkeypatch):
    class UnavailableProvider:
        provider_name = "groq"

        def is_configured(self) -> bool:
            return False

        async def generate(self, **kwargs):
            raise AIProviderUnavailableError("No provider")

    class FakeDb:
        def scalar(self, _stmt):
            return SimpleNamespace(name="Social Marketing", department_type="marketing")

        def scalars(self, _stmt):
            return SimpleNamespace(all=lambda: ["linkedin", "facebook", "instagram"])

    monkeypatch.setattr("app.ai.services.workflow_copilot.require_ai_mode", lambda db: "default")
    svc = WorkflowCopilotService(providers={"groq": UnavailableProvider()})
    res = asyncio.run(
        svc.generate(
            FakeDb(),
            tenant_id=uuid.uuid4(),
            department_id=uuid.uuid4(),
            prompt="Daily apni uploaded MP4 video Facebook aur Instagram par aur text LinkedIn par post krein with review",
        )
    )
    validated = WorkflowDefinition.model_validate(res.definition)
    by_action = {n.action: n for n in validated.nodes if n.type == "action"}
    assert by_action["facebook.create_post"].params.get("video_source") == "uploaded"
    assert by_action["facebook.create_post"].params.get("selection_mode") == "next_unpublished"
    assert by_action["instagram.create_post"].params.get("video_source") == "uploaded"
    assert by_action["instagram.create_post"].params.get("selection_mode") == "next_unpublished"
    assert any(n.type == "approval" for n in validated.nodes)

