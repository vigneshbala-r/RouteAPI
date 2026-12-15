import pytest
from cryptography.fernet import Fernet

from app.services.rate_limit import reset_in_memory_state_for_tests
from app.core.config import settings


# Tests exercise encrypted provider secrets; use a disposable key per run.
settings.PROVIDER_SECRET_ENCRYPTION_KEY = Fernet.generate_key().decode()


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    # Keep rate limiting enabled but ensure clean counters between tests.
    settings.RATE_LIMIT_ENABLED = True
    reset_in_memory_state_for_tests()
    yield
    reset_in_memory_state_for_tests()
