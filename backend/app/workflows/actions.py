from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.redaction import redact_payload
from app.connectors import crypto
from app.connectors.base import TokenSet
from app.connectors.errors import ConnectorError, RateLimited, TokenExpired
from app.connectors.google_sheets.connector import GoogleSheetsConnector
from app.connectors.httpx_client import HttpxClient
from app.connectors.zoho_books.connector import ZohoBooksConnector
from app.core.config import get_settings
from app.db.enums import ActionStatus, ConnectionStatus
from app.db.models.action_log import ActionLog
from app.db.models.connection import Connection
from app.services import email as email_service

logger = logging.getLogger("opsmind.actions")

SLACK_POST_URL = "https://slack.com/api/chat.postMessage"
SLACK_CHANNELS_URL = "https://slack.com/api/conversations.list"


class ActionError(Exception):
    pass


class DefinitePrePublishError(ActionError):
    """Raised only when a publish definitively did NOT occur on the external platform."""
    pass


@dataclass
class ActionResult:
    success: bool
    action_type: str
    external_ref: str | None = None
    response_data: dict[str, Any] | None = None
    error: str | None = None
    idempotent_replay: bool = False


def _keyring_from_settings() -> crypto.KeyRing:
    settings = get_settings()
    return crypto.KeyRing.from_env(
        {
            "CONNECTOR_ENCRYPTION_KEYS": settings.connector_encryption_keys,
            "CONNECTOR_ENCRYPTION_CURRENT_KEY_ID": settings.connector_encryption_current_key_id,
        }
    )


def _decrypt_connection_tokens(conn: Connection, provider_label: str) -> dict[str, Any]:
    if not conn.credentials_ciphertext or not conn.credentials_key_id:
        raise ActionError(f"{provider_label} connection has no stored credentials. Reconnect {provider_label}.")
    keyring = _keyring_from_settings()
    raw = conn.credentials_ciphertext
    ciphertext = raw if isinstance(raw, str) else bytes(raw).decode("ascii")
    return crypto.decrypt_json(
        ciphertext,
        conn.credentials_key_id,
        tenant_id=conn.tenant_id,
        connection_id=conn.id,
        keyring=keyring,
    )


def _slack_token(conn: Connection) -> str:
    tokens = _decrypt_connection_tokens(conn, "Slack")
    token = tokens.get("access_token")
    if not token:
        raise ActionError("Slack connection has no access token. Reconnect Slack.")
    return str(token)


def _run_async_action(coro: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _build_sheets_connector() -> GoogleSheetsConnector:
    settings = get_settings()
    return GoogleSheetsConnector(
        HttpxClient(),
        settings.google_client_id or "placeholder_client_id",
        settings.google_client_secret or "placeholder_secret",
    )


def _build_zoho_connector() -> ZohoBooksConnector:
    settings = get_settings()
    return ZohoBooksConnector(
        HttpxClient(),
        settings.zoho_client_id or "placeholder_client_id",
        settings.zoho_client_secret or "placeholder_secret",
    )


def _strip_signed_urls(value: Any) -> Any:
    """Recursively strip Supabase signed URLs / token query params before persisting responses."""
    if isinstance(value, str):
        if "/object/sign/" in value or ("token=" in value and "http" in value.lower()):
            return "[REDACTED_SIGNED_URL]"
        return value
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            kl = str(k).lower()
            if kl in ("signed_url", "signedurl") or (
                kl in ("video_url", "file_url")
                and isinstance(v, str)
                and ("/object/sign/" in v or "token=" in v)
            ):
                continue
            cleaned[k] = _strip_signed_urls(v)
        return cleaned
    if isinstance(value, list):
        return [_strip_signed_urls(item) for item in value]
    return value


def _sanitize_request_for_log(action_type: str, config: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    if action_type.startswith("sheets."):
        safe_cfg = {
            k: v
            for k, v in config.items()
            if k not in ("values", "email", "phone", "full_name", "cv_text")
        }
        if "values" in config and isinstance(config["values"], list):
            safe_cfg["values_count"] = len(config["values"])
        return {
            "config": safe_cfg,
            "context_keys": sorted(str(k) for k in context.keys()),
        }
    return {
        "config": config,
        "context_sample": {k: str(v)[:150] for k, v in context.items()},
    }


def _resolve_slack_channel(token: str, channel: str) -> str:
    target = channel.lstrip("#").strip()
    if target and target[0] in ("C", "G", "D") and target[1:].isalnum():
        return target
    resp = httpx.get(
        SLACK_CHANNELS_URL,
        headers={"Authorization": f"Bearer {token}"},
        params={"types": "public_channel,private_channel", "limit": "100"},
        timeout=15.0,
    )
    data = resp.json() if resp.status_code == 200 else {}
    channels = data.get("channels") or []
    for ch in channels:
        if ch.get("name") == target and ch.get("id"):
            return str(ch["id"])
    for ch in channels:
        if ch.get("is_member") and ch.get("id"):
            return str(ch["id"])
    if channels and channels[0].get("id"):
        return str(channels[0]["id"])
    return channel


def _post_slack_message(token: str, channel: str, text: str) -> dict[str, Any]:
    resolved_channel = _resolve_slack_channel(token, channel)
    resp = httpx.post(
        SLACK_POST_URL,
        headers={"Authorization": f"Bearer {token}"},
        json={"channel": resolved_channel, "text": text},
        timeout=15.0,
    )
    data = resp.json()
    if resp.status_code != 200 or not data.get("ok"):
        raise ActionError(f"Slack rejected the message: {data.get('error', resp.status_code)}")
    return data


class ActionDispatcher:

    @classmethod
    def _active_connection(
        cls,
        db: Session,
        tenant_id: uuid.UUID,
        provider: str,
        department_id: uuid.UUID | None = None,
        explicit_connection_id: uuid.UUID | None = None,
    ) -> Connection | None:
        stmt = select(Connection).where(
            Connection.tenant_id == tenant_id,
            Connection.provider == provider,
            Connection.status == ConnectionStatus.HEALTHY,
        )
        if explicit_connection_id is not None:
            stmt = stmt.where(Connection.id == explicit_connection_id)
        if department_id is not None:
            stmt = stmt.where(Connection.department_id == department_id)
        else:
            stmt = stmt.where(Connection.department_id.is_(None))
        return db.scalar(stmt.order_by(Connection.updated_at.desc()))

    @staticmethod
    def _latest_agent_text(context: dict[str, Any]) -> str | None:
        found: str | None = None
        for key, val in context.items():
            if key == "trigger" or not isinstance(val, dict):
                continue
            txt = val.get("text")
            if isinstance(txt, str) and txt.strip():
                found = txt.strip()
        return found

    @classmethod
    def _run_slack(
        cls,
        db: Session,
        tenant_id: uuid.UUID,
        config: dict[str, Any],
        context: dict[str, Any],
        department_id: uuid.UUID | None = None,
    ) -> tuple[uuid.UUID, str, dict[str, Any]]:
        explicit_cid = (
            uuid.UUID(str(config["connection_id"]))
            if config.get("connection_id")
            else None
        )
        conn = cls._active_connection(
            db, tenant_id, "slack", department_id=department_id, explicit_connection_id=explicit_cid
        )
        if conn is None:
            scope_label = f"department {department_id}" if department_id else "company-wide scope"
            raise ActionError(
                f"No authorized Slack connection found for {scope_label}. Cross-department fallback is prohibited."
            )
        channel = config.get("channel", "#support")
        message_text = (
            config.get("message")
            or config.get("body")
            or context.get("resolution")
            or context.get("draft")
            or cls._latest_agent_text(context)
            or "Coreflow automated event alert."
        )
        token = _slack_token(conn)
        if token.startswith("composio_"):
            from app.services import composio_service

            if not composio_service.is_composio_configured():
                raise ActionError("Slack Composio connection requires COMPOSIO_API_KEY.")
            scoped_uid = (
                f"{tenant_id}:dept:{department_id}" if department_id else str(tenant_id)
            )
            comp_res = composio_service.execute_tool(
                user_id=scoped_uid,
                tool_slug="SLACK_SEND_MESSAGE",
                arguments={
                    "channel": str(channel).lstrip("#"),
                    "markdown_text": str(message_text),
                },
            )
            return conn.id, f"composio_slack_{uuid.uuid4().hex[:12]}", {
                "ok": True,
                "channel": channel,
                "message_preview": str(message_text)[:120],
                "composio": comp_res,
            }
        data = _post_slack_message(token, channel, str(message_text))
        return conn.id, str(data.get("ts") or ""), {
            "ok": True,
            "channel": data.get("channel", channel),
            "message_preview": str(message_text)[:120],
        }

    @classmethod
    def _run_email(
        cls,
        db: Session,
        tenant_id: uuid.UUID,
        config: dict[str, Any],
        context: dict[str, Any],
        department_id: uuid.UUID | None = None,
    ) -> tuple[uuid.UUID | None, str, dict[str, Any]]:
        import re

        trig = context.get("trigger") if isinstance(context.get("trigger"), dict) else {}
        raw_recipient = (
            context.get("to_email")
            or context.get("recipient")
            or context.get("from_email")
            or trig.get("to_email")
            or trig.get("recipient")
            or trig.get("from_email")
            or config.get("to")
        )
        recipient = str(raw_recipient or "").strip()
        if "<" in recipient and ">" in recipient:
            m = re.search(r"<([^>]+)>", recipient)
            if m:
                recipient = m.group(1).strip()
        if not recipient:
            raise ActionError("No email recipient found in the workflow context or step config.")
        raw_subj = context.get("subject") or trig.get("subject") or config.get("subject")
        subject = (
            f"Re: {raw_subj}"
            if (raw_subj and not str(raw_subj).lower().startswith("re:"))
            else (str(raw_subj) if raw_subj else "Coreflow Resolution Response")
        )
        body = (
            config.get("body")
            or config.get("message")
            or context.get("resolution")
            or context.get("draft")
            or cls._latest_agent_text(context)
            or "Thank you for contacting us."
        )
        explicit_cid = (
            uuid.UUID(str(config["connection_id"]))
            if config.get("connection_id")
            else None
        )
        conn = cls._active_connection(
            db, tenant_id, "gmail", department_id=department_id, explicit_connection_id=explicit_cid
        )
        if explicit_cid is not None and conn is None:
            raise ActionError(
                "Specified email connection is not authorized for this workflow's department scope."
            )
        email_config = email_service.get_effective_email_config(db, tenant_id)
        has_smtp = bool(email_config.smtp_host and email_config.smtp_host.strip())
        if not has_smtp:
            from app.services import composio_service

            if composio_service.is_composio_configured():
                if department_id is not None and conn is None:
                    raise ActionError(
                        f"No authorized Gmail connection found for department {department_id}."
                    )
                scoped_uid = (
                    f"{tenant_id}:dept:{department_id}" if department_id else str(tenant_id)
                )
                comp_res = composio_service.execute_tool(
                    user_id=scoped_uid,
                    tool_slug="GMAIL_SEND_EMAIL",
                    arguments={
                        "recipient_email": recipient,
                        "subject": subject,
                        "body": body,
                    },
                )
                return (
                    conn.id if conn else None,
                    f"composio_email_{uuid.uuid4().hex[:12]}",
                    {
                        "ok": True,
                        "to": recipient,
                        "subject": subject,
                        "composio": comp_res,
                    },
                )
            if not email_config.is_configured:
                raise ActionError("Email sending requires COMPOSIO_API_KEY (Gmail) or SMTP configuration.")
        if department_id is not None and explicit_cid is not None and conn is None:
            raise ActionError("Cross-department connection access is prohibited.")
        sent, message = email_service.send_email(
            to_email=recipient,
            subject=subject,
            html_content=f"<p>{body}</p>",
            text_content=body,
            config=email_config,
        )
        if not sent:
            raise ActionError(message)
        return (
            conn.id if conn else None,
            f"email_{uuid.uuid4().hex[:12]}",
            {"ok": True, "to": recipient, "subject": subject, "status": message},
        )

    @classmethod
    def _run_google_sheets(
        cls,
        db: Session,
        tenant_id: uuid.UUID,
        action_type: str,
        config: dict[str, Any],
        context: dict[str, Any],
        department_id: uuid.UUID | None = None,
    ) -> tuple[uuid.UUID, str, dict[str, Any]]:
        explicit_cid = (
            uuid.UUID(str(config["connection_id"]))
            if config.get("connection_id")
            else None
        )
        conn = cls._active_connection(
            db,
            tenant_id,
            "google_sheets",
            department_id=department_id,
            explicit_connection_id=explicit_cid,
        )
        if conn is None:
            scope_label = f"department {department_id}" if department_id else "company-wide scope"
            raise ActionError(
                f"No authorized Google Sheets connection found for {scope_label}. Cross-department fallback is prohibited."
            )

        token_dict = _decrypt_connection_tokens(conn, "Google Sheets")
        tokens = TokenSet.from_dict(token_dict)
        if not tokens.access_token:
            raise ActionError("Google Sheets connection has no access token. Reconnect Google Sheets.")

        if str(tokens.access_token).startswith("composio_"):
            from app.services import composio_service

            if not composio_service.is_composio_configured():
                raise ActionError("Google Sheets Composio connection requires COMPOSIO_API_KEY.")
            scoped_uid = (
                f"{tenant_id}:dept:{department_id}" if department_id else str(tenant_id)
            )
            if action_type == "sheets.create_spreadsheet":
                title = str(config.get("title") or config.get("body") or "Coreflow Sheet").strip()[:200]
                tool_slug = "GOOGLESHEETS_CREATE_GOOGLE_SHEET1"
                comp_args: dict[str, Any] = {"title": title}
            elif action_type in ("sheets.append_row", "sheets.update_range"):
                spreadsheet_id = str(config.get("spreadsheet_id") or "").strip()
                if not spreadsheet_id:
                    raise ActionError(f"{action_type} requires 'spreadsheet_id'.")
                sheet_name = str(config.get("worksheet_name") or config.get("sheet_name") or "Sheet1").strip()
                raw_values = config.get("values") or config.get("row")
                if not raw_values:
                    body_val = str(config.get("body") or cls._latest_agent_text(context) or "Coreflow entry")
                    raw_values = [[body_val]]
                elif isinstance(raw_values, list) and raw_values and not isinstance(raw_values[0], list):
                    raw_values = [raw_values]
                tool_slug = "GOOGLESHEETS_BATCH_UPDATE"
                comp_args = {
                    "spreadsheet_id": spreadsheet_id,
                    "sheet_name": sheet_name,
                    "values": raw_values,
                }
            else:
                raise ActionError(f"Unsupported Google Sheets Composio action: {action_type}")

            comp_res = composio_service.execute_tool(
                user_id=scoped_uid,
                tool_slug=tool_slug,
                arguments=comp_args,
            )
            inner_resp = (
                comp_res.get("response")
                if isinstance(comp_res, dict) and isinstance(comp_res.get("response"), dict)
                else {}
            )
            if isinstance(comp_res, dict) and (
                comp_res.get("result_type") == "failed"
                or comp_res.get("successful") is False
                or comp_res.get("error")
                or inner_resp.get("successful") is False
                or inner_resp.get("error")
            ):
                err_data = inner_resp.get("data") if isinstance(inner_resp.get("data"), dict) else {}
                err_msg = (
                    comp_res.get("error")
                    or inner_resp.get("error")
                    or err_data.get("message")
                    or str(comp_res)
                )
                raise ActionError(f"Google Sheets (Composio) error: {err_msg}")
            comp_data = inner_resp.get("data") if isinstance(inner_resp.get("data"), dict) else {}
            ext_id = str(
                comp_data.get("spreadsheetId")
                or comp_data.get("id")
                or f"composio_sheets_{uuid.uuid4().hex[:10]}"
            )
            return conn.id, ext_id, {
                "ok": True,
                "id": ext_id,
                "spreadsheet_id": ext_id,
                "composio": comp_res,
            }

        connector = _build_sheets_connector()

        async def _call(tok: TokenSet) -> dict[str, Any]:
            if action_type == "sheets.create_spreadsheet":
                title = str(config.get("title") or "").strip()
                if not title:
                    raise ActionError("sheets.create_spreadsheet requires 'title'.")
                sheet_titles = config.get("sheet_titles")
                return await connector.create_spreadsheet(
                    tok,
                    title=title,
                    sheet_titles=list(sheet_titles) if isinstance(sheet_titles, list) else None,
                )
            spreadsheet_id = str(config.get("spreadsheet_id") or "").strip()
            if not spreadsheet_id:
                raise ActionError(f"{action_type} requires 'spreadsheet_id'.")

            if action_type == "sheets.create_worksheet":
                title = str(config.get("title") or config.get("worksheet_name") or "").strip()
                if not title:
                    raise ActionError("sheets.create_worksheet requires 'title'.")
                return await connector.create_worksheet(tok, spreadsheet_id=spreadsheet_id, title=title)

            range_name = str(
                config.get("range") or config.get("range_name") or config.get("worksheet_name") or "Sheet1!A:Z"
            ).strip()
            if action_type == "sheets.read_rows":
                return await connector.read_rows(tok, spreadsheet_id=spreadsheet_id, range_name=range_name)

            if action_type == "sheets.append_row":
                values = config.get("values")
                if not isinstance(values, list) or not values:
                    raise ActionError("sheets.append_row requires a non-empty 'values' list.")
                return await connector.append_row(
                    tok,
                    spreadsheet_id=spreadsheet_id,
                    range_name=range_name,
                    values=values,
                    value_input_option=str(config.get("value_input_option") or "USER_ENTERED"),
                )

            if action_type == "sheets.update_row":
                values = config.get("values")
                if not isinstance(values, list) or not values:
                    raise ActionError("sheets.update_row requires a non-empty 'values' list.")
                if not (config.get("range") or config.get("range_name")):
                    raise ActionError("sheets.update_row requires 'range' or 'range_name'.")
                return await connector.update_row(
                    tok,
                    spreadsheet_id=spreadsheet_id,
                    range_name=range_name,
                    values=values,
                    value_input_option=str(config.get("value_input_option") or "USER_ENTERED"),
                )

            if action_type == "sheets.search_rows":
                query = str(config.get("query") or "").strip()
                if not query:
                    raise ActionError("sheets.search_rows requires 'query'.")
                col_idx = config.get("column_index")
                return await connector.search_rows(
                    tok,
                    spreadsheet_id=spreadsheet_id,
                    range_name=range_name,
                    query=query,
                    column_index=int(col_idx) if col_idx is not None else None,
                    match_exact=bool(config.get("match_exact", False)),
                )

            raise ActionError(f"Unsupported Google Sheets action: {action_type}")

        try:
            result_data = _run_async_action(_call(tokens))
        except TokenExpired as exc:
            if not tokens.refresh_token:
                raise ActionError(
                    "Google Sheets access token expired and no refresh token is stored."
                ) from exc
            refreshed = _run_async_action(connector.refresh(tokens))
            keyring = _keyring_from_settings()
            enc_ct, enc_kid = crypto.encrypt(
                refreshed.to_dict(),
                tenant_id=conn.tenant_id,
                connection_id=conn.id,
                keyring=keyring,
            )
            conn.credentials_ciphertext = enc_ct.encode("ascii")
            conn.credentials_key_id = enc_kid
            db.flush()
            result_data = _run_async_action(_call(refreshed))
        except ConnectorError as exc:
            raise ActionError(str(exc)) from exc

        ext_ref = str(
            result_data.get("updated_range")
            or result_data.get("worksheet_id")
            or result_data.get("spreadsheet_id")
            or ""
        )
        return conn.id, ext_ref, result_data

    @classmethod
    def _recover_email_from_context(cls, context: dict[str, Any] | None) -> str:
        if not isinstance(context, dict):
            return ""
        trig = context.get("trigger") if isinstance(context.get("trigger"), dict) else {}
        email_re = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
        for candidate in (
            trig.get("body"),
            context.get("body"),
            trig.get("subject"),
            context.get("subject"),
            trig.get("from_email"),
            trig.get("sender"),
            context.get("from_email"),
            context.get("sender"),
        ):
            if candidate:
                m = email_re.search(str(candidate))
                if m:
                    return m.group(0).strip()
        return ""

    @classmethod
    def _run_hubspot(
        cls,
        db: Session,
        tenant_id: uuid.UUID,
        action_type: str,
        config: dict[str, Any],
        context: dict[str, Any] | None = None,
        department_id: uuid.UUID | None = None,
    ) -> tuple[uuid.UUID, str, dict[str, Any]]:
        explicit_cid = (
            uuid.UUID(str(config["connection_id"]))
            if config.get("connection_id")
            else None
        )
        conn = cls._active_connection(
            db,
            tenant_id,
            "hubspot",
            department_id=department_id,
            explicit_connection_id=explicit_cid,
        )
        if conn is None:
            scope_label = f"department {department_id}" if department_id else "company-wide scope"
            raise ActionError(
                f"No authorized HubSpot connection found for {scope_label}. Cross-department fallback is prohibited."
            )
        token_dict = _decrypt_connection_tokens(conn, "HubSpot")
        token = token_dict.get("access_token")
        if not token:
            raise ActionError("HubSpot connection has no access token. Reconnect HubSpot.")

        if str(token).startswith("composio_"):
            from app.services import composio_service

            if not composio_service.is_composio_configured():
                raise ActionError("HubSpot Composio connection requires COMPOSIO_API_KEY.")
            scoped_uid = (
                f"{tenant_id}:dept:{department_id}" if department_id else str(tenant_id)
            )
            if action_type == "hubspot.create_contact":
                email = str(config.get("email") or "").strip()
                if not email or "@" not in email or email.startswith("[") or email.startswith("<"):
                    recovered = cls._recover_email_from_context(context)
                    if recovered:
                        email = recovered
                if not email or "@" not in email:
                    raise ActionError("hubspot.create_contact requires a valid 'email'.")
                comp_args: dict[str, Any] = {"email": email}
                for key in ("firstname", "lastname", "company"):
                    val = str(config.get(key) or "").strip()
                    if val and not val.startswith("[") and not val.startswith("<"):
                        comp_args[key] = val
                tool_slug = "HUBSPOT_CREATE_CONTACT"
            elif action_type == "hubspot.create_ticket":
                comp_args = {
                    "subject": str(config.get("subject") or "Support Ticket"),
                    "content": str(config.get("content") or config.get("description") or ""),
                    "hs_pipeline_stage": str(config.get("stage") or "1"),
                    "hs_ticket_priority": str(config.get("priority") or "MEDIUM").upper(),
                }
                tool_slug = "HUBSPOT_CREATE_TICKET"
            elif action_type == "hubspot.update_ticket":
                ticket_id = str(config.get("ticket_id") or "").strip()
                if not ticket_id:
                    raise ActionError("hubspot.update_ticket requires 'ticket_id'.")
                comp_args = {
                    "ticket_id": ticket_id,
                    **{
                        k: v
                        for k, v in config.items()
                        if k not in ("ticket_id", "connection_id", "idempotency_key", "provider")
                        and v is not None
                    },
                }
                tool_slug = "HUBSPOT_UPDATE_TICKET"
            else:
                raise ActionError(f"Unsupported HubSpot action: {action_type}")

            comp_res = composio_service.execute_tool(
                user_id=scoped_uid,
                tool_slug=tool_slug,
                arguments=comp_args,
            )
            inner_resp = comp_res.get("response") if isinstance(comp_res, dict) and isinstance(comp_res.get("response"), dict) else {}
            if isinstance(comp_res, dict) and (
                comp_res.get("result_type") == "failed"
                or comp_res.get("successful") is False
                or comp_res.get("error")
                or inner_resp.get("successful") is False
                or inner_resp.get("error")
            ):
                err_data = inner_resp.get("data") if isinstance(inner_resp.get("data"), dict) else {}
                err_msg = (
                    comp_res.get("error")
                    or inner_resp.get("error")
                    or err_data.get("message")
                    or err_data.get("http_error")
                    or str(comp_res)
                )
                raise ActionError(f"HubSpot (Composio) error: {err_msg}")
            comp_data = (
                inner_resp.get("data")
                if isinstance(inner_resp.get("data"), dict)
                else (comp_res.get("data") if isinstance(comp_res, dict) and isinstance(comp_res.get("data"), dict) else {})
            )
            ext_id = str(
                comp_data.get("id")
                or (comp_data.get("result", {}).get("id") if isinstance(comp_data.get("result"), dict) else "")
                or f"composio_hubspot_{uuid.uuid4().hex[:12]}"
            )
            return conn.id, ext_id, {
                "ok": True,
                "id": ext_id,
                "properties": comp_data.get("properties") or comp_args,
                "composio": comp_res,
            }

        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        if action_type == "hubspot.create_ticket":
            props = {
                "subject": str(config.get("subject") or "Support Ticket"),
                "content": str(config.get("content") or config.get("description") or ""),
                "hs_pipeline_stage": str(config.get("stage") or "1"),
                "hs_ticket_priority": str(config.get("priority") or "MEDIUM").upper(),
            }
            resp = httpx.post(
                "https://api.hubapi.com/crm/v3/objects/tickets",
                headers=headers,
                json={"properties": props},
                timeout=15.0,
            )
        elif action_type == "hubspot.update_ticket":
            ticket_id = str(config.get("ticket_id") or "").strip()
            if not ticket_id:
                raise ActionError("hubspot.update_ticket requires 'ticket_id'.")
            props = {k: v for k, v in config.items() if k not in ("ticket_id", "connection_id", "idempotency_key", "provider") and v is not None}
            resp = httpx.patch(
                f"https://api.hubapi.com/crm/v3/objects/tickets/{ticket_id}",
                headers=headers,
                json={"properties": props},
                timeout=15.0,
            )
        elif action_type == "hubspot.create_contact":
            email = str(config.get("email") or "").strip()
            if not email:
                raise ActionError("hubspot.create_contact requires 'email'.")
            props = {
                "email": email,
                "firstname": str(config.get("firstname") or ""),
                "lastname": str(config.get("lastname") or ""),
                "company": str(config.get("company") or ""),
            }
            resp = httpx.post(
                "https://api.hubapi.com/crm/v3/objects/contacts",
                headers=headers,
                json={"properties": props},
                timeout=15.0,
            )
        else:
            raise ActionError(f"Unsupported HubSpot action: {action_type}")

        if resp.status_code == 429:
            raise ActionError("HubSpot rate limit exceeded (429). Retry shortly.")
        if resp.status_code >= 400:
            raise ActionError(f"HubSpot API error ({resp.status_code}).")
        data = resp.json() if resp.content else {}
        ext_id = str(data.get("id") or "")
        return conn.id, ext_id, {"ok": True, "id": ext_id, "properties": data.get("properties") or {}}

    @classmethod
    def _run_zoho_books(
        cls,
        db: Session,
        tenant_id: uuid.UUID,
        action_type: str,
        config: dict[str, Any],
        context: dict[str, Any] | None = None,
        department_id: uuid.UUID | None = None,
    ) -> tuple[uuid.UUID, str, dict[str, Any]]:
        if action_type != "zoho_books.create_bill":
            raise ActionError(f"Unsupported Zoho Books action: {action_type}")
        explicit_cid = (
            uuid.UUID(str(config["connection_id"]))
            if config.get("connection_id")
            else None
        )
        conn = cls._active_connection(
            db,
            tenant_id,
            "zoho_books",
            department_id=department_id,
            explicit_connection_id=explicit_cid,
        )
        if conn is None:
            scope_label = f"department {department_id}" if department_id else "company-wide scope"
            raise ActionError(
                f"No authorized Zoho Books connection found for {scope_label}. Cross-department fallback is prohibited."
            )
        token_dict = _decrypt_connection_tokens(conn, "Zoho Books")
        tokens = TokenSet.from_dict(token_dict)
        if not tokens.access_token:
            raise ActionError("Zoho Books connection has no access token.")

        connector = _build_zoho_connector()
        org_id = config.get("organization_id")
        if not org_id and conn.external_account_id and str(conn.external_account_id).isdigit():
            org_id = str(conn.external_account_id)

        raw_vendor_id = config.get("vendor_id")
        vendor_id: str | None = (
            str(raw_vendor_id).strip()
            if raw_vendor_id is not None and str(raw_vendor_id).strip().isdigit()
            else None
        )
        vendor_name_raw = str(
            config.get("vendor_name")
            or (raw_vendor_id if raw_vendor_id and not str(raw_vendor_id).strip().isdigit() else "")
            or ""
        ).strip()
        vendor_email: str | None = str(config.get("vendor_email") or "").strip() or None
        if isinstance(context, dict):
            trig = context.get("trigger") if isinstance(context.get("trigger"), dict) else {}
            if not vendor_email and trig.get("from_email"):
                vendor_email = str(trig.get("from_email")).strip() or None
            if not vendor_name_raw and vendor_email and "@" in vendor_email:
                domain = vendor_email.split("@", 1)[1].split(".", 1)[0]
                if domain and domain.lower() not in ("gmail", "yahoo", "outlook", "hotmail", "icloud"):
                    vendor_name_raw = domain.replace("-", " ").replace("_", " ").title()
        vendor_hint = vendor_name_raw.lower()
        ctx_blob = ""
        if isinstance(context, dict):
            trig = context.get("trigger") if isinstance(context.get("trigger"), dict) else {}
            ctx_blob = " ".join(
                str(v)
                for v in (
                    trig.get("subject"),
                    trig.get("body"),
                    trig.get("from_email"),
                    context.get("subject"),
                    context.get("body"),
                )
                if v
            ).lower()

        bill_number = config.get("bill_number") or config.get("invoice_number")
        line_items = config.get("line_items") or [
            {
                "name": config.get("description") or (f"Supplier Bill {bill_number}" if bill_number else "Supplier Bill"),
                "rate": float(config.get("total_amount") or 0),
                "quantity": 1,
            }
        ]
        if config.get("account_id") and isinstance(line_items, list):
            for item in line_items:
                if isinstance(item, dict) and not item.get("account_id"):
                    item["account_id"] = str(config["account_id"])

        payload: dict[str, Any] = {
            "vendor_id": vendor_id,
            "bill_number": bill_number,
            "date": config.get("date"),
            "due_date": config.get("due_date"),
            "line_items": line_items,
        }
        payload = {k: v for k, v in payload.items() if v is not None}

        def _pick_vendor_id(vendors: list[dict[str, Any]]) -> str | None:
            active = [v for v in vendors if str(v.get("status") or "active").lower() == "active"]
            pool = active or vendors
            if not pool:
                return None

            def _vendor_tokens(v: dict[str, Any]) -> tuple[str, ...]:
                return tuple(
                    s
                    for s in (
                        str(v.get("contact_name") or "").strip().lower(),
                        str(v.get("company_name") or "").strip().lower(),
                        str(v.get("email") or "").strip().lower(),
                    )
                    if s
                )

            if vendor_hint:
                for v in pool:
                    names = _vendor_tokens(v)
                    if any(vendor_hint in n or n in vendor_hint for n in names):
                        if v.get("contact_id"):
                            return str(v["contact_id"])
            if ctx_blob:
                for v in pool:
                    names = _vendor_tokens(v)
                    if any(n in ctx_blob for n in names):
                        if v.get("contact_id"):
                            return str(v["contact_id"])
            if not vendor_hint and not ctx_blob and len(pool) == 1:
                first_id = pool[0].get("contact_id")
                return str(first_id) if first_id else None
            return None

        def _missing_vendor_error() -> ActionError:
            wanted = str(config.get("vendor_name") or "").strip()
            if wanted:
                return ActionError(
                    f"Vendor '{wanted}' was not found in Zoho Books. "
                    "Add this vendor under Purchases -> Vendors before creating a bill "
                    "(refusing to assign the bill to an unrelated vendor)."
                )
            return ActionError(
                "No matching vendor found in Zoho Books for this invoice. "
                "Add the vendor under Purchases -> Vendors or specify vendor_name/vendor_id."
            )

        if tokens.access_token.startswith("composio_"):
            from app.services import composio_service

            if not composio_service.is_composio_configured():
                raise ActionError("Zoho Books Composio connection requires COMPOSIO_API_KEY.")
            eff_dept_id = conn.department_id or department_id
            scoped_uid = (
                f"{tenant_id}:dept:{eff_dept_id}" if eff_dept_id else str(tenant_id)
            )
            if not org_id:
                orgs_res = composio_service.execute_tool(
                    user_id=scoped_uid,
                    tool_slug="ZOHO_BOOKS_LIST_ORGANIZATIONS",
                    arguments={},
                )
                orgs_resp = orgs_res.get("response") or {}
                orgs_data = orgs_resp.get("data") if isinstance(orgs_resp.get("data"), dict) else {}
                orgs = orgs_data.get("organizations") or []
                if not orgs or not isinstance(orgs, list):
                    err = orgs_resp.get("error") or orgs_data.get("message") or "no organizations found"
                    raise ActionError(f"Could not resolve Zoho Books organization: {err}")
                org_id = str(orgs[0].get("organization_id") or "")
                if not org_id:
                    raise ActionError("Zoho Books organization_id missing from organizations list.")

            resolved_vid = payload.get("vendor_id")
            if not resolved_vid:
                contacts_res = composio_service.execute_tool(
                    user_id=scoped_uid,
                    tool_slug="ZOHO_BOOKS_LIST_CONTACTS",
                    arguments={"organization_id": org_id, "contact_type": "vendor"},
                )
                contacts_resp = contacts_res.get("response") or {}
                contacts_data = contacts_resp.get("data") if isinstance(contacts_resp.get("data"), dict) else {}
                vendors = contacts_data.get("contacts") or []
                resolved_vid = _pick_vendor_id(vendors if isinstance(vendors, list) else [])
                if not resolved_vid and vendor_name_raw:
                    create_args: dict[str, Any] = {
                        "organization_id": org_id,
                        "contact_name": vendor_name_raw,
                        "company_name": vendor_name_raw,
                        "contact_type": "vendor",
                    }
                    if vendor_email:
                        create_args["contact_persons"] = [
                            {"email": vendor_email, "is_primary_contact": True}
                        ]
                    created_res = composio_service.execute_tool(
                        user_id=scoped_uid,
                        tool_slug="ZOHO_BOOKS_CREATE_CONTACT",
                        arguments=create_args,
                    )
                    created_resp = created_res.get("response") or {}
                    created_data = (
                        created_resp.get("data") if isinstance(created_resp.get("data"), dict) else {}
                    )
                    contact_obj = (
                        created_data.get("contact")
                        if isinstance(created_data.get("contact"), dict)
                        else created_data
                    )
                    new_cid = (contact_obj or {}).get("contact_id")
                    if new_cid:
                        resolved_vid = str(new_cid)
                    else:
                        err = (
                            created_resp.get("error")
                            or created_data.get("message")
                            or "could not create vendor"
                        )
                        raise ActionError(
                            f"Vendor '{vendor_name_raw}' not found and auto-create failed: {err}"
                        )
                if not resolved_vid:
                    raise _missing_vendor_error()

            needs_account = isinstance(line_items, list) and any(
                isinstance(it, dict) and not it.get("account_id") and not it.get("item_id")
                for it in line_items
            )
            if needs_account:
                coa_res = composio_service.execute_tool(
                    user_id=scoped_uid,
                    tool_slug="ZOHO_BOOKS_LIST_CHART_OF_ACCOUNTS",
                    arguments={"organization_id": org_id, "filter_by": "AccountType.Expense"},
                )
                coa_resp = coa_res.get("response") or {}
                coa_data = coa_resp.get("data") if isinstance(coa_resp.get("data"), dict) else {}
                accounts = coa_data.get("chartofaccounts") or coa_data.get("accounts") or []
                if not accounts:
                    coa_res = composio_service.execute_tool(
                        user_id=scoped_uid,
                        tool_slug="ZOHO_BOOKS_LIST_CHART_OF_ACCOUNTS",
                        arguments={"organization_id": org_id},
                    )
                    coa_resp = coa_res.get("response") or {}
                    coa_data = coa_resp.get("data") if isinstance(coa_resp.get("data"), dict) else {}
                    accounts = coa_data.get("chartofaccounts") or coa_data.get("accounts") or []
                resolved_acct_id: str | None = None
                if isinstance(accounts, list) and accounts:
                    active_accts = [a for a in accounts if isinstance(a, dict) and a.get("is_active", True)]
                    pool_accts = active_accts or [a for a in accounts if isinstance(a, dict)]
                    expense_types = {"expense", "cost_of_goods_sold", "other_expense"}
                    expense_accts = [
                        a for a in pool_accts
                        if str(a.get("account_type") or "").lower() in expense_types
                    ]
                    chosen_pool = expense_accts or pool_accts
                    for a in chosen_pool:
                        if a.get("account_id"):
                            resolved_acct_id = str(a["account_id"])
                            break
                if resolved_acct_id:
                    for it in line_items:
                        if isinstance(it, dict) and not it.get("account_id") and not it.get("item_id"):
                            it["account_id"] = resolved_acct_id

            bill_args: dict[str, Any] = {
                "organization_id": org_id,
                "vendor_id": resolved_vid,
                "bill_number": str(bill_number or f"BILL-{uuid.uuid4().hex[:6].upper()}"),
                "line_items": line_items,
            }
            if config.get("date"):
                bill_args["date"] = str(config["date"])
            if config.get("due_date"):
                bill_args["due_date"] = str(config["due_date"])

            comp_res = composio_service.execute_tool(
                user_id=scoped_uid,
                tool_slug="ZOHO_BOOKS_CREATE_BILL",
                arguments=bill_args,
            )
            resp_obj = comp_res.get("response") or {}
            if resp_obj.get("successful") is False or resp_obj.get("error"):
                err_msg = (
                    resp_obj.get("error")
                    or (resp_obj.get("data") or {}).get("message")
                    or "Zoho Books create_bill failed"
                )
                raise ActionError(f"Zoho Books (Composio) error: {err_msg}")
            data_obj = resp_obj.get("data") if isinstance(resp_obj.get("data"), dict) else {}
            bill_obj = data_obj.get("bill") if isinstance(data_obj.get("bill"), dict) else data_obj
            ext_ref = str(
                (bill_obj or {}).get("bill_id")
                or (bill_obj or {}).get("bill_number")
                or bill_args["bill_number"]
            )
            return conn.id, ext_ref, {"ok": True, "bill": bill_obj, "composio": comp_res}

        async def _call(tok: TokenSet) -> dict[str, Any]:
            bill_payload = dict(payload)
            if not bill_payload.get("vendor_id"):
                try:
                    vendors = await connector.list_vendors(tok, organization_id=org_id)
                except (TokenExpired, RateLimited):
                    raise
                except ConnectorError:
                    vendors = None
                if vendors is not None:
                    resolved_vid = _pick_vendor_id(vendors)
                    if not resolved_vid and vendor_name_raw:
                        created = await connector.create_vendor(
                            tok,
                            organization_id=org_id,
                            contact_name=vendor_name_raw,
                            email=vendor_email,
                        )
                        contact_obj = (
                            created.get("contact")
                            if isinstance(created.get("contact"), dict)
                            else created
                        )
                        new_cid = (contact_obj or {}).get("contact_id")
                        if new_cid:
                            resolved_vid = str(new_cid)
                    if not resolved_vid:
                        raise _missing_vendor_error()
                    bill_payload["vendor_id"] = resolved_vid

            for attempt in range(2):
                try:
                    return await connector.create_bill(
                        tok,
                        organization_id=org_id,
                        bill_data=bill_payload,
                    )
                except RateLimited as exc:
                    if attempt == 0:
                        await asyncio.sleep(min(float(exc.retry_after or 1.0), 2.0))
                        continue
                    raise

        try:
            res = _run_async_action(_call(tokens))
        except TokenExpired as exc:
            if not tokens.refresh_token:
                raise ActionError("Zoho Books access token expired and no refresh token is stored.") from exc
            refreshed = _run_async_action(connector.refresh(tokens.refresh_token))
            enc_ct, enc_kid = crypto.encrypt(
                refreshed.to_dict(),
                tenant_id=conn.tenant_id,
                connection_id=conn.id,
                keyring=_keyring_from_settings(),
            )
            conn.credentials_ciphertext = enc_ct.encode("ascii")
            conn.credentials_key_id = enc_kid
            db.flush()
            res = _run_async_action(_call(refreshed))
        except (ConnectorError, RateLimited) as exc:
            raise ActionError(str(exc)) from exc

        bill_obj = res.get("bill") if isinstance(res.get("bill"), dict) else res
        ext_ref = str(
            (bill_obj or {}).get("bill_id")
            or (bill_obj or {}).get("bill_number")
            or payload.get("bill_number")
            or ""
        )
        return conn.id, ext_ref, {"ok": True, **res}

    @classmethod
    def _run_google_calendar(
        cls,
        db: Session,
        tenant_id: uuid.UUID,
        action_type: str,
        config: dict[str, Any],
        context: dict[str, Any] | None = None,
        department_id: uuid.UUID | None = None,
    ) -> tuple[uuid.UUID, str, dict[str, Any]]:
        if action_type != "google_calendar.create_event":
            raise ActionError(f"Unsupported Google Calendar action: {action_type}")
        conn = cls._active_connection(db, tenant_id, "google_calendar", department_id=department_id)
        if conn is None:
            scope_label = f"department {department_id}" if department_id else "company-wide scope"
            raise ActionError(
                f"No authorized Google Calendar connection found for {scope_label}. Cross-department fallback is prohibited."
            )
        token_dict = _decrypt_connection_tokens(conn, "Google Calendar")
        access_token = token_dict.get("access_token")
        if not access_token:
            raise ActionError("Google Calendar connection has no access token.")

        from datetime import timedelta

        default_start_dt = (datetime.now(UTC) + timedelta(days=1)).replace(
            hour=15, minute=0, second=0, microsecond=0
        )
        default_end_dt = default_start_dt + timedelta(minutes=30)

        calendar_id = str(config.get("calendar_id") or "primary")
        summary = str(
            config.get("summary")
            or config.get("title")
            or config.get("body")
            or "Coreflow Demo Meeting"
        ).strip()[:200]
        description = str(
            config.get("description")
            or cls._latest_agent_text(context or {})
            or ""
        ).strip()

        if str(access_token).startswith("composio_"):
            from app.services import composio_service

            if not composio_service.is_composio_configured():
                raise ActionError("Google Calendar Composio connection requires COMPOSIO_API_KEY.")
            scoped_uid = (
                f"{tenant_id}:dept:{department_id}" if department_id else str(tenant_id)
            )
            raw_start = (
                (config.get("start") or {}).get("dateTime")
                if isinstance(config.get("start"), dict)
                else (config.get("start_datetime") or config.get("start_time"))
            )
            start_iso = (
                str(raw_start).rstrip("Z")[:19]
                if raw_start
                else default_start_dt.strftime("%Y-%m-%dT%H:%M:%S")
            )
            comp_args: dict[str, Any] = {
                "calendar_id": calendar_id,
                "summary": summary,
                "start_datetime": start_iso,
                "event_duration_minutes": 30,
                "timezone": str(config.get("timezone") or "UTC"),
            }
            if description:
                comp_args["description"] = description[:2000]
            attendees = config.get("attendees")
            if not attendees:
                recovered_email = cls._recover_email_from_context(context)
                if recovered_email:
                    attendees = [recovered_email]
            if attendees:
                comp_args["attendees"] = (
                    [
                        a.get("email") if isinstance(a, dict) else str(a)
                        for a in attendees
                        if (a.get("email") if isinstance(a, dict) else a)
                    ]
                    if isinstance(attendees, list)
                    else [str(attendees)]
                )

            comp_res = composio_service.execute_tool(
                user_id=scoped_uid,
                tool_slug="GOOGLECALENDAR_CREATE_EVENT",
                arguments=comp_args,
            )
            inner_resp = (
                comp_res.get("response")
                if isinstance(comp_res, dict) and isinstance(comp_res.get("response"), dict)
                else {}
            )
            if isinstance(comp_res, dict) and (
                comp_res.get("result_type") == "failed"
                or comp_res.get("successful") is False
                or comp_res.get("error")
                or inner_resp.get("successful") is False
                or inner_resp.get("error")
            ):
                err_data = inner_resp.get("data") if isinstance(inner_resp.get("data"), dict) else {}
                err_msg = (
                    comp_res.get("error")
                    or inner_resp.get("error")
                    or err_data.get("message")
                    or str(comp_res)
                )
                raise ActionError(f"Google Calendar (Composio) error: {err_msg}")
            comp_data = (
                inner_resp.get("data")
                if isinstance(inner_resp.get("data"), dict)
                else {}
            )
            ext_id = str(comp_data.get("id") or f"composio_gcal_{uuid.uuid4().hex[:10]}")
            return conn.id, ext_id, {
                "ok": True,
                "id": ext_id,
                "summary": summary,
                "start_datetime": start_iso,
                "htmlLink": comp_data.get("htmlLink"),
                "composio": comp_res,
            }

        start = config.get("start") or {"dateTime": config.get("start_time") or default_start_dt.isoformat()}
        end = config.get("end") or {"dateTime": config.get("end_time") or default_end_dt.isoformat()}
        body: dict[str, Any] = {"summary": summary, "start": start, "end": end}
        if description:
            body["description"] = description
        if config.get("attendees"):
            body["attendees"] = config["attendees"]

        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                f"https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events",
                headers={"Authorization": f"Bearer {access_token}"},
                json=body,
            )
        if resp.status_code >= 400:
            raise ActionError(f"Google Calendar API error ({resp.status_code}): {resp.text[:200]}")
        data = resp.json() if resp.content else {}
        ext_id = str(data.get("id") or f"gcal_{uuid.uuid4().hex[:10]}")
        return conn.id, ext_id, {"ok": True, "id": ext_id, "htmlLink": data.get("htmlLink")}

    @classmethod
    def _run_google_drive(
        cls,
        db: Session,
        tenant_id: uuid.UUID,
        action_type: str,
        config: dict[str, Any],
        department_id: uuid.UUID | None = None,
    ) -> tuple[uuid.UUID, str, dict[str, Any]]:
        if action_type != "google_drive.upload_file":
            raise ActionError(f"Unsupported Google Drive action: {action_type}")
        conn = cls._active_connection(db, tenant_id, "google_drive", department_id=department_id)
        if conn is None:
            scope_label = f"department {department_id}" if department_id else "company-wide scope"
            raise ActionError(
                f"No authorized Google Drive connection found for {scope_label}. Cross-department fallback is prohibited."
            )
        token_dict = _decrypt_connection_tokens(conn, "Google Drive")
        access_token = token_dict.get("access_token")
        if not access_token:
            raise ActionError("Google Drive connection has no access token.")
        name = str(config.get("name") or config.get("filename") or "document.txt")
        mime_type = str(config.get("mime_type") or "text/plain")
        content = str(config.get("content") or "")
        metadata: dict[str, Any] = {"name": name, "mimeType": mime_type}
        if config.get("folder_id"):
            metadata["parents"] = [str(config["folder_id"])]

        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
                headers={"Authorization": f"Bearer {access_token}"},
                files={
                    "metadata": ("metadata", json.dumps(metadata), "application/json"),
                    "file": (name, content.encode("utf-8"), mime_type),
                },
            )
        if resp.status_code >= 400:
            raise ActionError(f"Google Drive API error ({resp.status_code}): {resp.text[:200]}")
        data = resp.json() if resp.content else {}
        ext_id = str(data.get("id") or f"gdrive_{uuid.uuid4().hex[:10]}")
        return conn.id, ext_id, {"ok": True, "id": ext_id, "name": data.get("name") or name}

    @classmethod
    def _run_linkedin(
        cls,
        db: Session,
        tenant_id: uuid.UUID,
        action_type: str,
        config: dict[str, Any],
        context: dict[str, Any],
        department_id: uuid.UUID | None = None,
    ) -> tuple[uuid.UUID | None, str | None, dict[str, Any]]:
        if action_type != "linkedin.create_post":
            raise ActionError(f"Unsupported LinkedIn action: {action_type}")
        conn = cls._active_connection(db, tenant_id, "linkedin", department_id=department_id)
        if not conn:
            raise ActionError("No authorized LinkedIn connection found for this department.")
        from app.services import composio_service

        if not composio_service.is_composio_configured():
            raise ActionError("LinkedIn Composio connection requires COMPOSIO_API_KEY.")

        post_text = str(
            config.get("text")
            or config.get("commentary")
            or config.get("body")
            or cls._latest_agent_text(context)
            or ""
        ).strip()
        if not post_text:
            raise ActionError("LinkedIn post text cannot be empty.")

        composio_uid = (
            f"{tenant_id}:dept:{conn.department_id}" if conn.department_id else str(tenant_id)
        )
        author_urn = str(config.get("author") or "").strip()
        if not author_urn:
            try:
                me_res = composio_service.execute_tool(
                    user_id=composio_uid,
                    tool_slug="LINKEDIN_GET_MY_INFO",
                    arguments={},
                )
                me_data = (me_res.get("response") or {}).get("data") or {}
                sub = me_data.get("sub") or me_data.get("id") or me_data.get("author_id")
                if sub:
                    sub_str = str(sub).strip()
                    author_urn = (
                        sub_str if sub_str.startswith("urn:li:") else f"urn:li:person:{sub_str}"
                    )
            except Exception as exc:
                logger.warning("Could not auto-resolve LinkedIn author URN: %s", exc)

        args: dict[str, Any] = {
            "commentary": post_text[:3000],
            "visibility": str(config.get("visibility") or "PUBLIC").upper(),
        }
        if author_urn:
            args["author"] = author_urn

        res = composio_service.execute_tool(
            user_id=composio_uid,
            tool_slug="LINKEDIN_CREATE_LINKED_IN_POST",
            arguments=args,
        )
        resp = res.get("response") or {}
        if res.get("error") or resp.get("error") or resp.get("successful") is False:
            raise ActionError(f"LinkedIn post failed: {resp.get('error') or res.get('error')}")
        data = resp.get("data") or {}
        ext_id = str(data.get("id") or data.get("post_id") or f"li_{uuid.uuid4().hex[:10]}")
        return conn.id, ext_id, {"ok": True, "provider": "linkedin", "post_id": ext_id, "preview": post_text[:180]}

    @classmethod
    def _ensure_social_video_url(
        cls,
        tenant_id: uuid.UUID,
        department_id: uuid.UUID | None,
        post_text: str,
        explicit_video_url: Any = None,
    ) -> str:
        url = str(explicit_video_url or "").strip()
        if url:
            return url
        from app.services.social_video import generate_social_reel_mp4
        from app.services.supabase_storage import upload_social_video_and_get_url

        mp4_bytes = generate_social_reel_mp4(post_text)
        return upload_social_video_and_get_url(
            tenant_id=tenant_id,
            department_id=department_id,
            filename="social_reel.mp4",
            data=mp4_bytes,
        )

    @classmethod
    def _resolve_uploaded_social_video(
        cls,
        db: Session,
        *,
        tenant_id: uuid.UUID,
        department_id: uuid.UUID | None,
        platform: str,
        config: dict[str, Any],
    ) -> Any:
        from app.db.enums import SocialVideoStatus
        from app.db.models.social_video import SocialVideo

        if department_id is None:
            raise ActionError("Uploaded social videos require a department-scoped workflow.")

        selection_mode = str(
            config.get("selection_mode")
            or ("specific" if config.get("video_id") else "next_unpublished")
        ).strip().lower()

        if selection_mode == "specific":
            raw_vid = str(config.get("video_id") or "").strip()
            if not raw_vid:
                raise ActionError("selection_mode='specific' requires a 'video_id'.")
            try:
                vid_uuid = uuid.UUID(raw_vid)
            except ValueError as exc:
                raise ActionError("Invalid 'video_id' format.") from exc
            video = db.scalar(
                select(SocialVideo)
                .where(
                    SocialVideo.tenant_id == tenant_id,
                    SocialVideo.department_id == department_id,
                    SocialVideo.id == vid_uuid,
                    SocialVideo.status == SocialVideoStatus.READY,
                )
                .with_for_update()
            )
            if video is None:
                raise ActionError("Selected uploaded video was not found or has been deleted.")
            return video

        if selection_mode == "next_unpublished":
            return db.scalar(
                select(SocialVideo)
                .where(
                    SocialVideo.tenant_id == tenant_id,
                    SocialVideo.department_id == department_id,
                    SocialVideo.status == SocialVideoStatus.READY,
                    ~SocialVideo.published_platforms.has_key(platform),
                )
                .order_by(SocialVideo.created_at.asc())
                .limit(1)
                .with_for_update(skip_locked=True)
            )

        raise ActionError(f"Unsupported selection_mode '{selection_mode}'. Use 'specific' or 'next_unpublished'.")

    @classmethod
    def _prepare_uploaded_social_video_url(cls, video: Any, platform: str) -> str:
        from app.services.social_video_validator import VideoProbeResult, validate_video_for_platform
        from app.services.supabase_storage import StorageUploadError, create_signed_storage_url

        settings = get_settings()
        probe = VideoProbeResult(
            container="mp4",
            video_codec=str(video.video_codec),
            audio_codec=video.audio_codec,
            width=int(video.width),
            height=int(video.height),
            duration_seconds=float(video.duration_seconds),
        )
        is_valid, errors = validate_video_for_platform(probe, int(video.size_bytes), platform, settings)
        if not is_valid:
            raise DefinitePrePublishError(
                f"Uploaded video '{video.filename}' is not valid for {platform}: {'; '.join(errors)}"
            )

        ttl = int(settings.social_video_signed_url_ttl_seconds)
        try:
            signed_url = create_signed_storage_url(video.storage_path, expires_in=ttl)
        except StorageUploadError as exc:
            msg = str(exc).lower()
            if "404" in msg or "400" in msg or "not found" in msg or "missing" in msg:
                raise DefinitePrePublishError(
                    "Uploaded video file is missing from storage; please re-upload."
                ) from exc
            raise DefinitePrePublishError(f"Could not access uploaded video in storage: {exc}") from exc
        if not signed_url:
            raise DefinitePrePublishError("Uploaded video file is missing from storage; please re-upload.")
        return signed_url

    @classmethod
    def _commit_and_restore_rls(cls, db: Session, tenant_id: uuid.UUID) -> None:
        """Commit a short claim transaction so FOR UPDATE locks are released before network I/O."""
        if hasattr(db, "commit"):
            db.commit()
        if isinstance(db, Session):
            from app.db.rls import set_rls_context

            set_rls_context(db, tenant_id=tenant_id)

    @classmethod
    def _claim_social_video_for_publish(
        cls,
        db: Session,
        *,
        tenant_id: uuid.UUID,
        video: Any,
        platform: str,
        run_id: uuid.UUID,
        force_republish: bool,
    ) -> None:
        now = datetime.now(UTC)
        existing = dict(video.published_platforms) if isinstance(video.published_platforms, dict) else {}
        prev = existing.get(platform)
        if isinstance(prev, dict) and prev.get("status") == "publishing":
            exp_raw = prev.get("claim_expires_at")
            exp_dt = None
            if isinstance(exp_raw, str):
                try:
                    exp_dt = datetime.fromisoformat(exp_raw)
                except ValueError:
                    exp_dt = None
            if exp_dt is not None and exp_dt > now:
                # NEVER override an active (unexpired) claim, even if force_republish=True.
                raise ActionError(
                    f"Video '{video.filename}' is currently being published to {platform} by another run."
                )
            if not force_republish:
                raise ActionError(
                    f"Previous publish attempt for '{video.filename}' on {platform} did not confirm completion "
                    f"(status=publishing expired). Verify on {platform} and re-run with force_republish=true if not posted."
                )

        settings = get_settings()
        claim_ttl = max(180, int(settings.instagram_container_poll_timeout_seconds) + 120)
        existing[platform] = {
            "status": "publishing",
            "run_id": str(run_id),
            "claimed_at": now.isoformat(),
            "claim_expires_at": (now + timedelta(seconds=claim_ttl)).isoformat(),
        }
        video.published_platforms = existing
        db.flush()
        cls._commit_and_restore_rls(db, tenant_id)

    @classmethod
    def _release_social_video_claim(
        cls,
        db: Session,
        *,
        tenant_id: uuid.UUID,
        department_id: uuid.UUID | None,
        video: Any,
        platform: str,
        run_id: uuid.UUID,
    ) -> None:
        from app.db.models.social_video import SocialVideo

        target = video
        if isinstance(db, Session) and department_id is not None:
            fresh = db.scalar(
                select(SocialVideo)
                .where(
                    SocialVideo.tenant_id == tenant_id,
                    SocialVideo.department_id == department_id,
                    SocialVideo.id == video.id,
                )
                .with_for_update()
            )
            if fresh is not None:
                target = fresh
        existing = dict(target.published_platforms) if isinstance(target.published_platforms, dict) else {}
        entry = existing.get(platform)
        if isinstance(entry, dict) and entry.get("status") == "publishing" and entry.get("run_id") == str(run_id):
            existing.pop(platform, None)
            target.published_platforms = existing
            db.flush()

    @classmethod
    def _record_social_video_published(
        cls,
        db: Session,
        *,
        tenant_id: uuid.UUID,
        department_id: uuid.UUID | None,
        video: Any,
        platform: str,
        post_id: str,
        run_id: uuid.UUID | None,
    ) -> None:
        from app.db.models.audit_log import AuditLog
        from app.db.models.social_video import SocialVideo

        target = video
        if isinstance(db, Session) and department_id is not None:
            fresh = db.scalar(
                select(SocialVideo)
                .where(
                    SocialVideo.tenant_id == tenant_id,
                    SocialVideo.department_id == department_id,
                    SocialVideo.id == video.id,
                )
                .with_for_update()
            )
            if fresh is not None:
                target = fresh

        now = datetime.now(UTC)
        existing = dict(target.published_platforms) if isinstance(target.published_platforms, dict) else {}
        existing[platform] = {
            "status": "published",
            "post_id": post_id,
            "published_at": now.isoformat(),
            "run_id": str(run_id) if run_id else None,
        }
        target.published_platforms = existing
        target.last_published_at = now
        db.add(
            AuditLog(
                tenant_id=tenant_id,
                actor_user_id=None,
                action="social_video.published",
                entity_type="social_video",
                entity_id=str(target.id),
                details={
                    "department_id": str(department_id) if department_id else None,
                    "platform": platform,
                    "post_id": post_id,
                    "run_id": str(run_id) if run_id else None,
                },
            )
        )
        db.flush()

    @classmethod
    def _best_effort_reconcile_published_post(
        cls,
        *,
        tenant_id: uuid.UUID,
        department_id: uuid.UUID | None,
        video_id: uuid.UUID,
        platform: str,
        post_id: str,
        run_id: uuid.UUID | None,
        run_step_id: uuid.UUID | None = None,
        connection_id: uuid.UUID | None = None,
        action_type: str | None = None,
        idempotency_key: str | None = None,
    ) -> bool:
        """Best-effort separate DB transaction when external publish succeeded but main finalize failed."""
        from app.db.models.audit_log import AuditLog
        from app.db.models.social_video import SocialVideo
        from app.db.rls import set_rls_context
        from app.db.session import get_session_factory

        try:
            with get_session_factory()() as sep_db, sep_db.begin():
                set_rls_context(sep_db, tenant_id=tenant_id)
                now = datetime.now(UTC)
                vid = sep_db.scalar(
                    select(SocialVideo)
                    .where(
                        SocialVideo.tenant_id == tenant_id,
                        SocialVideo.id == video_id,
                    )
                    .with_for_update()
                )
                if vid is not None:
                    existing = dict(vid.published_platforms) if isinstance(vid.published_platforms, dict) else {}
                    existing[platform] = {
                        "status": "published",
                        "post_id": post_id,
                        "published_at": now.isoformat(),
                        "run_id": str(run_id) if run_id else None,
                        "reconciled": True,
                    }
                    vid.published_platforms = existing
                    vid.last_published_at = now
                if idempotency_key and action_type and run_id is not None:
                    safe_resp = {
                        "ok": True,
                        "provider": platform,
                        "post_id": post_id,
                        "video_id": str(video_id),
                        "video_source": "uploaded",
                        "reconciled": True,
                    }
                    existing_log = sep_db.scalar(
                        select(ActionLog).where(
                            ActionLog.tenant_id == tenant_id,
                            ActionLog.idempotency_key == idempotency_key,
                        )
                    )
                    if existing_log is not None:
                        existing_log.status = ActionStatus.SUCCEEDED
                        existing_log.external_ref = post_id
                        existing_log.response = safe_resp
                        existing_log.error = None
                        existing_log.executed_at = now
                    else:
                        sep_db.add(
                            ActionLog(
                                tenant_id=tenant_id,
                                run_id=run_id,
                                run_step_id=run_step_id,
                                connection_id=connection_id,
                                action_type=action_type,
                                idempotency_key=idempotency_key,
                                status=ActionStatus.SUCCEEDED,
                                request={"video_id": str(video_id), "platform": platform},
                                response=safe_resp,
                                external_ref=post_id,
                                attempts=1,
                                error=None,
                                executed_at=now,
                            )
                        )
                sep_db.add(
                    AuditLog(
                        tenant_id=tenant_id,
                        actor_user_id=None,
                        action="social_video.published_reconciled",
                        entity_type="social_video",
                        entity_id=str(video_id),
                        details={
                            "department_id": str(department_id) if department_id else None,
                            "platform": platform,
                            "post_id": post_id,
                            "run_id": str(run_id) if run_id else None,
                        },
                    )
                )
            return True
        except Exception as rec_exc:  # noqa: BLE001
            logger.error(
                "Best-effort reconciliation failed for published social video: "
                "tenant_id=%s department_id=%s video_id=%s platform=%s post_id=%s run_id=%s err=%s",
                tenant_id,
                department_id,
                video_id,
                platform,
                post_id,
                run_id,
                type(rec_exc).__name__,
            )
            return False

    @classmethod
    def _finalize_uploaded_social_publish(
        cls,
        db: Session,
        *,
        tenant_id: uuid.UUID,
        department_id: uuid.UUID | None,
        video: Any,
        platform: str,
        post_id: str,
        run_id: uuid.UUID | None,
        run_step_id: uuid.UUID | None = None,
        connection_id: uuid.UUID | None = None,
        action_type: str | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        try:
            cls._record_social_video_published(
                db,
                tenant_id=tenant_id,
                department_id=department_id,
                video=video,
                platform=platform,
                post_id=post_id,
                run_id=run_id,
            )
        except Exception as exc:
            logger.error(
                "Social video published externally but DB finalize failed: "
                "tenant_id=%s department_id=%s video_id=%s platform=%s post_id=%s run_id=%s err=%s",
                tenant_id,
                department_id,
                video.id,
                platform,
                post_id,
                run_id,
                type(exc).__name__,
            )
            reconciled = cls._best_effort_reconcile_published_post(
                tenant_id=tenant_id,
                department_id=department_id,
                video_id=video.id,
                platform=platform,
                post_id=post_id,
                run_id=run_id,
                run_step_id=run_step_id,
                connection_id=connection_id,
                action_type=action_type,
                idempotency_key=idempotency_key,
            )
            if not reconciled:
                raise ActionError(
                    f"Post was published to {platform} (post_id={post_id}) but finalizing the local record failed; "
                    "verify on platform and reconcile manually."
                ) from exc

    @classmethod
    def _extract_instagram_status_code(cls, st_res: Any) -> tuple[str, list[str]]:
        """Tolerantly extract Instagram container status_code from Composio response shapes."""
        if not isinstance(st_res, dict):
            return "", []
        st_resp = st_res.get("response") if isinstance(st_res.get("response"), dict) else st_res
        candidates: list[dict[str, Any]] = []
        if isinstance(st_resp.get("data"), dict):
            candidates.append(st_resp["data"])
            if isinstance(st_resp["data"].get("data"), dict):
                candidates.append(st_resp["data"]["data"])
        candidates.append(st_resp)
        for obj in candidates:
            for key in ("status_code", "status", "media_status"):
                val = obj.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip().upper(), sorted(str(k) for k in obj.keys())
        top_keys = sorted(str(k) for k in (candidates[0].keys() if candidates else []))
        return "", top_keys

    @classmethod
    def _poll_instagram_container_status(
        cls,
        composio_service: Any,
        *,
        composio_uid: str,
        creation_id: str,
    ) -> None:
        settings = get_settings()
        timeout_s = max(1, int(settings.instagram_container_poll_timeout_seconds))
        interval_s = max(0.01, float(settings.instagram_container_poll_interval_seconds))
        deadline = time.monotonic() + timeout_s
        poll_attempts = 0
        missing_key_attempts = 0

        while True:
            poll_attempts += 1
            st_res = composio_service.execute_tool(
                user_id=composio_uid,
                tool_slug="INSTAGRAM_GET_POST_STATUS",
                arguments={"creation_id": creation_id},
            )
            st_resp = st_res.get("response") or {}
            if st_res.get("error") or st_resp.get("error") or st_resp.get("successful") is False:
                raise DefinitePrePublishError(
                    f"Instagram container status check failed: {st_resp.get('error') or st_res.get('error')}"
                )
            code, seen_keys = cls._extract_instagram_status_code(st_res)
            if not code:
                missing_key_attempts += 1
                logger.warning(
                    "INSTAGRAM_GET_POST_STATUS response missing expected status_code key "
                    "(attempt=%d, keys=%s); treating as IN_PROGRESS until timeout.",
                    poll_attempts,
                    seen_keys,
                )
            if code in ("FINISHED", "PUBLISHED"):
                return
            if code in ("ERROR", "EXPIRED"):
                raise DefinitePrePublishError(
                    f"Instagram Reels container processing failed (status={code}, attempts={poll_attempts})."
                )
            if time.monotonic() >= deadline:
                raise DefinitePrePublishError(
                    f"Timed out after {timeout_s}s waiting for Instagram Reels container to finish processing "
                    f"(attempts={poll_attempts}, missing_status_key_attempts={missing_key_attempts})."
                )
            time.sleep(min(interval_s, max(0.0, deadline - time.monotonic())))

    @classmethod
    def _run_facebook(
        cls,
        db: Session,
        tenant_id: uuid.UUID,
        action_type: str,
        config: dict[str, Any],
        context: dict[str, Any],
        department_id: uuid.UUID | None = None,
        *,
        resolved_video: Any = None,
        run_id: uuid.UUID | None = None,
        run_step_id: uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[uuid.UUID | None, str | None, dict[str, Any]]:
        if action_type != "facebook.create_post":
            raise ActionError(f"Unsupported Facebook action: {action_type}")
        conn = cls._active_connection(db, tenant_id, "facebook", department_id=department_id)
        if not conn:
            raise ActionError("No authorized Facebook connection found for this department.")
        from app.services import composio_service

        if not composio_service.is_composio_configured():
            raise ActionError("Facebook Composio connection requires COMPOSIO_API_KEY.")

        message = str(
            config.get("message")
            or config.get("text")
            or config.get("body")
            or cls._latest_agent_text(context)
            or ""
        ).strip()
        if not message:
            raise ActionError("Facebook post message cannot be empty.")

        composio_uid = (
            f"{tenant_id}:dept:{conn.department_id}" if conn.department_id else str(tenant_id)
        )
        page_id = str(config.get("page_id") or "").strip()
        if not page_id:
            try:
                pages_res = composio_service.execute_tool(
                    user_id=composio_uid,
                    tool_slug="FACEBOOK_LIST_MANAGED_PAGES",
                    arguments={},
                )
                pages_data = (pages_res.get("response") or {}).get("data") or {}
                pages = pages_data.get("data") or pages_data.get("pages") or []
                if isinstance(pages, list) and pages and isinstance(pages[0], dict):
                    page_id = str(pages[0].get("id") or "").strip()
            except Exception as exc:
                logger.warning("Could not auto-resolve Facebook page_id: %s", exc)

        video_source = str(config.get("video_source") or "ai_generated").strip().lower()
        if video_source == "uploaded":
            if resolved_video is None:
                resolved_video = cls._resolve_uploaded_social_video(
                    db,
                    tenant_id=tenant_id,
                    department_id=department_id or conn.department_id,
                    platform="facebook",
                    config=config,
                )
            if resolved_video is None:
                return conn.id, None, {
                    "ok": True,
                    "skipped": True,
                    "status": "skipped: no unpublished uploaded videos in queue",
                    "message": "skipped: no unpublished uploaded videos in queue",
                    "provider": "facebook",
                    "video_source": "uploaded",
                }
            signed_url = cls._prepare_uploaded_social_video_url(resolved_video, "facebook")
            video_args: dict[str, Any] = {
                "description": message[:5000],
                "file_url": signed_url,
            }
            if page_id:
                video_args["page_id"] = page_id
            res = composio_service.execute_tool(
                user_id=composio_uid,
                tool_slug="FACEBOOK_CREATE_VIDEO_POST",
                arguments=video_args,
            )
            resp = res.get("response") or {}
            if res.get("error") or resp.get("error") or resp.get("successful") is False:
                raise DefinitePrePublishError(
                    f"Facebook video post failed: {resp.get('error') or res.get('error')}"
                )
            data = resp.get("data") or {}
            ext_id = str(data.get("id") or data.get("post_id") or f"fb_{uuid.uuid4().hex[:10]}")
            cls._finalize_uploaded_social_publish(
                db,
                tenant_id=tenant_id,
                department_id=department_id or conn.department_id,
                video=resolved_video,
                platform="facebook",
                post_id=ext_id,
                run_id=run_id,
                run_step_id=run_step_id,
                connection_id=conn.id,
                action_type=action_type,
                idempotency_key=idempotency_key,
            )
            return conn.id, ext_id, {
                "ok": True,
                "provider": "facebook",
                "post_id": ext_id,
                "video_id": str(resolved_video.id),
                "video_source": "uploaded",
                "media_type": "video",
                "preview": message[:180],
            }

        wants_video = (
            str(config.get("post_type") or "").strip().lower() == "video"
            or bool(config.get("auto_generate_video"))
            or bool(str(config.get("video_url") or "").strip())
        )
        video_url: str | None = None
        if wants_video:
            video_url = cls._ensure_social_video_url(
                tenant_id, conn.department_id, message, config.get("video_url")
            )
            video_args = {
                "description": message[:5000],
                "file_url": video_url,
            }
            if page_id:
                video_args["page_id"] = page_id
            res = composio_service.execute_tool(
                user_id=composio_uid,
                tool_slug="FACEBOOK_CREATE_VIDEO_POST",
                arguments=video_args,
            )
            resp = res.get("response") or {}
            if res.get("error") or resp.get("error") or resp.get("successful") is False:
                # Fallback to standard Page post attaching the generated video URL
                fallback_args: dict[str, Any] = {"message": message[:5000], "link": video_url}
                if page_id:
                    fallback_args["page_id"] = page_id
                res = composio_service.execute_tool(
                    user_id=composio_uid,
                    tool_slug="FACEBOOK_CREATE_POST",
                    arguments=fallback_args,
                )
                resp = res.get("response") or {}
        else:
            args: dict[str, Any] = {"message": message[:5000]}
            if page_id:
                args["page_id"] = page_id
            if config.get("link"):
                args["link"] = str(config["link"]).strip()
            res = composio_service.execute_tool(
                user_id=composio_uid,
                tool_slug="FACEBOOK_CREATE_POST",
                arguments=args,
            )
            resp = res.get("response") or {}

        if res.get("error") or resp.get("error") or resp.get("successful") is False:
            raise ActionError(f"Facebook post failed: {resp.get('error') or res.get('error')}")
        data = resp.get("data") or {}
        ext_id = str(data.get("id") or data.get("post_id") or f"fb_{uuid.uuid4().hex[:10]}")
        out_payload: dict[str, Any] = {
            "ok": True,
            "provider": "facebook",
            "post_id": ext_id,
            "media_type": "video" if wants_video else "text",
            "preview": message[:180],
        }
        if video_url:
            out_payload["video_url"] = video_url
        return conn.id, ext_id, out_payload

    @classmethod
    def _run_instagram(
        cls,
        db: Session,
        tenant_id: uuid.UUID,
        action_type: str,
        config: dict[str, Any],
        context: dict[str, Any],
        department_id: uuid.UUID | None = None,
        *,
        resolved_video: Any = None,
        run_id: uuid.UUID | None = None,
        run_step_id: uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[uuid.UUID | None, str | None, dict[str, Any]]:
        if action_type != "instagram.create_post":
            raise ActionError(f"Unsupported Instagram action: {action_type}")
        conn = cls._active_connection(db, tenant_id, "instagram", department_id=department_id)
        if not conn:
            raise ActionError("No authorized Instagram connection found for this department.")
        from app.services import composio_service

        if not composio_service.is_composio_configured():
            raise ActionError("Instagram Composio connection requires COMPOSIO_API_KEY.")

        caption = str(
            config.get("caption")
            or config.get("text")
            or config.get("body")
            or cls._latest_agent_text(context)
            or ""
        ).strip()
        if not caption:
            raise ActionError("Instagram caption cannot be empty.")

        composio_uid = (
            f"{tenant_id}:dept:{conn.department_id}" if conn.department_id else str(tenant_id)
        )
        ig_user_id = str(config.get("ig_user_id") or "").strip()
        if not ig_user_id:
            try:
                info_res = composio_service.execute_tool(
                    user_id=composio_uid,
                    tool_slug="INSTAGRAM_GET_USER_INFO",
                    arguments={},
                )
                info_data = (info_res.get("response") or {}).get("data") or {}
                ig_user_id = str(info_data.get("id") or info_data.get("ig_user_id") or "").strip()
            except Exception as exc:
                logger.warning("Could not auto-resolve Instagram ig_user_id: %s", exc)

        video_source = str(config.get("video_source") or "ai_generated").strip().lower()
        if video_source == "uploaded":
            if resolved_video is None:
                resolved_video = cls._resolve_uploaded_social_video(
                    db,
                    tenant_id=tenant_id,
                    department_id=department_id or conn.department_id,
                    platform="instagram",
                    config=config,
                )
            if resolved_video is None:
                return conn.id, None, {
                    "ok": True,
                    "skipped": True,
                    "status": "skipped: no unpublished uploaded videos in queue",
                    "message": "skipped: no unpublished uploaded videos in queue",
                    "provider": "instagram",
                    "video_source": "uploaded",
                }
            signed_url = cls._prepare_uploaded_social_video_url(resolved_video, "instagram")
            container_args: dict[str, Any] = {
                "caption": caption[:2200],
                "media_type": "REELS",
                "video_url": signed_url,
            }
            if ig_user_id:
                container_args["ig_user_id"] = ig_user_id
            c_res = composio_service.execute_tool(
                user_id=composio_uid,
                tool_slug="INSTAGRAM_CREATE_MEDIA_CONTAINER",
                arguments=container_args,
            )
            c_resp = c_res.get("response") or {}
            if c_res.get("error") or c_resp.get("error") or c_resp.get("successful") is False:
                raise DefinitePrePublishError(
                    f"Instagram media container failed: {c_resp.get('error') or c_res.get('error')}"
                )
            c_data = c_resp.get("data") or {}
            creation_id = str(c_data.get("id") or c_data.get("creation_id") or "").strip()
            if not creation_id:
                raise DefinitePrePublishError("Instagram media container did not return a creation_id.")

            cls._poll_instagram_container_status(
                composio_service,
                composio_uid=composio_uid,
                creation_id=creation_id,
            )

            pub_args: dict[str, Any] = {"creation_id": creation_id}
            if ig_user_id:
                pub_args["ig_user_id"] = ig_user_id
            p_res = composio_service.execute_tool(
                user_id=composio_uid,
                tool_slug="INSTAGRAM_CREATE_POST",
                arguments=pub_args,
            )
            p_resp = p_res.get("response") or {}
            if p_res.get("error") or p_resp.get("error") or p_resp.get("successful") is False:
                raise DefinitePrePublishError(
                    f"Instagram publish failed: {p_resp.get('error') or p_res.get('error')}"
                )
            p_data = p_resp.get("data") or {}
            ext_id = str(p_data.get("id") or creation_id or f"ig_{uuid.uuid4().hex[:10]}")
            cls._finalize_uploaded_social_publish(
                db,
                tenant_id=tenant_id,
                department_id=department_id or conn.department_id,
                video=resolved_video,
                platform="instagram",
                post_id=ext_id,
                run_id=run_id,
                run_step_id=run_step_id,
                connection_id=conn.id,
                action_type=action_type,
                idempotency_key=idempotency_key,
            )
            return conn.id, ext_id, {
                "ok": True,
                "provider": "instagram",
                "post_id": ext_id,
                "video_id": str(resolved_video.id),
                "video_source": "uploaded",
                "media_type": "REELS",
                "preview": caption[:180],
            }

        image_url = str(config.get("image_url") or "").strip()
        wants_video = (
            str(config.get("media_type") or "").strip().upper() == "REELS"
            or bool(config.get("auto_generate_video"))
            or bool(str(config.get("video_url") or "").strip())
            or not image_url
        )

        container_args = {"caption": caption[:2200]}
        if ig_user_id:
            container_args["ig_user_id"] = ig_user_id

        video_url: str | None = None
        if wants_video:
            video_url = cls._ensure_social_video_url(
                tenant_id, conn.department_id, caption, config.get("video_url")
            )
            container_args["media_type"] = "REELS"
            container_args["video_url"] = video_url
        else:
            container_args["image_url"] = image_url

        c_res = composio_service.execute_tool(
            user_id=composio_uid,
            tool_slug="INSTAGRAM_CREATE_MEDIA_CONTAINER",
            arguments=container_args,
        )
        c_resp = c_res.get("response") or {}
        if c_res.get("error") or c_resp.get("error") or c_resp.get("successful") is False:
            raise ActionError(
                f"Instagram media container failed: {c_resp.get('error') or c_res.get('error')}"
            )
        c_data = c_resp.get("data") or {}
        creation_id = str(c_data.get("id") or c_data.get("creation_id") or "").strip()

        pub_args = {"creation_id": creation_id}
        if ig_user_id:
            pub_args["ig_user_id"] = ig_user_id
        p_res = composio_service.execute_tool(
            user_id=composio_uid,
            tool_slug="INSTAGRAM_CREATE_POST",
            arguments=pub_args,
        )
        p_resp = p_res.get("response") or {}
        if p_res.get("error") or p_resp.get("error") or p_resp.get("successful") is False:
            raise ActionError(
                f"Instagram publish failed: {p_resp.get('error') or p_res.get('error')}"
            )
        p_data = p_resp.get("data") or {}
        ext_id = str(p_data.get("id") or creation_id or f"ig_{uuid.uuid4().hex[:10]}")
        out_payload = {
            "ok": True,
            "provider": "instagram",
            "post_id": ext_id,
            "media_type": "REELS" if wants_video else "IMAGE",
            "preview": caption[:180],
        }
        if video_url:
            out_payload["video_url"] = video_url
        return conn.id, ext_id, out_payload

    _APPROVED_COMPOSIO_TOOLKIT_PREFIXES = frozenset({
        "GMAIL_",
        "GOOGLEDRIVE_",
        "GOOGLECALENDAR_",
        "GOOGLESHEETS_",
        "SLACK_",
        "HUBSPOT_",
        "LINKEDIN_",
        "FACEBOOK_",
        "INSTAGRAM_",
    })

    _DESTRUCTIVE_COMPOSIO_VERBS = ("DELETE", "TRASH", "REMOVE", "PURGE", "DESTROY", "ERASE", "EMPTY")

    @classmethod
    def is_composio_tool_destructive(cls, tool_slug: str) -> bool:
        words = set((tool_slug or "").strip().upper().split("_"))
        return any(verb in words for verb in cls._DESTRUCTIVE_COMPOSIO_VERBS)

    _COMPOSIO_PREFIX_TO_PROVIDER = {
        "GMAIL_": "gmail",
        "GOOGLEDRIVE_": "google_drive",
        "GOOGLECALENDAR_": "google_calendar",
        "GOOGLESHEETS_": "google_sheets",
        "SLACK_": "slack",
        "HUBSPOT_": "hubspot",
        "LINKEDIN_": "linkedin",
        "FACEBOOK_": "facebook",
        "INSTAGRAM_": "instagram",
    }

    @classmethod
    def composio_provider_for_tool(cls, tool_slug: str) -> str | None:
        upper = (tool_slug or "").strip().upper()
        for prefix, provider in cls._COMPOSIO_PREFIX_TO_PROVIDER.items():
            if upper.startswith(prefix):
                return provider
        return None

    @classmethod
    def is_composio_tool_allowed(cls, tool_slug: str) -> bool:
        upper = (tool_slug or "").strip().upper()
        if cls.is_composio_tool_destructive(upper):
            return False
        return any(upper.startswith(prefix) for prefix in cls._APPROVED_COMPOSIO_TOOLKIT_PREFIXES)

    @classmethod
    def dispatch(
        cls,
        db: Session,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        run_step_id: uuid.UUID | None,
        action_type: str,
        config: dict[str, Any],
        context: dict[str, Any],
        department_id: uuid.UUID | None = None,
    ) -> ActionResult:
        provider = config.get("provider") or (
            "google_sheets"
            if action_type.startswith("sheets.")
            else (
                "hubspot"
                if action_type.startswith("hubspot.")
                else (
                    "zoho_books"
                    if action_type.startswith("zoho_books.")
                    else (
                        "google_calendar"
                        if action_type.startswith("google_calendar.")
                        else (
                            "google_drive"
                            if action_type.startswith("google_drive.")
                            else (
                                "linkedin"
                                if action_type.startswith("linkedin.")
                                else (
                                    "facebook"
                                    if action_type.startswith("facebook.")
                                    else (
                                        "instagram"
                                        if action_type.startswith("instagram.")
                                        else ("slack" if "slack" in action_type else "email")
                                    )
                                )
                            )
                        )
                    )
                )
            )
        )

        resolved_social_video: Any = None
        is_uploaded_social = (
            provider in ("facebook", "instagram")
            and str(config.get("video_source") or "ai_generated").strip().lower() == "uploaded"
        )
        if is_uploaded_social:
            try:
                resolved_social_video = cls._resolve_uploaded_social_video(
                    db,
                    tenant_id=tenant_id,
                    department_id=department_id,
                    platform=provider,
                    config=config,
                )
            except ActionError as exc:
                return ActionResult(
                    success=False,
                    action_type=action_type,
                    error=str(exc),
                )
            if resolved_social_video is None:
                return ActionResult(
                    success=True,
                    action_type=action_type,
                    response_data={
                        "ok": True,
                        "skipped": True,
                        "status": "skipped: no unpublished uploaded videos in queue",
                        "message": "skipped: no unpublished uploaded videos in queue",
                        "provider": provider,
                        "video_source": "uploaded",
                    },
                )
            trigger_ctx = context.get("trigger") if isinstance(context.get("trigger"), dict) else {}
            force_republish_flag = bool(config.get("force_republish")) or bool(
                trigger_ctx.get("force_republish")
            )
            is_replay_or_force = force_republish_flag or bool(
                trigger_ctx.get("_replay_of_run_id")
            )
            base_sv_key = f"social_video:{tenant_id}:{department_id}:{resolved_social_video.id}:{action_type}"
            idempotency_key = (
                f"{base_sv_key}:run:{run_id}" if is_replay_or_force else base_sv_key
            )
        else:
            force_republish_flag = False
            idempotency_key = (
                config.get("idempotency_key")
                or f"{run_id}:{run_step_id or 'step'}:{action_type}"
            )

        now = datetime.now(UTC)

        existing_log = db.scalar(
            select(ActionLog).where(
                ActionLog.tenant_id == tenant_id,
                ActionLog.idempotency_key == idempotency_key,
            )
        )

        if existing_log and existing_log.status == ActionStatus.SUCCEEDED:
            logger.info("Action already executed idempotently: key=%s", idempotency_key)
            if is_uploaded_social and resolved_social_video is not None:
                return ActionResult(
                    success=True,
                    action_type=action_type,
                    external_ref=existing_log.external_ref,
                    response_data={
                        "skipped": True,
                        "status": "skipped: already published",
                        "message": "skipped: already published",
                        "video_id": str(resolved_social_video.id),
                        "provider": provider,
                        "post_id": existing_log.external_ref,
                    },
                    idempotent_replay=True,
                )
            return ActionResult(
                success=True,
                action_type=action_type,
                external_ref=existing_log.external_ref,
                response_data=existing_log.response,
                idempotent_replay=True,
            )

        claimed_social_video = False
        if is_uploaded_social and resolved_social_video is not None:
            try:
                cls._claim_social_video_for_publish(
                    db,
                    tenant_id=tenant_id,
                    video=resolved_social_video,
                    platform=provider,
                    run_id=run_id,
                    force_republish=force_republish_flag,
                )
                claimed_social_video = True
            except ActionError as exc:
                return ActionResult(
                    success=False,
                    action_type=action_type,
                    error=str(exc),
                )

        connection_id: uuid.UUID | None = None
        external_ref: str | None = None
        response_payload: dict[str, Any] = {}
        error_msg: str | None = None
        success = True

        try:
            if provider == "slack":
                connection_id, external_ref, response_payload = cls._run_slack(
                    db, tenant_id, config, context, department_id=department_id
                )
            elif provider in ("google_sheets", "sheets"):
                connection_id, external_ref, response_payload = cls._run_google_sheets(
                    db, tenant_id, action_type, config, context, department_id=department_id
                )
            elif provider == "hubspot":
                connection_id, external_ref, response_payload = cls._run_hubspot(
                    db, tenant_id, action_type, config, context=context, department_id=department_id
                )
            elif provider == "zoho_books":
                connection_id, external_ref, response_payload = cls._run_zoho_books(
                    db, tenant_id, action_type, config, context=context, department_id=department_id
                )
            elif provider == "google_calendar":
                connection_id, external_ref, response_payload = cls._run_google_calendar(
                    db, tenant_id, action_type, config, context=context, department_id=department_id
                )
            elif provider == "google_drive":
                connection_id, external_ref, response_payload = cls._run_google_drive(
                    db, tenant_id, action_type, config, department_id=department_id
                )
            elif provider == "linkedin":
                connection_id, external_ref, response_payload = cls._run_linkedin(
                    db, tenant_id, action_type, config, context=context, department_id=department_id
                )
            elif provider == "facebook":
                connection_id, external_ref, response_payload = cls._run_facebook(
                    db,
                    tenant_id,
                    action_type,
                    config,
                    context=context,
                    department_id=department_id,
                    resolved_video=resolved_social_video,
                    run_id=run_id,
                    run_step_id=run_step_id,
                    idempotency_key=idempotency_key,
                )
            elif provider == "instagram":
                connection_id, external_ref, response_payload = cls._run_instagram(
                    db,
                    tenant_id,
                    action_type,
                    config,
                    context=context,
                    department_id=department_id,
                    resolved_video=resolved_social_video,
                    run_id=run_id,
                    run_step_id=run_step_id,
                    idempotency_key=idempotency_key,
                )
            elif provider in ("email", "gmail"):
                connection_id, external_ref, response_payload = cls._run_email(
                    db, tenant_id, config, context, department_id=department_id
                )
            else:
                raise ActionError(f"Unsupported action type: {action_type}")
        except Exception as exc:
            success = False
            error_msg = str(exc)
            logger.error("Failed to execute action %s: %s", action_type, exc)
            # Release 'publishing' claim ONLY on definite pre-publish failures.
            # Ambiguous failures (timeouts, connection drops, mid-call exceptions)
            # keep the claim so retries cannot silently double-post.
            if (
                claimed_social_video
                and resolved_social_video is not None
                and isinstance(exc, DefinitePrePublishError)
            ):
                cls._release_social_video_claim(
                    db,
                    tenant_id=tenant_id,
                    department_id=department_id,
                    video=resolved_social_video,
                    platform=provider,
                    run_id=run_id,
                )

        safe_response_payload = _strip_signed_urls(response_payload)
        attempts = 1
        if existing_log:
            existing_log.status = ActionStatus.SUCCEEDED if success else ActionStatus.FAILED
            existing_log.attempts += 1
            existing_log.response = safe_response_payload
            existing_log.external_ref = external_ref or existing_log.external_ref
            existing_log.connection_id = connection_id or existing_log.connection_id
            existing_log.error = error_msg
            existing_log.executed_at = now
            attempts = existing_log.attempts
            db.flush()
        else:
            db.add(
                ActionLog(
                    tenant_id=tenant_id,
                    run_id=run_id,
                    run_step_id=run_step_id,
                    connection_id=connection_id,
                    action_type=action_type,
                    idempotency_key=idempotency_key,
                    status=ActionStatus.SUCCEEDED if success else ActionStatus.FAILED,
                    request=_strip_signed_urls(_sanitize_request_for_log(action_type, config, context)),
                    response=safe_response_payload,
                    external_ref=external_ref,
                    attempts=attempts,
                    error=error_msg,
                    executed_at=now,
                )
            )
            db.flush()

        return ActionResult(
            success=success,
            action_type=action_type,
            external_ref=external_ref,
            response_data=safe_response_payload,
            error=error_msg,
            idempotent_replay=False,
        )

    @classmethod
    def dispatch_composio(
        cls,
        db: Session,
        *,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID | None,
        department_id: uuid.UUID | None,
        tool_slug: str,
        arguments: dict[str, Any],
        run_id: uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        from app.db.models.audit_log import AuditLog
        from app.services import composio_service

        clean_slug = (tool_slug or "").strip()
        if not cls.is_composio_tool_allowed(clean_slug):
            raise ActionError(
                f"Composio tool '{clean_slug}' is not in the approved provider allowlist."
            )

        provider = cls.composio_provider_for_tool(clean_slug)
        if provider is None or cls._active_connection(db, tenant_id, provider, department_id=department_id) is None:
            scope_label = f"department {department_id}" if department_id else "company-wide scope"
            raise ActionError(
                f"No active {provider or 'provider'} connection for {scope_label}; connect it before running this tool."
            )

        scope_user_id = f"{tenant_id}:dept:{department_id}" if department_id else str(tenant_id)
        action_type = f"composio.{clean_slug.lower()}"
        now = datetime.now(UTC)

        existing_log: ActionLog | None = None
        eff_idem_key = (
            f"composio:{department_id or 'company'}:{run_id}:{idempotency_key or clean_slug}"[:255]
            if run_id
            else None
        )
        if run_id is not None and eff_idem_key:
            existing_log = db.scalar(
                select(ActionLog).where(
                    ActionLog.tenant_id == tenant_id,
                    ActionLog.run_id == run_id,
                    ActionLog.idempotency_key == eff_idem_key,
                )
            )
            if existing_log and existing_log.status == ActionStatus.SUCCEEDED:
                return dict(existing_log.response or {"idempotent_replay": True, "tool_slug": clean_slug})

        try:
            result = composio_service.execute_tool(
                user_id=scope_user_id,
                tool_slug=clean_slug,
                arguments=arguments,
            )
        except Exception as exc:
            if run_id is not None and eff_idem_key:
                if existing_log:
                    existing_log.status = ActionStatus.FAILED
                    existing_log.attempts += 1
                    existing_log.error = str(exc)
                    existing_log.executed_at = now
                else:
                    db.add(
                        ActionLog(
                            tenant_id=tenant_id,
                            run_id=run_id,
                            run_step_id=None,
                            connection_id=None,
                            action_type=action_type,
                            idempotency_key=eff_idem_key,
                            status=ActionStatus.FAILED,
                            request={"tool_slug": clean_slug, "department_id": str(department_id) if department_id else None},
                            response={},
                            attempts=1,
                            error=str(exc),
                            executed_at=now,
                        )
                    )
                db.flush()
            raise

        if run_id is not None and eff_idem_key:
            if existing_log:
                existing_log.status = ActionStatus.SUCCEEDED
                existing_log.attempts += 1
                existing_log.response = result
                existing_log.error = None
                existing_log.executed_at = now
            else:
                db.add(
                    ActionLog(
                        tenant_id=tenant_id,
                        run_id=run_id,
                        run_step_id=None,
                        connection_id=None,
                        action_type=action_type,
                        idempotency_key=eff_idem_key,
                        status=ActionStatus.SUCCEEDED,
                        request={"tool_slug": clean_slug, "department_id": str(department_id) if department_id else None},
                        response=result,
                        attempts=1,
                        executed_at=now,
                    )
                )
        else:
            db.add(
                AuditLog(
                    tenant_id=tenant_id,
                    actor_user_id=user_id,
                    action="composio.tool_executed",
                    entity_type="connection",
                    entity_id=str(department_id) if department_id else None,
                    details={
                        "tool_slug": clean_slug,
                        "department_id": str(department_id) if department_id else None,
                        "arguments": redact_payload(arguments or {}),
                    },
                )
            )
        db.flush()
        return result
