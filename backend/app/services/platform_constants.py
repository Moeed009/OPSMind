"""Shared platform constants: FK-safe tenant deletion order and active connector providers."""
from __future__ import annotations

# Strict child-to-parent topological order covering EVERY table in Base.metadata
# that carries a `tenant_id` column (verified by test_superadmin_phase1.py).
TENANT_SCOPED_DELETE_ORDER: tuple[tuple[str, str], ...] = (
    ("run_cancel_requests", "tenant_id"),
    ("workflow_approvals", "tenant_id"),
    ("review_tasks", "tenant_id"),
    ("action_logs", "tenant_id"),
    ("guardrail_events", "tenant_id"),
    ("eval_results", "tenant_id"),
    ("eval_sets", "tenant_id"),
    ("ai_runs", "tenant_id"),
    ("usage_records", "tenant_id"),
    ("run_steps", "tenant_id"),
    ("runs", "tenant_id"),
    ("events", "tenant_id"),
    ("doc_chunks", "tenant_id"),
    ("documents", "tenant_id"),
    ("workflow_versions", "tenant_id"),
    ("workflows", "tenant_id"),
    ("department_members", "tenant_id"),
    ("notifications", "tenant_id"),
    ("connections", "tenant_id"),
    ("oauth_states", "tenant_id"),
    ("departments", "tenant_id"),
    ("invitations", "tenant_id"),
    ("email_settings", "tenant_id"),
    ("api_keys", "tenant_id"),
    ("subscriptions", "tenant_id"),
    ("stripe_webhook_events", "tenant_id"),
    ("audit_logs", "tenant_id"),
    ("memberships", "tenant_id"),
)

ACTIVE_CONNECTOR_PROVIDERS: tuple[str, ...] = (
    "gmail",
    "slack",
    "google_drive",
    "google_calendar",
    "hubspot",
    "google_sheets",
    "zoho_books",
)
