import uuid
from datetime import datetime, timedelta, timezone

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.catalog import Provider
from app.models.provider_health import ProviderHealth
from app.services.circuit_breaker import (
    claim_provider,
    record_provider_failure,
    record_provider_success,
)


def _create_provider(name_prefix="cb-provider"):
    with SessionLocal() as db:
        provider = Provider(
            name=f"{name_prefix}-{uuid.uuid4().hex}",
            provider_type="openai_compatible",
            base_url="https://example.invalid/v1",
            is_active=True,
        )
        db.add(provider)
        db.commit()
        db.refresh(provider)
        return provider.id


def _get_health(provider_id):
    with SessionLocal() as db:
        return db.query(ProviderHealth).filter(ProviderHealth.provider_id == provider_id).one()


def _cleanup_provider(provider_id):
    with SessionLocal() as db:
        db.query(ProviderHealth).filter(ProviderHealth.provider_id == provider_id).delete()
        db.query(Provider).filter(Provider.id == provider_id).delete()
        db.commit()


def test_circuit_breaker_opens_after_threshold_and_recovers(monkeypatch):
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_FAILURE_THRESHOLD", 2)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_RECOVERY_TIMEOUT", 30)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_PROBE_LEASE", 90)

    provider_id = _create_provider()
    try:
        gen1 = claim_provider(provider_id)
        assert gen1 == 0
        assert record_provider_failure(provider_id, gen1) is True

        health = _get_health(provider_id)
        assert health.circuit_state == "closed"
        assert health.failure_count == 1
        assert health.generation == 0

        gen2 = claim_provider(provider_id)
        assert gen2 == 0
        assert record_provider_failure(provider_id, gen2) is True

        health = _get_health(provider_id)
        assert health.circuit_state == "open"
        assert health.failure_count == 2
        assert health.generation == 1
        assert health.next_attempt_at is not None

        # Open circuit blocks claims before cooldown.
        assert claim_provider(provider_id) is None

        # Move cooldown into the past.
        with SessionLocal() as db:
            row = db.query(ProviderHealth).filter(ProviderHealth.provider_id == provider_id).one()
            row.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()

        probe_gen = claim_provider(provider_id)
        assert probe_gen == 2
        health = _get_health(provider_id)
        assert health.circuit_state == "half_open"
        assert health.probe_started_at is not None

        # Half-open probe lease blocks other claimants.
        assert claim_provider(provider_id) is None

        assert record_provider_success(provider_id, probe_gen) is True
        health = _get_health(provider_id)
        assert health.circuit_state == "closed"
        assert health.failure_count == 0
        assert health.success_count == 1
        assert health.next_attempt_at is None
        assert health.opened_at is None
        assert health.generation == 3
    finally:
        _cleanup_provider(provider_id)


def test_stale_generation_does_not_update_health(monkeypatch):
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_FAILURE_THRESHOLD", 5)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_RECOVERY_TIMEOUT", 30)

    provider_id = _create_provider("cb-stale")
    try:
        gen = claim_provider(provider_id)
        assert gen == 0

        # Simulate another worker transitioning state first.
        with SessionLocal() as db:
            row = db.query(ProviderHealth).filter(ProviderHealth.provider_id == provider_id).one()
            row.generation = 99
            row.failure_count = 3
            db.commit()

        assert record_provider_failure(provider_id, gen) is False
        assert record_provider_success(provider_id, gen) is False

        health = _get_health(provider_id)
        assert health.generation == 99
        assert health.failure_count == 3
        assert health.circuit_state == "closed"
    finally:
        _cleanup_provider(provider_id)


def test_half_open_failure_reopens_circuit(monkeypatch):
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_FAILURE_THRESHOLD", 1)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_RECOVERY_TIMEOUT", 30)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_PROBE_LEASE", 90)

    provider_id = _create_provider("cb-halfopen-fail")
    try:
        gen = claim_provider(provider_id)
        assert gen == 0
        assert record_provider_failure(provider_id, gen) is True

        health = _get_health(provider_id)
        assert health.circuit_state == "open"
        assert health.generation == 1

        with SessionLocal() as db:
            row = db.query(ProviderHealth).filter(ProviderHealth.provider_id == provider_id).one()
            row.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()

        probe_gen = claim_provider(provider_id)
        assert probe_gen == 2
        assert _get_health(provider_id).circuit_state == "half_open"

        # Probe fails -> reopen immediately.
        assert record_provider_failure(provider_id, probe_gen) is True
        health = _get_health(provider_id)
        assert health.circuit_state == "open"
        assert health.generation == 3
        assert health.next_attempt_at is not None
        assert health.probe_started_at is None
        assert claim_provider(provider_id) is None
    finally:
        _cleanup_provider(provider_id)


def test_half_open_probe_lease_expiry_allows_new_probe(monkeypatch):
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_FAILURE_THRESHOLD", 1)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_RECOVERY_TIMEOUT", 30)
    monkeypatch.setattr(settings, "CIRCUIT_BREAKER_PROBE_LEASE", 90)

    provider_id = _create_provider("cb-lease")
    try:
        gen = claim_provider(provider_id)
        assert record_provider_failure(provider_id, gen) is True

        with SessionLocal() as db:
            row = db.query(ProviderHealth).filter(ProviderHealth.provider_id == provider_id).one()
            row.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()

        probe_gen = claim_provider(provider_id)
        assert probe_gen == 2
        assert claim_provider(provider_id) is None  # lease held

        # Expire the lease.
        with SessionLocal() as db:
            row = db.query(ProviderHealth).filter(ProviderHealth.provider_id == provider_id).one()
            row.probe_started_at = datetime.now(timezone.utc) - timedelta(seconds=120)
            db.commit()

        new_probe_gen = claim_provider(provider_id)
        assert new_probe_gen == 3
        health = _get_health(provider_id)
        assert health.circuit_state == "half_open"
        assert health.generation == 3

        # Old probe result must be ignored.
        assert record_provider_success(provider_id, probe_gen) is False
        assert _get_health(provider_id).circuit_state == "half_open"
    finally:
        _cleanup_provider(provider_id)
