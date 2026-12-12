from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "backend/.env"), extra="ignore")

    app_name: str = "Coreflow"
    environment: str = "development"
    debug: bool = False
    api_prefix: str = ""
    frontend_url: str = "https://localhost:5173"

    database_url: str = ""
    app_database_url: str = ""
    redis_url: str = "redis://localhost:6379/0"

    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""
    supabase_knowledge_bucket: str = "knowledge-docs"
    supabase_jwt_secret: str = ""
    supabase_jwt_audience: str = "authenticated"
    supabase_password_reset_redirect_url: str = "https://localhost:5173/reset-password"

    auth_access_cookie_name: str = "opsmind_access_token"
    auth_refresh_cookie_name: str = "opsmind_refresh_token"
    auth_session_cookie_name: str = "opsmind_session_start"
    auth_cookie_secure: bool = False
    auth_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    auth_payload_rsa_private_key: str = ""

    superadmin_email: str = ""
    superadmin_password: str = ""
    superadmin_full_name: str = "Coreflow Platform Super Admin"
    superadmin_jwt_secret: str = ""
    superadmin_access_cookie_name: str = "opsmind_sa_at"
    superadmin_refresh_cookie_name: str = "opsmind_sa_rt"
    superadmin_mfa_cookie_name: str = "opsmind_sa_mfa"
    superadmin_access_token_ttl_minutes: int = 20
    superadmin_refresh_token_ttl_hours: int = 12
    superadmin_mfa_challenge_ttl_seconds: int = 300
    superadmin_require_mfa: bool | None = None
    superadmin_login_rate_limit_per_minute: int = 5
    superadmin_login_ip_rate_limit_per_minute: int = 15
    superadmin_refresh_rate_limit_per_minute: int = 20
    superadmin_mfa_verify_rate_limit_per_minute: int = 5
    superadmin_purge_retention_hours: int = 24

    auth_rate_limit_enabled: bool = True
    auth_login_rate_limit_per_minute: int = 10
    auth_signup_rate_limit_per_minute: int = 5
    auth_reset_request_rate_limit_per_minute: int = 5
    auth_reset_confirm_rate_limit_per_minute: int = 5
    invitation_info_rate_limit_per_minute: int = 20

    log_level: str = "INFO"
    log_json: bool = True

   
    connector_encryption_keys: str = ""  
    connector_encryption_current_key_id: str = ""
    oauth_state_secret: str = ""
    oauth_redirect_base_url: str = "http://localhost:8000"
    slack_client_id: str = ""
    slack_client_secret: str = ""
    hubspot_client_id: str = ""
    hubspot_client_secret: str = ""
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_price_starter: str = ""
    stripe_price_pro: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    zoho_client_id: str = ""
    zoho_client_secret: str = ""
    composio_api_key: str = ""

    ai_default_provider: Literal["gemini", "groq", "offline"] = "gemini"
    ai_primary_provider: Literal["groq", "gemini"] = "groq"
    ai_fallback_provider: Literal["groq", "gemini"] = "gemini"
    ai_fast_model: str = "gemini-3.5-flash-lite"
    ai_pro_model: str = "gemini-3.5-flash"
    groq_model: str = ""
    gemini_model: str = ""
    groq_fast_model: str = "openai/gpt-oss-20b"
    groq_pro_model: str = "openai/gpt-oss-120b"
    gemini_api_key: str = ""
    groq_api_key: str = ""
    ai_request_timeout_seconds: float = 30.0
    ai_max_input_chars: int = 12000
    ai_max_output_tokens: int = 1024
    groq_rate_limit_rpm: int = 30
    gemini_rate_limit_rpm: int = 15
    ai_max_retries: int = 3
    ai_circuit_breaker_threshold: int = 5
    ai_daily_token_limit: int = 500_000
    ai_monthly_token_limit: int = 5_000_000
    ai_circuit_breaker_cooldown_seconds: float = 60.0
    ai_allow_offline_fallback: bool = True
    ai_free_tier_mode: bool = False
    ai_default_monthly_budget_usd: float = 5.0
    ai_confidence_threshold: float = 0.85
    ai_redact_outbound_pii: bool = True
    retrieval_min_rank: float = 0.0
    retrieval_default_top_k: int = 5
    retrieval_max_top_k: int = 20
    retrieval_max_lexemes: int = 32
    retrieval_vector_min_similarity: float = 0.35
    retrieval_rrf_k: int = 60
    embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = 384
    embedding_timeout_seconds: float = 15.0
    embedding_max_retries: int = 3
    embedding_batch_size: int = 32

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = "noreply@opsmind.internal"
    smtp_from_name: str = "Coreflow"
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    resend_api_key: str = ""
    resend_from_email: str = "onboarding@resend.dev"
    brevo_api_key: str = ""
    brevo_from_email: str = ""

    # Uploaded social video limits. Verify per-platform specs against Meta's official docs:
    # - Instagram Reels API: https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media
    # - Facebook Reels / Video API: https://developers.facebook.com/docs/video-api/guides/reels-publishing
    # Check Supabase per-file limit in Supabase Dashboard -> Storage -> Settings -> File size limit (50 MB default on Free).
    social_video_max_size_mb: int = 50
    social_video_signed_url_ttl_seconds: int = 900
    social_video_retention_days: int = 30
    facebook_video_max_size_mb: int = 100
    facebook_video_min_duration_seconds: float = 3.0
    facebook_video_max_duration_seconds: float = 90.0
    facebook_video_min_width: int = 540
    facebook_video_min_height: int = 960
    facebook_video_max_width: int = 1920
    facebook_video_max_height: int = 1920
    instagram_reel_max_size_mb: int = 100
    instagram_reel_min_duration_seconds: float = 3.0
    instagram_reel_max_duration_seconds: float = 90.0
    instagram_reel_min_width: int = 540
    instagram_reel_min_height: int = 960
    instagram_reel_max_width: int = 1920
    instagram_reel_max_height: int = 1920
    instagram_container_poll_timeout_seconds: int = 90
    instagram_container_poll_interval_seconds: float = 5.0

    @model_validator(mode="after")
    def _require_secure_cookies_in_production(self) -> "Settings":
        import os

        if self.composio_api_key and not os.environ.get("COMPOSIO_API_KEY"):
            os.environ["COMPOSIO_API_KEY"] = self.composio_api_key
        if self.environment.lower() == "production":
            if not self.auth_cookie_secure:
                raise ValueError("AUTH_COOKIE_SECURE must be true when ENVIRONMENT=production")
            required = {
                "DATABASE_URL": self.database_url,
                "APP_DATABASE_URL": self.app_database_url,
                "SUPABASE_URL": self.supabase_url,
                "OAUTH_STATE_SECRET": self.oauth_state_secret,
                "CONNECTOR_ENCRYPTION_KEYS": self.connector_encryption_keys,
                "CONNECTOR_ENCRYPTION_CURRENT_KEY_ID": self.connector_encryption_current_key_id,
                "AUTH_PAYLOAD_RSA_PRIVATE_KEY": self.auth_payload_rsa_private_key,
            }
            missing = sorted(name for name, value in required.items() if not str(value or "").strip())
            if missing:
                raise ValueError(
                    "Missing required settings for ENVIRONMENT=production: " + ", ".join(missing)
                )
        if self.ai_request_timeout_seconds <= 0:
            raise ValueError("AI_REQUEST_TIMEOUT_SECONDS must be positive")
        if self.ai_max_retries < 0:
            raise ValueError("AI_MAX_RETRIES cannot be negative")
        if not (0.0 <= self.ai_confidence_threshold <= 1.0):
            raise ValueError("AI_CONFIDENCE_THRESHOLD must be between 0.0 and 1.0")
        if not (15 <= self.superadmin_access_token_ttl_minutes <= 30):
            raise ValueError("SUPERADMIN_ACCESS_TOKEN_TTL_MINUTES must be between 15 and 30")
        if self.superadmin_refresh_token_ttl_hours < 1:
            raise ValueError("SUPERADMIN_REFRESH_TOKEN_TTL_HOURS must be at least 1")
        if self.superadmin_purge_retention_hours < 0:
            raise ValueError("SUPERADMIN_PURGE_RETENTION_HOURS cannot be negative")
        return self

    @property
    def superadmin_mfa_required(self) -> bool:
        if self.superadmin_require_mfa is not None:
            return bool(self.superadmin_require_mfa)
        return self.environment.lower() == "production"


def validate_superadmin_startup_settings(settings: Settings) -> None:
    secret = (settings.superadmin_jwt_secret or "").strip()
    if len(secret) < 32:
        raise RuntimeError(
            "SUPERADMIN_JWT_SECRET is required and must be at least 32 characters; "
            "refusing to start application."
        )

@lru_cache
def get_settings() -> Settings:
    return Settings()
