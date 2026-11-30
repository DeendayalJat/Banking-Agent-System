"""Central configuration. Everything comes from environment variables / .env."""
import logging
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"   # always <project root>/.env
_DEV_SECRET = "dev-only-insecure-secret-change-me-please-0123456789"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Banking Agent System"
    environment: str = "development"
    log_level: str = "INFO"
    log_file: str = "logs/banking.log"

    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = "root"
    mysql_password: str = ""
    mysql_database: str = "banking_db"
    mysql_pool_size: int = 10

    jwt_secret: str = _DEV_SECRET
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60

    google_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash"   # configurable: set GEMINI_MODEL in .env
    llm_temperature: float = 0.0

    checkpoint_backend: str = "mysql"        # mysql | memory

    max_transaction_amount: Decimal = Decimal("1000000.00")

    # --- event automation
    webhook_secret: str = ""                      # HMAC key shared with webhook senders (>= 16 chars; empty = webhooks disabled)
    webhook_tolerance_seconds: int = 300
    webhook_max_body_bytes: int = 65536
    event_worker_enabled: bool = True
    event_poll_seconds: float = 1.0
    event_max_attempts: int = 5
    event_retry_base_seconds: float = 5.0         # backoff: base * 2^(attempt-1), capped, with jitter
    event_retry_cap_seconds: float = 300.0
    event_visibility_timeout_seconds: int = 120   # a PROCESSING event older than this is considered orphaned

    bootstrap_admin_username: str = ""
    bootstrap_admin_password: str = ""
    bootstrap_manager_username: str = ""
    bootstrap_manager_password: str = ""

    def validate_for_runtime(self) -> None:
        log = logging.getLogger(__name__)
        if self.jwt_secret == _DEV_SECRET or len(self.jwt_secret) < 32:
            if self.environment.lower() == "production":
                raise RuntimeError("JWT_SECRET must be set to a random string of >= 32 chars in production")
            log.warning("Using an insecure JWT secret - acceptable for development only")
        if self.checkpoint_backend == "memory" and self.environment.lower() == "production":
            raise RuntimeError("CHECKPOINT_BACKEND=memory is not durable and is not allowed in production")


@lru_cache
def get_settings() -> Settings:
    return Settings()
