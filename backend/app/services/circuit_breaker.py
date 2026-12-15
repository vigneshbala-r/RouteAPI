
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.provider_health import ProviderHealth


def _now():
    return datetime.now(timezone.utc)


def _locked_health(
    db: Session,
    provider_id,
) -> ProviderHealth:
    statement = (
        insert(ProviderHealth)
        .values(provider_id=provider_id)
        .on_conflict_do_nothing(
            index_elements=[ProviderHealth.provider_id]
        )
    )

    db.execute(statement)

    return db.execute(
        select(ProviderHealth)
        .where(ProviderHealth.provider_id == provider_id)
        .with_for_update()
    ).scalar_one()


def claim_provider(provider_id) -> int | None:
    """Claim a provider and return its current generation.

    Returns None when the circuit is open or another probe owns
    the half-open recovery attempt.
    """

    with SessionLocal() as db:
        with db.begin():
            health = _locked_health(db, provider_id)
            now = _now()

            if health.circuit_state == "closed":
                return health.generation

            if health.circuit_state == "open":
                if (
                    health.next_attempt_at is None
                    or now < health.next_attempt_at
                ):
                    return None

                health.circuit_state = "half_open"
                health.generation += 1
                health.probe_started_at = now

                return health.generation

            if health.circuit_state == "half_open":
                lease_expired = (
                    health.probe_started_at is None
                    or now >= (
                        health.probe_started_at
                        + timedelta(
                            seconds=settings.CIRCUIT_BREAKER_PROBE_LEASE
                        )
                    )
                )

                if lease_expired:
                    health.generation += 1
                    health.probe_started_at = now

                    return health.generation

                return None

            return None


def record_provider_success(
    provider_id,
    generation: int,
) -> bool:
    """Record success only if the request generation is current."""

    with SessionLocal() as db:
        with db.begin():
            health = _locked_health(db, provider_id)

            if health.generation != generation:
                return False

            health.circuit_state = "closed"
            health.failure_count = 0
            health.success_count += 1
            health.opened_at = None
            health.last_failure_at = None
            health.next_attempt_at = None
            health.probe_started_at = None

            health.generation += 1

            return True


def record_provider_failure(
    provider_id,
    generation: int,
) -> bool:
    """Record availability failure only for the current generation."""

    with SessionLocal() as db:
        with db.begin():
            health = _locked_health(db, provider_id)

            if health.generation != generation:
                return False

            now = _now()

            health.failure_count += 1
            health.last_failure_at = now
            health.probe_started_at = None

            if (
                health.circuit_state == "half_open"
                or health.failure_count
                >= settings.CIRCUIT_BREAKER_FAILURE_THRESHOLD
            ):
                health.circuit_state = "open"
                health.opened_at = now
                health.next_attempt_at = (
                    now
                    + timedelta(
                        seconds=settings.CIRCUIT_BREAKER_RECOVERY_TIMEOUT
                    )
                )

                health.generation += 1

            return True
