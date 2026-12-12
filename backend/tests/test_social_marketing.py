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
        if tool_slug == "FACEBOOK_CREATE_POST":
            assert arguments["page_id"] == "page_99"
            return {"response": {"data": {"id": "fb_post_1"}}}
        if tool_slug == "INSTAGRAM_GET_USER_INFO":
            return {"response": {"data": {"id": "ig_77"}}}
        if tool_slug == "INSTAGRAM_CREATE_MEDIA_CONTAINER":
            assert arguments["ig_user_id"] == "ig_77"
            return {"response": {"data": {"id": "container_1"}}}
        if tool_slug == "INSTAGRAM_CREATE_POST":
            assert arguments["creation_id"] == "container_1"
            return {"response": {"data": {"id": "ig_post_1"}}}
        raise AssertionError(f"Unexpected tool: {tool_slug}")

    monkeypatch.setattr(composio_service, "execute_tool", fake_execute_tool)

    ctx = {"agent_1": {"text": "Coreflow automates enterprise operations safely."}}
    tid, did = uuid.uuid4(), fake_conn.department_id

    _, li_ref, li_res = ActionDispatcher._run_linkedin(None, tid, "linkedin.create_post", {}, ctx, did)
    assert li_ref == "urn:li:share:1" and li_res["ok"]

    _, fb_ref, fb_res = ActionDispatcher._run_facebook(None, tid, "facebook.create_post", {}, ctx, did)
    assert fb_ref == "fb_post_1" and fb_res["ok"]

    _, ig_ref, ig_res = ActionDispatcher._run_instagram(
        None, tid, "instagram.create_post", {"image_url": "https://example.com/img.jpg"}, ctx, did
    )
    assert ig_ref == "ig_post_1" and ig_res["ok"]

    assert called_tools == [
        "LINKEDIN_GET_MY_INFO",
        "LINKEDIN_CREATE_LINKED_IN_POST",
        "FACEBOOK_LIST_MANAGED_PAGES",
        "FACEBOOK_CREATE_POST",
        "INSTAGRAM_GET_USER_INFO",
        "INSTAGRAM_CREATE_MEDIA_CONTAINER",
        "INSTAGRAM_CREATE_POST",
    ]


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
