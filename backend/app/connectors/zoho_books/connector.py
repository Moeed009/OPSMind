from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from ..base import (
    ConnectionStatus,
    Event,
    EventBatch,
    Health,
    OAuth2Connector,
    TokenSet,
)
from ..errors import (
    ConnectorError,
    RateLimited,
    ReauthRequired,
    TokenExpired,
)
from ..http import HttpClient, HttpResponse
from ..registry import register

ZOHO_AUTH_URL = "https://accounts.zoho.com/oauth/v2/auth"
ZOHO_TOKEN_URL = "https://accounts.zoho.com/oauth/v2/token"
ZOHO_REVOKE_URL = "https://accounts.zoho.com/oauth/v2/token/revoke"
ZOHO_BOOKS_API = "https://www.zohoapis.com/books/v3"


@register("zoho_books")
class ZohoBooksConnector(OAuth2Connector):

    auth_endpoint = ZOHO_AUTH_URL
    token_endpoint = ZOHO_TOKEN_URL
    revoke_endpoint = ZOHO_REVOKE_URL
    scopes = [
        "ZohoBooks.bills.READ",
        "ZohoBooks.bills.CREATE",
        "ZohoBooks.bills.UPDATE",
        "ZohoBooks.contacts.READ",
        "ZohoBooks.contacts.CREATE",
    ]
    extra_auth_params = {"access_type": "offline", "prompt": "consent"}
    max_requests_per_minute = 100

    def __init__(
        self,
        http: HttpClient,
        client_id: str,
        client_secret: str,
        *,
        api_base: str = ZOHO_BOOKS_API,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.http = http
        self.client_id = client_id
        self._secret = client_secret
        self._api_base = api_base.rstrip("/")
        self._now = now
        self._semaphore = asyncio.Semaphore(5)

    @staticmethod
    def _raise_for(resp: HttpResponse) -> None:
        s = resp.status
        if s < 400:
            return
        if s == 401:
            raise TokenExpired("Zoho Books access token rejected")
        if s == 429:
            ra = resp.headers.get("Retry-After")
            raise RateLimited(float(ra) if ra and ra.replace(".", "", 1).isdigit() else 5.0)
        if s == 403:
            raise ReauthRequired("Zoho Books insufficient permission or revoked")
        msg = ""
        if isinstance(resp.body, dict):
            msg = str(resp.body.get("message") or "")
        raise ConnectorError(f"Zoho Books API error {s}: {msg}" if msg else f"Zoho Books API error {s}")

    async def _request(self, method: str, path: str, tokens: TokenSet, **kwargs) -> HttpResponse:
        async with self._semaphore:
            headers = {"Authorization": f"Zoho-oauthtoken {tokens.access_token}"}
            resp = await self.http.request(method, f"{self._api_base}/{path.lstrip('/')}", headers=headers, **kwargs)
            self._raise_for(resp)
            return resp

    def _token_set(self, body: dict[str, Any], old_refresh: str | None = None) -> TokenSet:
        expires_in = body.get("expires_in")
        return TokenSet(
            access_token=body["access_token"],
            refresh_token=body.get("refresh_token") or old_refresh,
            expires_at=self._now() + float(expires_in) if expires_in else None,
            scope=body.get("scope"),
        )

    async def exchange_code(self, code: str, code_verifier: str, redirect_uri: str) -> TokenSet:
        resp = await self.http.request(
            "POST",
            self.token_endpoint,
            form={
                "code": code,
                "client_id": self.client_id,
                "client_secret": self._secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        self._raise_for(resp)
        body = resp.body if isinstance(resp.body, dict) else {}
        if body.get("error"):
            raise ConnectorError(f"Zoho Books token exchange failed: {body.get('error')}")
        if "access_token" not in body:
            raise ConnectorError("Zoho Books token exchange returned no access_token")
        return self._token_set(body)

    async def refresh(self, tokens: TokenSet) -> TokenSet:
        refresh_tok = tokens if isinstance(tokens, str) else tokens.refresh_token
        if not refresh_tok:
            raise ReauthRequired("no refresh token stored")
        resp = await self.http.request(
            "POST",
            self.token_endpoint,
            form={
                "refresh_token": refresh_tok,
                "client_id": self.client_id,
                "client_secret": self._secret,
                "grant_type": "refresh_token",
            },
        )
        body = resp.body if isinstance(resp.body, dict) else {}
        if resp.status == 400 or body.get("error") in ("invalid_grant", "invalid_code", "access_denied"):
            raise ReauthRequired("Zoho Books refresh token revoked or expired")
        self._raise_for(resp)
        if "access_token" not in body:
            raise ConnectorError("Zoho Books refresh did not return an access_token")
        old_scope = None if isinstance(tokens, str) else tokens.scope
        refreshed = self._token_set(body, old_refresh=refresh_tok)
        if not refreshed.scope and old_scope:
            refreshed.scope = old_scope
        return refreshed

    async def revoke(self, tokens: TokenSet) -> None:
        tok = tokens if isinstance(tokens, str) else (tokens.refresh_token or tokens.access_token)
        if not tok or not self.revoke_endpoint:
            return
        try:
            await self.http.request("POST", self.revoke_endpoint, form={"token": tok})
        except Exception:
            pass

    async def health(self, tokens: TokenSet) -> Health:
        try:
            await self._request("GET", "organizations", tokens)
            return Health(status=ConnectionStatus.CONNECTED)
        except RateLimited as exc:
            return Health(
                status=ConnectionStatus.RATE_LIMITED,
                last_error="rate limited",
                retry_after=exc.retry_after,
            )
        except (TokenExpired, ReauthRequired) as exc:
            return Health(status=ConnectionStatus.NEEDS_REAUTH, last_error=str(exc))
        except ConnectorError as exc:
            return Health(status=ConnectionStatus.ERROR, last_error=str(exc))
        except Exception as exc:
            return Health(status=ConnectionStatus.ERROR, last_error=str(exc))

    async def fetch_events(self, tokens: TokenSet, since_cursor: str | None) -> EventBatch:
        params: dict[str, Any] = {"per_page": 25}
        if since_cursor:
            params["last_modified_time"] = since_cursor
        resp = await self._request("GET", "bills", tokens, params=params)
        bills = (resp.body if isinstance(resp.body, dict) else {}).get("bills") or []
        events: list[Event] = []
        mod_times: list[str] = []
        for b in bills:
            if not isinstance(b, dict) or not b.get("bill_id"):
                continue
            mod_time = b.get("last_modified_time") or b.get("created_time")
            if mod_time:
                mod_times.append(str(mod_time))
            events.append(
                Event(
                    external_id=str(b["bill_id"]),
                    event_type="zoho_books.bill_updated",
                    occurred_at=str(mod_time) if mod_time else None,
                    payload=dict(b),
                )
            )
        next_cur = max(mod_times) if mod_times else since_cursor
        return EventBatch(events=events, next_cursor=next_cur)

    async def poll(self, tokens: TokenSet, cursor: str | None) -> EventBatch:
        return await self.fetch_events(tokens, cursor)

    async def fetch_account_id(self, tokens: TokenSet) -> str:
        resp = await self._request("GET", "organizations", tokens)
        orgs = (resp.body if isinstance(resp.body, dict) else {}).get("organizations") or []
        if orgs and orgs[0].get("organization_id"):
            return str(orgs[0]["organization_id"])
        return "zoho_books_default"

    async def list_vendors(
        self,
        tokens: TokenSet,
        *,
        organization_id: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"contact_type": "vendor", "per_page": 50}
        if organization_id:
            params["organization_id"] = organization_id
        resp = await self._request("GET", "contacts", tokens, params=params)
        contacts = (resp.body or {}).get("contacts")
        return list(contacts) if isinstance(contacts, list) else []

    async def create_vendor(
        self,
        tokens: TokenSet,
        *,
        organization_id: str | None = None,
        contact_name: str,
        email: str | None = None,
    ) -> dict[str, Any]:
        params = {"organization_id": organization_id} if organization_id else None
        body: dict[str, Any] = {
            "contact_name": contact_name,
            "company_name": contact_name,
            "contact_type": "vendor",
        }
        if email:
            body["contact_persons"] = [{"email": email, "is_primary_contact": True}]
        resp = await self._request("POST", "contacts", tokens, params=params, json=body)
        return dict(resp.body or {})

    async def create_bill(
        self,
        tokens: TokenSet,
        *,
        organization_id: str | None = None,
        bill_data: dict[str, Any],
    ) -> dict[str, Any]:
        params = {"organization_id": organization_id} if organization_id else None
        resp = await self._request("POST", "bills", tokens, params=params, json=bill_data)
        return dict(resp.body or {})
