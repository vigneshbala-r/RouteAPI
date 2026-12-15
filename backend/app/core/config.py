
import os
from decimal import Decimal

from dotenv import load_dotenv

load_dotenv()


class Settings:
    APP_NAME: str = os.getenv("APP_NAME", "RouteAPI")
    APP_ENV: str = os.getenv("APP_ENV", "development")
    DEBUG: bool = os.getenv("DEBUG", "False").lower() == "true"

    DATABASE_URL: str = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://postgres:vignesh@localhost:5432/routeapi",
    )
    REDIS_URL: str = os.getenv(
        "REDIS_URL",
        "redis://localhost:6379/0",
    )

    JWT_SECRET: str = os.getenv("JWT_SECRET", "")
    API_KEY_SECRET: str = os.getenv("API_KEY_SECRET", "")

    # Fernet key used to encrypt provider API secrets at rest.
    # Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    PROVIDER_SECRET_ENCRYPTION_KEY: str = os.getenv(
        "PROVIDER_SECRET_ENCRYPTION_KEY", ""
    )
    PROVIDER_CONNECTIVITY_TIMEOUT: float = float(
        os.getenv("PROVIDER_CONNECTIVITY_TIMEOUT", "10")
    )

    TOPBILLING_API_KEY: str = os.getenv("TOPBILLING_API_KEY", "")
    TOPBILLING_BASE_URL: str = os.getenv(
        "TOPBILLING_BASE_URL",
        "https://api.topbilling.in/v1",
    )

    # Provider request configuration
    PROVIDER_TIMEOUT: float = float(
        os.getenv("PROVIDER_TIMEOUT", "60")
    )

    PROVIDER_MAX_RETRIES: int = int(
        os.getenv("PROVIDER_MAX_RETRIES", "2")
    )

    PROVIDER_RETRY_BASE_DELAY: float = float(
        os.getenv("PROVIDER_RETRY_BASE_DELAY", "1")
    )
        # Provider circuit breaker configuration
    CIRCUIT_BREAKER_FAILURE_THRESHOLD: int = int(
        os.getenv("CIRCUIT_BREAKER_FAILURE_THRESHOLD", "5")
    )

    CIRCUIT_BREAKER_RECOVERY_TIMEOUT: int = int(
        os.getenv("CIRCUIT_BREAKER_RECOVERY_TIMEOUT", "30")
    )

    CIRCUIT_BREAKER_PROBE_LEASE: int = int(
        os.getenv("CIRCUIT_BREAKER_PROBE_LEASE", "90")
    )

    # Rate limit / quota defaults (tenant/api-key overrides can be stricter)
    DEFAULT_RPM_LIMIT: int = int(os.getenv("DEFAULT_RPM_LIMIT", "60"))
    DEFAULT_RPD_LIMIT: int = int(os.getenv("DEFAULT_RPD_LIMIT", "5000"))
    DEFAULT_TPM_LIMIT: int = int(os.getenv("DEFAULT_TPM_LIMIT", "120000"))
    DEFAULT_TPD_LIMIT: int = int(os.getenv("DEFAULT_TPD_LIMIT", "2000000"))
    DEFAULT_MAX_CONCURRENT_REQUESTS: int = int(
        os.getenv("DEFAULT_MAX_CONCURRENT_REQUESTS", "20")
    )
    RATE_LIMIT_REDIS_PREFIX: str = os.getenv("RATE_LIMIT_REDIS_PREFIX", "routeapi:rl")
    RATE_LIMIT_ENABLED: bool = os.getenv("RATE_LIMIT_ENABLED", "true").lower() == "true"

    # Billing / usage configuration
    MAX_INPUT_TOKENS: int = int(os.getenv("MAX_INPUT_TOKENS", "30000"))
    MAX_OUTPUT_TOKENS: int = int(os.getenv("MAX_OUTPUT_TOKENS", "2048"))
    RESERVATION_BUFFER: Decimal = Decimal(
        os.getenv("RESERVATION_BUFFER", "1.25")
    )

    # Production security
    DEBUG: bool = os.getenv("DEBUG", "False").lower() == "true"
    ALLOWED_HOSTS: str = os.getenv("ALLOWED_HOSTS", "")
    CORS_ORIGINS: str = os.getenv("CORS_ORIGINS", "")


settings = Settings()
