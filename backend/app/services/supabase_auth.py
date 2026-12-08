from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.config import get_settings


class SupabaseAuthError(Exception):
    def __init__(self, status_code: int, message: str = "Supabase Auth request failed") -> None:
        self.status_code = status_code
        self.message = message
        super().__init__(message)


class SupabaseAuthService:
    def __init__(self) -> None:
        settings = get_settings()
        if not settings.supabase_url or not settings.supabase_anon_key:
            raise RuntimeError("SUPABASE_URL and SUPABASE_ANON_KEY must be configured")
        self.base_url = settings.supabase_url.rstrip("/") + "/auth/v1"
        self.anon_key = settings.supabase_anon_key
        self.service_role_key = settings.supabase_service_role_key

    def _request(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        access_token: str | None = None,
        query: str = "",
        use_service_role: bool = False,
    ) -> dict[str, Any]:
        if use_service_role:
            if not self.service_role_key:
                raise RuntimeError("SUPABASE_SERVICE_ROLE_KEY must be configured")
            headers = {
                "apikey": self.service_role_key,
                "Authorization": f"Bearer {self.service_role_key}",
                "Content-Type": "application/json",
            }
        else:
            headers = {"apikey": self.anon_key, "Content-Type": "application/json"}
            if access_token:
                headers["Authorization"] = f"Bearer {access_token}"

        url = f"{self.base_url}/{path}{query}"
        try:
            response = httpx.request(
                method,
                url,
                headers=headers,
                json=payload,
                timeout=httpx.Timeout(15.0, connect=5.0),
            )
        except httpx.RequestError as exc:
            raise SupabaseAuthError(503, "Authentication provider is unavailable") from exc

        if response.is_error:
            message = "Supabase Auth request failed"
            try:
                body = response.json()
                if isinstance(body, dict):
                    message = str(
                        body.get("msg")
                        or body.get("message")
                        or body.get("error_description")
                        or body.get("error")
                        or message
                    )
            except ValueError:
                pass
            raise SupabaseAuthError(response.status_code, message)

        if response.status_code == 204 or not response.content:
            return {}
        try:
            data = response.json()
        except ValueError as exc:
            raise SupabaseAuthError(502, "Invalid response from authentication provider") from exc
        if not isinstance(data, dict):
            raise SupabaseAuthError(502, "Invalid response from authentication provider")
        return data

    def signup(self, email: str, password: str, full_name: str | None) -> dict[str, Any]:
        user_data = {"full_name": full_name} if full_name else {}
        return self._request(
            "POST",
            "signup",
            payload={"email": email, "password": password, "data": user_data},
        )

    def create_confirmed_user(self, email: str, password: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "admin/users",
            payload={"email": email, "password": password, "email_confirm": True},
            use_service_role=True,
        )

    def invite_user_by_email(
        self,
        email: str,
        *,
        redirect_to: str,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"email": email.strip().lower()}
        if data:
            payload["data"] = data
        return self._request(
            "POST",
            "invite",
            query="?" + urlencode({"redirect_to": redirect_to}),
            payload=payload,
            use_service_role=True,
        )

    def send_magic_link(self, email: str, *, redirect_to: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "otp",
            query="?" + urlencode({"redirect_to": redirect_to}),
            payload={"email": email.strip().lower(), "create_user": False},
        )

    def admin_set_password(self, user_id: Any, password: str) -> dict[str, Any]:
        return self._request(
            "PUT",
            f"admin/users/{user_id}",
            payload={"password": password, "email_confirm": True},
            use_service_role=True,
        )

    def login(self, email: str, password: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "token",
            query="?grant_type=password",
            payload={"email": email, "password": password},
        )

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "token",
            query="?grant_type=refresh_token",
            payload={"refresh_token": refresh_token},
        )

    def get_google_auth_url(self, redirect_to: str) -> str:
        params = {
            "provider": "google",
            "redirect_to": redirect_to,
        }
        return f"{self.base_url}/authorize?{urlencode(params)}"

    def exchange_code(self, code: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "token",
            query="?grant_type=pkce",
            payload={"auth_code": code},
        )

    def get_user_info(self, access_token: str) -> dict[str, Any]:
        return self._request("GET", "user", access_token=access_token)

    def request_password_reset(self, email: str) -> dict[str, Any]:
        redirect_url = get_settings().supabase_password_reset_redirect_url
        return self._request(
            "POST",
            "recover",
            query="?" + urlencode({"redirect_to": redirect_url}),
            payload={"email": email},
        )

    def generate_recovery_link(
        self, email: str, redirect_to: str | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"type": "recovery", "email": email}
        if redirect_to:
            body["redirect_to"] = redirect_to
        return self._request(
            "POST",
            "admin/generate_link",
            payload=body,
            use_service_role=True,
        )

    def verify_recovery_token(self, token_hash: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "verify",
            payload={"type": "recovery", "token_hash": token_hash},
        )

    def update_password(self, access_token: str, new_password: str) -> dict[str, Any]:
        return self._request(
            "PUT",
            "user",
            payload={"password": new_password},
            access_token=access_token,
        )

    def logout(self, access_token: str) -> None:
        self._request("POST", "logout", access_token=access_token)

    def get_admin_user(self, user_id: Any) -> dict[str, Any]:
        return self._request("GET", f"admin/users/{user_id}", use_service_role=True)

    def create_admin_user(
        self,
        *,
        email: str,
        password: str,
        full_name: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "email": email.strip().lower(),
            "password": password,
            "email_confirm": True,
        }
        if full_name and full_name.strip():
            body["user_metadata"] = {"full_name": full_name.strip()}
        return self._request("POST", "admin/users", payload=body, use_service_role=True)

    def list_admin_users_by_email(self, email: str) -> dict[str, Any] | None:
        target = email.strip().lower()
        for page in range(1, 21):
            data = self._request(
                "GET",
                "admin/users",
                query=f"?page={page}&per_page=100",
                use_service_role=True,
            )
            users = data.get("users")
            if not isinstance(users, list) or not users:
                return None
            for u in users:
                if isinstance(u, dict) and str(u.get("email") or "").strip().lower() == target:
                    return u
            if len(users) < 100:
                return None
        return None

    def admin_logout_user(self, user_id: Any) -> bool:
        try:
            self._request("POST", f"admin/users/{user_id}/logout", use_service_role=True)
            return True
        except SupabaseAuthError:
            return False

    def admin_set_ban(self, user_id: Any, *, banned: bool) -> dict[str, Any]:
        return self._request(
            "PUT",
            f"admin/users/{user_id}",
            payload={"ban_duration": "876000h" if banned else "none"},
            use_service_role=True,
        )

    @staticmethod
    def is_user_banned(user_payload: dict[str, Any]) -> bool:
        from datetime import UTC, datetime

        raw = user_payload.get("banned_until")
        if not raw or not isinstance(raw, str):
            return False
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt > datetime.now(UTC)
        except ValueError:
            return False
