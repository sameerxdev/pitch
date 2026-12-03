from __future__ import annotations

from functools import lru_cache
from typing import List

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Values that must never sign tokens outside development: the old committed
# default and the placeholder in .env.example.
_INSECURE_SECRETS = {"", "change_me_super_secret_value", "change-me"}
_DEV_FALLBACK_SECRET = "dev-only-insecure-jwt-secret-do-not-use-in-production"
_DEV_FALLBACK_QR_SECRET = "dev-only-insecure-qr-secret-do-not-use-in-production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_ENV: str = "development"
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8000
    API_V1_PREFIX: str = "/api/v1"
    # Comma-separated list in env (e.g. "*" or "https://a.com,https://b.com").
    # Kept as raw string to avoid pydantic-settings trying to JSON-decode list fields.
    CORS_ORIGINS: str = "*"
    # Comma-separated Host names the API answers to, e.g. "api.pitch.pk".
    # "*" (default) disables the check; set it in production.
    ALLOWED_HOSTS: str = "*"

    MONGO_URI: str = "mongodb://localhost:27017"
    MONGO_DB: str = "pitch"

    # Signs access/refresh tokens. Required (>= 32 chars) outside development.
    JWT_SECRET: str = ""
    # Signs gate QR tokens — kept separate so a leaked QR key can't mint logins.
    QR_SECRET: str = ""
    # How long after the slot ends a QR token stays valid.
    QR_TOKEN_GRACE_HOURS: int = 6
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_TTL_MINUTES: int = 60
    REFRESH_TOKEN_TTL_DAYS: int = 30

    OTP_LENGTH: int = 6
    OTP_TTL_SECONDS: int = 300
    OTP_MAX_ATTEMPTS: int = 3
    OTP_DEBUG: bool = True
    # Throttling for /auth/request-otp — protects the SMS bill once a real
    # provider is wired. Both are enforced per phone number.
    OTP_RESEND_COOLDOWN_SECONDS: int = 30
    OTP_MAX_REQUESTS_PER_HOUR: int = 5
    # When true, /auth/verify-otp accepts any code and creates the user if needed.
    # /auth/request-otp becomes a no-op. DISABLE IN PRODUCTION (set AUTH_BYPASS_OTP=false in .env).
    AUTH_BYPASS_OTP: bool = True

    # How OTP codes are delivered (see SMS_OTP.md):
    #   "console" — log the code on the server (development only)
    #   "smsgate" — send through the SMSGate Android app in Local Server mode
    SMS_PROVIDER: str = "console"
    # Phone's address on the local network, e.g. http://192.168.1.50:8080
    SMSGATE_URL: str = ""
    SMSGATE_USERNAME: str = ""
    SMSGATE_PASSWORD: str = ""
    SMS_TIMEOUT_SECONDS: float = 10.0
    # When true, /payments/initiate immediately marks the payment "completed" and
    # transitions the booking to "confirmed" (issuing a QR token). This lets the
    # mobile pay-screen poll succeed without a real JazzCash/Easypaisa gateway.
    # DISABLE IN PRODUCTION (set PAYMENT_AUTO_COMPLETE=false in .env).
    PAYMENT_AUTO_COMPLETE: bool = True
    # Interim guard for /payments/webhooks/*: callers must send this value in
    # the X-Webhook-Secret header. Empty = webhooks are refused outright.
    # Replace with each gateway's own signature check when wiring them (sc-50).
    PAYMENT_WEBHOOK_SECRET: str = ""

    # Abuse controls (sc-83). Counters live in Mongo (`rate_limits`).
    RATE_LIMIT_ENABLED: bool = True
    # Comma-separated IPs of reverse proxies whose X-Forwarded-For is trusted
    # (e.g. "127.0.0.1" or the Docker gateway when Caddy runs on the host).
    TRUSTED_PROXIES: str = ""
    OTP_REQUESTS_PER_IP: int = 5          # per 10 minutes
    OTP_VERIFY_PER_IP: int = 20           # per 10 minutes
    OTP_VERIFY_PER_PHONE: int = 10        # per hour, across codes
    # Stay under the SMS SIM's daily send limit (carriers block around 750/day).
    OTP_DAILY_SMS_CAP: int = 600
    MAX_ACTIVE_HOLDS_PER_PLAYER: int = 2
    BOOKINGS_PER_USER_PER_HOUR: int = 20
    UPLOADS_PER_USER_PER_HOUR: int = 20

    HOLD_DURATION_SECONDS: int = 600
    PLAYER_MAX_BOOKING_DAYS_AHEAD: int = 14
    QR_SCAN_WINDOW_MINUTES: int = 30
    # Push "your game starts soon" this many minutes before the slot; 0 = off.
    REMINDER_LEAD_MINUTES: int = 60
    MAX_GROUND_PHOTOS: int = 8
    MAX_REVIEW_PHOTOS: int = 3
    # Per-photo cap, and the cap on any request body (8 ground photos + form fields).
    MAX_UPLOAD_BYTES: int = 5 * 1024 * 1024
    MAX_REQUEST_BYTES: int = 45 * 1024 * 1024

    UPLOAD_DIR: str = "/data/uploads"
    PUBLIC_MEDIA_BASE_URL: str = "http://localhost:8000/media"

    # Push notifications. The mobile app registers an Expo push token via
    # PATCH /users/me, so delivery goes through Expo's push service rather
    # than FCM directly. Set PUSH_ENABLED=false to silence all sends.
    PUSH_ENABLED: bool = True
    EXPO_PUSH_URL: str = "https://exp.host/--/api/v2/push/send"
    PUSH_TIMEOUT_SECONDS: float = 8.0
    # Expo access token for "enhanced push security" (expo.dev -> project ->
    # Credentials -> Access token). When set, Expo refuses pushes without it.
    EXPO_ACCESS_TOKEN: str = ""

    @property
    def is_development(self) -> bool:
        return self.APP_ENV.strip().lower() in ("development", "dev", "local", "test")

    @model_validator(mode="after")
    def _check_secrets(self) -> "Settings":
        for name, fallback in (("JWT_SECRET", _DEV_FALLBACK_SECRET), ("QR_SECRET", _DEV_FALLBACK_QR_SECRET)):
            value = getattr(self, name)
            if value in _INSECURE_SECRETS or len(value) < 32:
                if not self.is_development:
                    raise ValueError(
                        f"{name} must be set to a random value of at least 32 characters when "
                        f"APP_ENV={self.APP_ENV!r}. Generate one with: "
                        "python -c \"import secrets; print(secrets.token_urlsafe(48))\""
                    )
                if value in _INSECURE_SECRETS:
                    # Stable fallback so dev sessions survive --reload; never used in production.
                    object.__setattr__(self, name, fallback)
        if not self.is_development and self.JWT_SECRET == self.QR_SECRET:
            raise ValueError("QR_SECRET must differ from JWT_SECRET.")
        if not self.is_development:
            unsafe = []
            if self.AUTH_BYPASS_OTP:
                unsafe.append("AUTH_BYPASS_OTP=true (anyone can log in as anyone)")
            if self.OTP_DEBUG:
                unsafe.append("OTP_DEBUG=true (codes returned in API responses)")
            if self.SMS_PROVIDER.strip().lower() == "console":
                unsafe.append("SMS_PROVIDER=console (codes written to logs, no SMS sent)")
            if unsafe:
                raise ValueError(
                    f"Refusing to start with APP_ENV={self.APP_ENV!r} and development-only settings: "
                    + "; ".join(unsafe)
                )
        return self

    @property
    def allowed_hosts_list(self) -> List[str]:
        hosts = [h.strip() for h in (self.ALLOWED_HOSTS or "").split(",") if h.strip()]
        if not hosts or "*" in hosts:
            return ["*"]
        # The container's own healthcheck calls http://127.0.0.1:8000/health.
        return hosts + ["localhost", "127.0.0.1"]

    @property
    def trusted_proxies_list(self) -> List[str]:
        return [p.strip() for p in (self.TRUSTED_PROXIES or "").split(",") if p.strip()]

    @property
    def cors_origins_list(self) -> List[str]:
        raw = (self.CORS_ORIGINS or "").strip()
        if not raw or raw == "*":
            return ["*"]
        return [o.strip() for o in raw.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
