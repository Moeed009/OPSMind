"""Unit tests for Gmail PDF/DOCX attachment extraction and AI Workflow Copilot."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import uuid
from types import SimpleNamespace

from docx import Document as DocxDocument

from app.ai.exceptions import AIProviderUnavailableError
from app.ai.providers.dept_providers import ProviderResult
from app.ai.services.workflow_copilot import WorkflowCopilotService
from app.services import composio_service
from app.workflows.definition import WorkflowDefinition


def _make_minimal_pdf_bytes(text: str) -> bytes:
    """Create a tiny valid single-page PDF containing readable text for pypdf."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        b"4 0 obj\n<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    )
    return bytes(out)


def _make_docx_bytes(text: str) -> bytes:
    doc = DocxDocument()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_extract_attachment_text_pdf_docx_txt_and_fail_open():
    pdf_bytes = _make_minimal_pdf_bytes("Invoice INV-9001 Vendor Acme Supplies Total 1250 USD")
    pdf_text = composio_service.extract_attachment_text_from_bytes("invoice.pdf", pdf_bytes)
    assert "INV-9001" in pdf_text
    assert "Acme Supplies" in pdf_text

    docx_bytes = _make_docx_bytes("Master Service Agreement with Net-30 payment terms")
    docx_text = composio_service.extract_attachment_text_from_bytes("contract.docx", docx_bytes)
    assert "Net-30" in docx_text

    txt_text = composio_service.extract_attachment_text_from_bytes("notes.txt", b"PO-7788 Approved")
    assert txt_text == "PO-7788 Approved"

    # Unsupported extension and corrupted PDF fail open cleanly
    assert composio_service.extract_attachment_text_from_bytes("logo.png", b"\x89PNG") == ""
    assert composio_service.extract_attachment_text_from_bytes("broken.pdf", b"not-a-pdf") == ""


def test_fetch_gmail_events_extracts_and_appends_pdf_attachment(monkeypatch):
    pdf_bytes = _make_minimal_pdf_bytes("Invoice INV-2026-88 Amount 4500 Vendor NovaFreight")
    b64_pdf = base64.urlsafe_b64encode(pdf_bytes).decode("ascii")
    calls: list[str] = []

    def fake_execute_tool(*, user_id: str, tool_slug: str, arguments: dict):
        calls.append(tool_slug)
        if tool_slug == "GMAIL_FETCH_EMAILS":
            return {
                "response": {
                    "data": {
                        "messages": [
                            {
                                "messageId": "msg-101",
                                "threadId": "thr-101",
                                "subject": "Monthly Supplier Invoice",
                                "sender": "billing@novafreight.test",
                                "messageText": "Please find attached our invoice PDF.",
                                "attachmentList": [
                                    {
                                        "filename": "inv_2026_88.pdf",
                                        "mimeType": "application/pdf",
                                        "attachmentId": "att-101",
                                    }
                                ],
                            }
                        ]
                    }
                }
            }
        if tool_slug == "GMAIL_GET_ATTACHMENT":
            assert arguments["message_id"] == "msg-101"
            assert arguments["attachment_id"] == "att-101"
            return {"response": {"data": {"data": b64_pdf}}}
        raise AssertionError(f"Unexpected tool slug: {tool_slug}")

    monkeypatch.setattr(composio_service, "execute_tool", fake_execute_tool)

    events = composio_service.fetch_provider_events("tenant:dept:fin", "gmail")
    assert len(events) == 1
    assert calls == ["GMAIL_FETCH_EMAILS", "GMAIL_GET_ATTACHMENT"]
    payload = events[0]["payload"]
    assert "Please find attached our invoice PDF." in payload["body"]
    assert "--- Attachment: inv_2026_88.pdf ---" in payload["body"]
    assert "INV-2026-88" in payload["body"]
    assert "NovaFreight" in payload["attachment_text"]
    assert len(payload["attachments"]) == 1
    assert payload["attachments"][0]["filename"] == "inv_2026_88.pdf"


class _FakeDb:
    def __init__(self, dept_name: str = "Finance", providers: list[str] | None = None):
        self._dept = SimpleNamespace(name=dept_name, department_type="finance")
        self._providers = providers or ["gmail", "zoho_books"]

    def scalar(self, _stmt):
        return self._dept

    def scalars(self, _stmt):
        return SimpleNamespace(all=lambda: self._providers)


def test_workflow_copilot_generates_and_validates_llm_graph(monkeypatch):
    class FakeProvider:
        provider_name = "groq"

        def is_configured(self) -> bool:
            return True

        async def generate(self, **kwargs) -> ProviderResult:
            raw = {
                "suggested_name": "Refund Triage",
                "summary": "Classifies refund requests and escalates high-value items to a reviewer.",
                "definition": {
                    "trigger": {"type": "event", "source": "email.received"},
                    "nodes": [
                        {
                            "id": "extract_1",
                            "type": "extract",
                            "label": "Extract Refund Amount",
                            "prompt": "Extract amount and order_id",
                            "output_schema": {"amount": "number", "order_id": "string"},
                            "extra_ignored_key": "should-be-stripped",
                        },
                        {
                            "id": "cond_1",
                            "type": "condition",
                            "label": "Amount > 200?",
                            "expression": "extract_1.data.amount > 200",
                        },
                        {
                            "id": "approve_1",
                            "type": "approval",
                            "label": "Manager Approval",
                            "role": "reviewer",
                        },
                        {
                            "id": "action_1",
                            "type": "action",
                            "label": "Send Gmail Reply",
                            "action": "gmail.send_reply",
                            "params": {"body": "Refund processed for {{extract_1.data.order_id}}"},
                        },
                    ],
                    "edges": [
                        {"source": "extract_1", "target": "cond_1"},
                        {"source": "cond_1", "target": "approve_1", "label": "true"},
                        {"source": "cond_1", "target": "action_1", "label": "false"},
                        {"source": "approve_1", "target": "action_1"},
                    ],
                },
            }
            return ProviderResult(
                text=json.dumps(raw),
                json_data=raw,
                input_tokens=100,
                output_tokens=200,
                model="openai/gpt-oss-120b",
                latency_ms=42,
                provider="groq",
            )

    monkeypatch.setattr("app.ai.services.workflow_copilot.require_ai_mode", lambda db: "default")
    svc = WorkflowCopilotService(providers={"groq": FakeProvider()})
    res = asyncio.run(
        svc.generate(
            _FakeDb(),
            tenant_id=uuid.uuid4(),
            department_id=uuid.uuid4(),
            prompt="When a refund email arrives over $200, require approval before sending a Gmail reply.",
        )
    )
    assert res.provider == "groq"
    assert res.suggested_name == "Refund Triage"
    validated = WorkflowDefinition.model_validate(res.definition)
    assert len(validated.nodes) == 4
    # Auto-layout assigned positions to every node
    assert all(n.position is not None for n in validated.nodes)


def test_workflow_copilot_offline_fallback_produces_valid_dag(monkeypatch):
    class UnavailableProvider:
        provider_name = "groq"

        def is_configured(self) -> bool:
            return False

        async def generate(self, **kwargs) -> ProviderResult:
            raise AIProviderUnavailableError("No provider")

    monkeypatch.setattr("app.ai.services.workflow_copilot.require_ai_mode", lambda db: "default")
    svc = WorkflowCopilotService(providers={"groq": UnavailableProvider()})
    res = asyncio.run(
        svc.generate(
            _FakeDb(),
            tenant_id=uuid.uuid4(),
            department_id=uuid.uuid4(),
            prompt="Jab invoice PDF email aaye to extract kro aur Zoho Books bill bana do approval k bad",
        )
    )
    assert res.provider == "offline"
    validated = WorkflowDefinition.model_validate(res.definition)
    assert any(n.type == "extract" for n in validated.nodes)
    assert any(n.type == "approval" for n in validated.nodes)
    assert any(n.type == "action" and n.action == "zoho_books.create_bill" for n in validated.nodes)
