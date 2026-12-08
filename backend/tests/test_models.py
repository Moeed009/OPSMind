import app.db.models  # noqa: F401
from app.db.base import Base

GLOBAL_TABLES = {
    "tenants",
    "users",
    "workflow_templates",
    "platform_admins",
    "platform_security_logs",
    "platform_admin_recovery_codes",
    "platform_admin_mfa_challenges",
    "platform_admin_sessions",
    "platform_ai_control",
    "storage_cleanup_jobs",
    "platform_alerts",
    "platform_heartbeats",
    "platform_settings",
    "platform_announcements",
    "platform_metric_snapshots",
}


def test_every_tenant_scoped_table_has_tenant_id():
    for name, table in Base.metadata.tables.items():
        if name not in GLOBAL_TABLES:
            assert "tenant_id" in table.c, f"{name} is missing tenant_id"