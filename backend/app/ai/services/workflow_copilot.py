from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.control import require_ai_mode
from app.ai.exceptions import AIError, AIMalformedResponseError, AIProviderUnavailableError
from app.ai.providers.dept_providers import (
    AIProviderInterface,
    GeminiHttpProvider,
    GroqHttpProvider,
)
from app.ai.routing.dept_router import DepartmentAIRouter
from app.core.config import get_settings
from app.db.enums import ConnectionStatus
from app.db.models.connection import Connection
from app.db.models.department import Department
from app.workflows.definition import WorkflowDefinition

logger = logging.getLogger("opsmind.ai.workflow_copilot")

SUPPORTED_ACTIONS: dict[str, str] = {
    "gmail.send_reply": "Reply to an incoming email thread (params: body, subject, to)",
    "gmail.send_email": "Send a new email (params: to, subject, body)",
    "slack.post_message": "Post a message to a Slack channel (params: channel, text)",
    "hubspot.create_ticket": "Create a HubSpot support ticket (params: subject, content)",
    "hubspot.update_ticket": "Update a HubSpot ticket (params: ticket_id, content)",
    "hubspot.create_contact": "Create a HubSpot CRM contact (params: email, firstname, lastname, company)",
    "zoho_books.create_bill": "Create a vendor bill in Zoho Books (params: vendor_name, bill_number, amount, due_date)",
    "google_calendar.create_event": "Schedule a Google Calendar meeting (params: summary, start_time, end_time, attendees)",
    "google_drive.upload_file": "Upload a file to Google Drive (params: name, content)",
    "sheets.append_row": "Append a row to Google Sheets (params: spreadsheet_id, range, values)",
    "linkedin.create_post": "Publish a LinkedIn text post (params: text, visibility)",
    "facebook.create_post": "Publish a Facebook Page text, AI-generated video, or user-uploaded MP4 post (params: message, video_source: 'ai_generated'|'uploaded', selection_mode: 'next_unpublished'|'specific', video_id, post_type: 'video'|'text', auto_generate_video: true, page_id)",
    "instagram.create_post": "Publish an Instagram AI-generated Reels video, user-uploaded MP4 Reel, or image post (params: caption, video_source: 'ai_generated'|'uploaded', selection_mode: 'next_unpublished'|'specific', video_id, media_type: 'REELS'|'IMAGE', auto_generate_video: true, image_url, ig_user_id)",
}

_PROVIDER_ACTIONS: dict[str, list[str]] = {
    "gmail": ["gmail.send_reply", "gmail.send_email"],
    "slack": ["slack.post_message"],
    "hubspot": ["hubspot.create_ticket", "hubspot.update_ticket", "hubspot.create_contact"],
    "zoho_books": ["zoho_books.create_bill"],
    "google_calendar": ["google_calendar.create_event"],
    "google_drive": ["google_drive.upload_file"],
    "google_sheets": ["sheets.append_row"],
    "linkedin": ["linkedin.create_post"],
    "facebook": ["facebook.create_post"],
    "instagram": ["instagram.create_post"],
}


@dataclass
class CopilotGenerationResult:
    definition: dict[str, Any]
    summary: str
    suggested_name: str | None
    provider: str
    model: str
    latency_ms: int


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _auto_layout_definition(raw_def: dict[str, Any]) -> dict[str, Any]:
    """Assign clean non-overlapping left-to-right topological positions for React Flow."""
    nodes = [dict(n) for n in (raw_def.get("nodes") or []) if isinstance(n, dict)]
    edges = [dict(e) for e in (raw_def.get("edges") or []) if isinstance(e, dict)]
    node_ids = [str(n.get("id") or "") for n in nodes if n.get("id")]
    id_set = set(node_ids)

    adj: dict[str, list[str]] = defaultdict(list)
    in_deg: dict[str, int] = {nid: 0 for nid in node_ids}
    for e in edges:
        src, tgt = str(e.get("source") or ""), str(e.get("target") or "")
        if src in id_set and tgt in id_set and src != tgt:
            adj[src].append(tgt)
            in_deg[tgt] += 1

    levels: dict[str, int] = {}
    q: deque[str] = deque(nid for nid in node_ids if in_deg[nid] == 0)
    for nid in q:
        levels[nid] = 0
    while q:
        curr = q.popleft()
        for nxt in adj[curr]:
            levels[nxt] = max(levels.get(nxt, 0), levels[curr] + 1)
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                q.append(nxt)

    by_level: dict[int, list[str]] = defaultdict(list)
    for nid in node_ids:
        by_level[levels.get(nid, 0)].append(nid)

    pos_map: dict[str, dict[str, float]] = {}
    for lvl, ids in sorted(by_level.items()):
        x = 60.0 + lvl * 310.0
        for row_idx, nid in enumerate(ids):
            y = 80.0 + row_idx * 170.0
            pos_map[nid] = {"x": x, "y": y}

    for n in nodes:
        nid = str(n.get("id") or "")
        if nid in pos_map:
            n["position"] = pos_map[nid]

    return {
        "trigger": raw_def.get("trigger") or {"type": "manual"},
        "nodes": nodes,
        "edges": edges,
    }


def _sanitize_node_fields(raw_def: dict[str, Any]) -> dict[str, Any]:
    """Strip extra keys per node type so strict extra='forbid' Pydantic validation succeeds."""
    allowed_by_type: dict[str, set[str]] = {
        "classify": {"id", "type", "label", "position", "prompt", "labels", "confidence_threshold", "provider", "model"},
        "retrieve": {"id", "type", "label", "position", "query_template", "top_k", "include_company_shared", "mode"},
        "extract": {"id", "type", "label", "position", "prompt", "output_schema", "confidence_threshold", "provider", "model"},
        "agent": {"id", "type", "label", "position", "prompt", "system_prompt", "require_sources", "confidence_threshold", "provider", "model"},
        "condition": {"id", "type", "label", "position", "expression"},
        "approval": {"id", "type", "label", "position", "role", "timeout_hours"},
        "action": {"id", "type", "label", "position", "action", "params"},
        "wait": {"id", "type", "label", "position", "wait_seconds", "until_expression"},
    }
    clean_nodes: list[dict[str, Any]] = []
    for raw in raw_def.get("nodes") or []:
        if not isinstance(raw, dict):
            continue
        ntype = str(raw.get("type") or "").strip().lower()
        allowed = allowed_by_type.get(ntype)
        if not allowed:
            continue
        node = {k: v for k, v in raw.items() if k in allowed and v is not None}
        node["type"] = ntype
        if ntype == "action":
            if node.get("action") not in SUPPORTED_ACTIONS:
                node["action"] = "slack.post_message"
            if not isinstance(node.get("params"), dict):
                node["params"] = {}
        elif ntype == "approval":
            if node.get("role") not in ("reviewer", "admin"):
                node["role"] = "reviewer"
        elif ntype == "retrieve":
            node.setdefault("query_template", "{{trigger.body}}")
        clean_nodes.append(node)

    clean_edges: list[dict[str, Any]] = []
    for raw_e in raw_def.get("edges") or []:
        if not isinstance(raw_e, dict):
            continue
        edge: dict[str, Any] = {
            "source": str(raw_e.get("source") or "").strip(),
            "target": str(raw_e.get("target") or "").strip(),
        }
        lbl = raw_e.get("label")
        if lbl in ("true", "false"):
            edge["label"] = lbl
        if edge["source"] and edge["target"]:
            clean_edges.append(edge)

    trigger = raw_def.get("trigger")
    if not isinstance(trigger, dict):
        trigger = {"type": "manual"}
    ttype = trigger.get("type")
    if ttype == "event":
        src = str(trigger.get("source") or "email.received").strip()
        if src.lower() == "webhook.received":
            src = "email.received"
        trigger = {"type": "event", "source": src}
    elif ttype == "schedule":
        allowed_sched = {"type", "mode", "time", "weekdays", "every_minutes", "cron"}
        trigger = {k: v for k, v in trigger.items() if k in allowed_sched and v is not None}
    else:
        trigger = {"type": "manual"}

    return {"trigger": trigger, "nodes": clean_nodes, "edges": clean_edges}


def _build_copilot_system_prompt(
    *,
    dept_name: str,
    dept_type: str,
    connected_providers: list[str],
) -> str:
    actions_doc = "\n".join(f"  - {k}: {v}" for k, v in SUPPORTED_ACTIONS.items())
    conn_str = ", ".join(connected_providers) if connected_providers else "none connected yet"
    return (
        "You are Coreflow AI Workflow Copilot. Convert the user's natural-language automation request "
        "(which may be in English or Roman Urdu) into a valid Coreflow WorkflowDefinition JSON object.\n\n"
        f"Department: {dept_name} (type: {dept_type})\n"
        f"Connected providers in this department: {conn_str}\n\n"
        "Respond ONLY with a single JSON object matching this exact top-level structure:\n"
        "{\n"
        '  "suggested_name": "Short workflow name",\n'
        '  "summary": "1-2 sentence explanation of what the workflow does",\n'
        '  "definition": {\n'
        '    "trigger": { ... },\n'
        '    "nodes": [ ... ],\n'
        '    "edges": [ ... ]\n'
        "  }\n"
        "}\n\n"
        "STRICT RULES:\n"
        "1. Trigger must be one of:\n"
        '   - {"type": "event", "source": "email.received"}\n'
        '   - {"type": "event", "source": "drive.file_created"}\n'
        '   - {"type": "schedule", "mode": "weekly", "time": "09:00", "weekdays": [0]} (or mode: "daily" with time "HH:MM", or mode: "interval" with every_minutes 5..10080)\n'
        '   - {"type": "manual"}\n'
        "2. Node types (every node MUST have unique snake_case `id`, `type`, and human-readable `label`):\n"
        '   - classify: {id, type: "classify", label, prompt, labels: ["a","b"], confidence_threshold: 0.75}\n'
        '   - extract: {id, type: "extract", label, prompt, output_schema: {"field": "description"}, confidence_threshold: 0.75}\n'
        '   - retrieve: {id, type: "retrieve", label, query_template: "{{trigger.body}}", top_k: 5, include_company_shared: true, mode: "knowledge"}\n'
        '   - agent: {id, type: "agent", label, prompt, require_sources: false, confidence_threshold: 0.75}\n'
        '   - condition: {id, type: "condition", label, expression: "extract_1.data.amount > 200"}\n'
        '   - approval: {id, type: "approval", label, role: "reviewer"}\n'
        '   - action: {id, type: "action", label, action: "<action_slug>", params: {...}}\n'
        '   - wait: {id, type: "wait", label, wait_seconds: 300}\n'
        "3. Every `condition` node MUST have BOTH one outgoing edge with `\"label\": \"true\"` AND one outgoing edge with `\"label\": \"false\"`.\n"
        "4. Condition expressions must use safe comparisons only (==, !=, <, <=, >, >=, and, or, not, in) referencing upstream node IDs (e.g. `classify_1.label == 'refund'`, `extract_1.data.amount > 200`, `retrieve_1.match_count > 0`).\n"
        "5. Graph must be a valid DAG (no cycles, no self-loops).\n"
        "6. Only use these valid action slugs (prefer connected providers when applicable):\n"
        f"{actions_doc}\n"
        "7. Use mustache templates like `{{trigger.body}}`, `{{trigger.from_email}}`, `{{trigger.subject}}`, `{{agent_1.text}}`, `{{extract_1.data.vendor_name}}` inside action params."
    )


def _offline_generate_workflow(prompt: str, connected_providers: list[str]) -> CopilotGenerationResult:
    """Deterministic fallback generator when LLM providers are unconfigured or offline."""
    lower = prompt.lower()
    is_social = any(k in lower for k in ("linkedin", "facebook", "instagram", "social", "post"))
    is_schedule = any(k in lower for k in ("weekly", "daily", "every day", "every monday", "schedule", "report", "roz"))
    is_invoice = any(k in lower for k in ("invoice", "bill", "zoho", "vendor", "po"))
    is_approval = any(k in lower for k in ("approv", "review", "confirm", "human", "escalat", "refund", "high"))
    use_slack = "slack" in lower or ("slack" in connected_providers and is_schedule)

    if is_social:
        use_uploaded_video = any(
            k in lower
            for k in ("upload", "own video", "my video", "mp4", "apni video", "khud ki video", "queue")
        )
        trigger_cfg: dict[str, Any] = (
            {"type": "schedule", "mode": "weekly", "time": "09:00", "weekdays": [0]}
            if "weekly" in lower
            else {"type": "schedule", "mode": "daily", "time": "09:00"}
        )
        social_nodes: list[dict[str, Any]] = [
            {
                "id": "retrieve_1",
                "type": "retrieve",
                "label": "Retrieve Brand Knowledge",
                "query_template": "product updates brand highlights announcements",
                "top_k": 5,
                "include_company_shared": True,
                "mode": "knowledge",
            },
            {
                "id": "agent_1",
                "type": "agent",
                "label": "Draft Social Post",
                "prompt": f"Draft an engaging social media post with hook, key points, CTA, and hashtags for: {prompt[:300]}",
                "require_sources": False,
                "confidence_threshold": 0.75,
            },
        ]
        social_edges: list[dict[str, Any]] = [{"source": "retrieve_1", "target": "agent_1"}]
        prev_id = "agent_1"
        if is_approval:
            social_nodes.append(
                {"id": "approve_1", "type": "approval", "label": "Marketing Review", "role": "reviewer"}
            )
            social_edges.append({"source": prev_id, "target": "approve_1"})
            prev_id = "approve_1"
        selected_platforms = [
            p for p in ("linkedin", "facebook", "instagram") if p in lower
        ] or ["linkedin", "facebook", "instagram"]
        for p in selected_platforms:
            nid = f"action_{p}"
            if p == "linkedin":
                social_nodes.append({
                    "id": nid,
                    "type": "action",
                    "label": "Publish to LinkedIn",
                    "action": "linkedin.create_post",
                    "params": {"text": "{{agent_1.text}}", "visibility": "PUBLIC"},
                })
            elif p == "facebook":
                social_nodes.append({
                    "id": nid,
                    "type": "action",
                    "label": "Publish Uploaded Video to Facebook" if use_uploaded_video else "Publish AI Video to Facebook",
                    "action": "facebook.create_post",
                    "params": (
                        {
                            "message": "{{agent_1.text}}",
                            "video_source": "uploaded",
                            "selection_mode": "next_unpublished",
                        }
                        if use_uploaded_video
                        else {
                            "message": "{{agent_1.text}}",
                            "post_type": "video",
                            "auto_generate_video": True,
                        }
                    ),
                })
            else:
                social_nodes.append({
                    "id": nid,
                    "type": "action",
                    "label": "Publish Uploaded Reel to Instagram" if use_uploaded_video else "Publish AI Reel to Instagram",
                    "action": "instagram.create_post",
                    "params": (
                        {
                            "caption": "{{agent_1.text}}",
                            "video_source": "uploaded",
                            "selection_mode": "next_unpublished",
                        }
                        if use_uploaded_video
                        else {
                            "caption": "{{agent_1.text}}",
                            "media_type": "REELS",
                            "auto_generate_video": True,
                        }
                    ),
                })
            social_edges.append({"source": prev_id, "target": nid})
            prev_id = nid
        raw_def = {"trigger": trigger_cfg, "nodes": social_nodes, "edges": social_edges}
        name = "Social Media Auto-Post"
        summary = "Automatically drafts a brand post from your Knowledge Base on schedule and publishes to LinkedIn, Facebook, and Instagram."
    elif is_invoice:
        raw_def: dict[str, Any] = {
            "trigger": {"type": "event", "source": "email.received"},
            "nodes": [
                {
                    "id": "extract_1",
                    "type": "extract",
                    "label": "Extract Invoice Fields",
                    "prompt": "Extract vendor_name, invoice_number, total_amount, due_date, and has_red_flags from the email and any attached PDF.",
                    "output_schema": {
                        "vendor_name": "string",
                        "invoice_number": "string",
                        "total_amount": "number",
                        "due_date": "string",
                        "has_red_flags": "boolean",
                    },
                    "confidence_threshold": 0.8,
                },
                {
                    "id": "cond_1",
                    "type": "condition",
                    "label": "Needs Approval?",
                    "expression": "extract_1.data.has_red_flags == True or extract_1.confidence < 0.8",
                },
                {
                    "id": "approve_1",
                    "type": "approval",
                    "label": "Finance Reviewer Approval",
                    "role": "reviewer",
                },
                {
                    "id": "action_1",
                    "type": "action",
                    "label": "Create Zoho Books Bill",
                    "action": "zoho_books.create_bill",
                    "params": {
                        "vendor_name": "{{extract_1.data.vendor_name}}",
                        "bill_number": "{{extract_1.data.invoice_number}}",
                        "amount": "{{extract_1.data.total_amount}}",
                    },
                },
            ],
            "edges": [
                {"source": "extract_1", "target": "cond_1"},
                {"source": "cond_1", "target": "approve_1", "label": "true"},
                {"source": "cond_1", "target": "action_1", "label": "false"},
                {"source": "approve_1", "target": "action_1"},
            ],
        }
        name = "Invoice Processing Workflow"
        summary = "Extracts invoice fields (including PDF attachments), routes flagged/low-confidence invoices for review, and creates a Zoho Books bill."
    elif is_schedule:
        raw_def = {
            "trigger": {"type": "schedule", "mode": "weekly", "time": "09:00", "weekdays": [0]},
            "nodes": [
                {
                    "id": "retrieve_1",
                    "type": "retrieve",
                    "label": "Gather Ops Summary",
                    "query_template": "weekly operations summary",
                    "top_k": 5,
                    "mode": "aggregate_ops",
                },
                {
                    "id": "agent_1",
                    "type": "agent",
                    "label": "Draft Weekly Report",
                    "prompt": f"Generate a concise summary report for: {prompt[:300]}",
                    "require_sources": False,
                },
                {
                    "id": "action_1",
                    "type": "action",
                    "label": "Post Report to Slack" if use_slack else "Email Report",
                    "action": "slack.post_message" if use_slack else "gmail.send_email",
                    "params": (
                        {"channel": "#general", "text": "{{agent_1.text}}"}
                        if use_slack
                        else {"subject": "Scheduled Operations Report", "body": "{{agent_1.text}}"}
                    ),
                },
            ],
            "edges": [
                {"source": "retrieve_1", "target": "agent_1"},
                {"source": "agent_1", "target": "action_1"},
            ],
        }
        name = "Scheduled Operations Report"
        summary = "Runs on a weekly schedule, aggregates operational data, drafts a summary, and delivers it."
    else:
        nodes: list[dict[str, Any]] = [
            {
                "id": "classify_1",
                "type": "classify",
                "label": "Classify Inbound Request",
                "prompt": f"Classify incoming request based on: {prompt[:300]}",
                "labels": ["high_priority", "standard"],
                "confidence_threshold": 0.75,
            },
            {
                "id": "retrieve_1",
                "type": "retrieve",
                "label": "Search Knowledge Base",
                "query_template": "{{trigger.body}}",
                "top_k": 5,
                "include_company_shared": True,
                "mode": "knowledge",
            },
            {
                "id": "agent_1",
                "type": "agent",
                "label": "Draft Grounded Response",
                "prompt": f"Draft an accurate response following these instructions: {prompt[:400]}",
                "require_sources": True,
                "confidence_threshold": 0.75,
            },
        ]
        edges: list[dict[str, Any]] = [
            {"source": "classify_1", "target": "retrieve_1"},
            {"source": "retrieve_1", "target": "agent_1"},
        ]
        action_node = {
            "id": "action_1",
            "type": "action",
            "label": "Post to Slack" if use_slack else "Send Gmail Reply",
            "action": "slack.post_message" if use_slack else "gmail.send_reply",
            "params": (
                {"channel": "#general", "text": "{{agent_1.text}}"}
                if use_slack
                else {"body": "{{agent_1.text}}"}
            ),
        }
        if is_approval:
            nodes.extend(
                [
                    {
                        "id": "cond_1",
                        "type": "condition",
                        "label": "Requires Human Approval?",
                        "expression": "classify_1.label == 'high_priority' or agent_1.confidence < 0.8",
                    },
                    {
                        "id": "approve_1",
                        "type": "approval",
                        "label": "Reviewer Approval",
                        "role": "reviewer",
                    },
                    action_node,
                ]
            )
            edges.extend(
                [
                    {"source": "agent_1", "target": "cond_1"},
                    {"source": "cond_1", "target": "approve_1", "label": "true"},
                    {"source": "cond_1", "target": "action_1", "label": "false"},
                    {"source": "approve_1", "target": "action_1"},
                ]
            )
        else:
            nodes.append(action_node)
            edges.append({"source": "agent_1", "target": "action_1"})
        raw_def = {
            "trigger": {"type": "event", "source": "email.received"},
            "nodes": nodes,
            "edges": edges,
        }
        name = "AI Email Automation"
        summary = "Classifies inbound emails, searches the Knowledge Base, drafts a grounded reply, and dispatches the action with optional approval."

    laid_out = _auto_layout_definition(raw_def)
    validated = WorkflowDefinition.model_validate(laid_out)
    return CopilotGenerationResult(
        definition=validated.model_dump(mode="json", exclude_none=True),
        summary=summary,
        suggested_name=name,
        provider="offline",
        model="deterministic-copilot",
        latency_ms=1,
    )


class WorkflowCopilotService:
    def __init__(self, providers: dict[str, AIProviderInterface] | None = None) -> None:
        self._providers = providers or {
            "groq": GroqHttpProvider(),
            "gemini": GeminiHttpProvider(),
        }
        self._router = DepartmentAIRouter(self._providers)

    async def generate(
        self,
        db: Session,
        *,
        tenant_id: uuid.UUID,
        department_id: uuid.UUID,
        prompt: str,
        current_definition: dict[str, Any] | None = None,
    ) -> CopilotGenerationResult:
        mode = require_ai_mode(db)
        dept = db.scalar(
            select(Department).where(
                Department.tenant_id == tenant_id,
                Department.id == department_id,
            )
        )
        dept_name = dept.name if dept else "Operations"
        dept_type = (
            dept.department_type.value
            if dept and hasattr(dept.department_type, "value")
            else str(dept.department_type if dept else "operations")
        )
        connected = list(
            db.scalars(
                select(Connection.provider)
                .where(
                    Connection.tenant_id == tenant_id,
                    Connection.department_id == department_id,
                    Connection.status != ConnectionStatus.REVOKED,
                )
                .distinct()
            ).all()
        )

        settings = get_settings()
        system_prompt = _build_copilot_system_prompt(
            dept_name=dept_name,
            dept_type=dept_type,
            connected_providers=connected,
        )
        user_content = f"User request:\n{prompt.strip()}"
        if current_definition and isinstance(current_definition.get("nodes"), list):
            user_content += (
                "\n\nExisting canvas workflow (modify or improve if relevant):\n"
                + json.dumps(current_definition, default=str)[:4000]
            )

        t0 = time.monotonic()
        try:
            res = await self._router.route(
                provider="auto",
                system_prompt=system_prompt,
                user_content=user_content,
                max_tokens=2048,
                timeout=max(settings.ai_request_timeout_seconds, 35.0),
                mode=mode,
            )
        except AIProviderUnavailableError:
            if settings.ai_allow_offline_fallback:
                return _offline_generate_workflow(prompt, connected)
            raise

        parsed = res.json_data or _extract_json_object(res.text)
        if not parsed:
            if settings.ai_allow_offline_fallback:
                logger.warning("Copilot received non-JSON response; using offline fallback.")
                return _offline_generate_workflow(prompt, connected)
            raise AIMalformedResponseError("Copilot returned an unreadable response.")

        raw_def = parsed.get("definition") if isinstance(parsed.get("definition"), dict) else parsed
        sanitized = _sanitize_node_fields(raw_def)
        laid_out = _auto_layout_definition(sanitized)

        try:
            validated = WorkflowDefinition.model_validate(laid_out)
        except ValidationError as exc:
            logger.warning("Copilot generated invalid DAG on first pass: %s", exc)
            if settings.ai_allow_offline_fallback:
                return _offline_generate_workflow(prompt, connected)
            raise AIError(f"Generated workflow failed validation: {exc.errors()[0]['msg']}") from exc

        elapsed_ms = max(res.latency_ms, int((time.monotonic() - t0) * 1000))
        return CopilotGenerationResult(
            definition=validated.model_dump(mode="json", exclude_none=True),
            summary=str(parsed.get("summary") or "Generated workflow from your prompt.").strip(),
            suggested_name=str(parsed.get("suggested_name") or "").strip() or None,
            provider=res.provider,
            model=res.model,
            latency_ms=elapsed_ms,
        )
