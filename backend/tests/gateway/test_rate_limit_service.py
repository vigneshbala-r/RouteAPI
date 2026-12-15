import uuid

import pytest

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.identity import ApiKey
from app.models.rate_limit import RateLimitPolicy
from app.services import rate_limit
from app.services.rate_limit import (
    RateLimitError,
    acquire_concurrency,
    check_and_consume_request,
    release_concurrency,
    release_request_concurrency,
    reset_in_memory_state_for_tests,
    resolve_scope_limits,
)


def _scope_limits(**overrides):
    limits = {
        "requests_per_minute": 100,
        "requests_per_day": 1000,
        "tokens_per_minute": 100000,
        "tokens_per_day": 1000000,
        "max_concurrent_requests": 10,
        "policy_id": None,
    }
    limits.update(overrides)
    return {"tenant": dict(limits), "api_key": dict(limits)}


@pytest.fixture(autouse=True)
def _use_memory_rate_limits(monkeypatch):
    monkeypatch.setattr(rate_limit, "_redis_available", lambda: False)
    settings.RATE_LIMIT_ENABLED = True
    reset_in_memory_state_for_tests()
    yield
    reset_in_memory_state_for_tests()


def test_requests_per_day_limit_is_enforced(monkeypatch):
    monkeypatch.setattr(
        rate_limit,
        "resolve_scope_limits",
        lambda *a, **k: _scope_limits(requests_per_day=1),
    )

    tenant_id = uuid.uuid4()
    api_key_id = uuid.uuid4()

    with SessionLocal() as db:
        lease = check_and_consume_request(
            db,
            tenant_id=tenant_id,
            api_key_id=api_key_id,
            estimated_tokens=1,
        )
        with pytest.raises(RateLimitError) as exc:
            check_and_consume_request(
                db,
                tenant_id=tenant_id,
                api_key_id=api_key_id,
                estimated_tokens=1,
            )

    assert exc.value.decision.window == "rpd"
    assert "day" in exc.value.decision.detail.lower()
    release_request_concurrency(lease)


def test_tokens_per_minute_limit_is_enforced(monkeypatch):
    monkeypatch.setattr(
        rate_limit,
        "resolve_scope_limits",
        lambda *a, **k: _scope_limits(tokens_per_minute=50),
    )

    with SessionLocal() as db:
        with pytest.raises(RateLimitError) as exc:
            check_and_consume_request(
                db,
                tenant_id=uuid.uuid4(),
                api_key_id=uuid.uuid4(),
                estimated_tokens=51,
            )

    assert exc.value.decision.window == "tpm"
    assert "tokens" in exc.value.decision.detail.lower()


def test_tokens_per_day_limit_is_enforced(monkeypatch):
    monkeypatch.setattr(
        rate_limit,
        "resolve_scope_limits",
        lambda *a, **k: _scope_limits(tokens_per_day=50),
    )

    with SessionLocal() as db:
        with pytest.raises(RateLimitError) as exc:
            check_and_consume_request(
                db,
                tenant_id=uuid.uuid4(),
                api_key_id=uuid.uuid4(),
                estimated_tokens=51,
            )

    assert exc.value.decision.window == "tpd"
    assert "tokens" in exc.value.decision.detail.lower()


def test_concurrency_limit_is_enforced_and_released():
    scope = f"tenant:{uuid.uuid4()}"

    ok, current = acquire_concurrency(scope, 1)
    assert ok is True
    assert current == 1

    ok, current = acquire_concurrency(scope, 1)
    assert ok is False
    assert current == 1

    release_concurrency(scope)

    ok, current = acquire_concurrency(scope, 1)
    assert ok is True
    assert current == 1
    release_concurrency(scope)


def test_tenant_request_quota_is_shared_across_api_keys(monkeypatch):
    monkeypatch.setattr(
        rate_limit,
        "resolve_scope_limits",
        lambda *a, **k: _scope_limits(requests_per_minute=2),
    )
    tenant_id = uuid.uuid4()
    key_a = uuid.uuid4()
    key_b = uuid.uuid4()

    with SessionLocal() as db:
        first = check_and_consume_request(
            db, tenant_id=tenant_id, api_key_id=key_a, estimated_tokens=1
        )
        second = check_and_consume_request(
            db, tenant_id=tenant_id, api_key_id=key_b, estimated_tokens=1
        )
        with pytest.raises(RateLimitError) as exc:
            check_and_consume_request(
                db, tenant_id=tenant_id, api_key_id=key_a, estimated_tokens=1
            )

    assert exc.value.decision.scope == f"tenant:{tenant_id}"
    assert exc.value.decision.window == "rpm"
    release_request_concurrency(first)
    release_request_concurrency(second)


def test_api_key_policy_overrides_tenant_policy():
    policy_ids = []
    api_key_id = uuid.UUID("383a16ba-35e9-420a-99d4-51a1ce0c1512")

    with SessionLocal() as db:
        api_key = db.query(ApiKey).filter(ApiKey.id == api_key_id).one()
        tenant_policy = RateLimitPolicy(
            name=f"tenant-policy-{uuid.uuid4().hex}",
            tenant_id=api_key.tenant_id,
            requests_per_minute=3,
        )
        key_policy = RateLimitPolicy(
            name=f"key-policy-{uuid.uuid4().hex}",
            tenant_id=api_key.tenant_id,
            api_key_id=api_key.id,
            requests_per_minute=7,
        )
        db.add_all([tenant_policy, key_policy])
        db.commit()
        db.refresh(tenant_policy)
        db.refresh(key_policy)
        policy_ids = [tenant_policy.id, key_policy.id]

        scoped = resolve_scope_limits(db, api_key.tenant_id, api_key.id)

    assert scoped["tenant"]["requests_per_minute"] == 3
    assert scoped["api_key"]["requests_per_minute"] == 7

    with SessionLocal() as db:
        db.query(RateLimitPolicy).filter(RateLimitPolicy.id.in_(policy_ids)).delete()
        db.commit()
