from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.redis import redis_client
from app.models.rate_limit import RateLimitPolicy


@dataclass
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    reset_at: int
    scope: str
    window: str
    retry_after_seconds: int | None = None
    detail: str | None = None


class RateLimitError(Exception):
    def __init__(self, decision: RateLimitDecision):
        self.decision = decision
        super().__init__(decision.detail or "Rate limit exceeded")


_LIMIT_DETAILS = {
    "rpm": "requests per minute exceeded",
    "rpd": "requests per day exceeded",
    "tpm": "tokens per minute exceeded",
    "tpd": "tokens per day exceeded",
}


def _limit_detail(window: str) -> str:
    return _LIMIT_DETAILS.get(window, "limit exceeded")


# In-memory fallback (single-process). Used when Redis is unavailable.
_mem_lock = threading.Lock()
_mem_counters: dict[str, tuple[int, int]] = {}  # key -> (value, expires_at)
_mem_inflight: dict[str, int] = {}

_redis_ok_until: float = 0.0
_redis_down_until: float = 0.0

logger = logging.getLogger("routeapi.rate_limit")
_redis_fallback_warned = False


def _redis_available() -> bool:
    global _redis_ok_until, _redis_down_until, _redis_fallback_warned
    now = time.time()
    if now < _redis_ok_until:
        return True
    if now < _redis_down_until:
        return False
    try:
        ok = bool(redis_client.ping())
    except Exception:
        ok = False
    if ok:
        _redis_ok_until = now + 30.0
        _redis_down_until = 0.0
        _redis_fallback_warned = False
    else:
        _redis_down_until = now + 5.0
        _redis_ok_until = 0.0
        if not _redis_fallback_warned:
            _redis_fallback_warned = True
            logger.warning(
                "Redis unavailable; rate limiting is using the "
                "single-process in-memory fallback. Counters are not "
                "shared across workers or instances."
            )
    return ok


def _redis() -> Any:
    return redis_client


def _now() -> int:
    return int(time.time())


def _window_reset(window_seconds: int, now: int | None = None) -> int:
    now = _now() if now is None else now
    return ((now // window_seconds) + 1) * window_seconds


def _window_key(scope_id: str, name: str, window_seconds: int, now: int | None = None) -> tuple[str, int]:
    now = _now() if now is None else now
    bucket = now // window_seconds
    reset_at = (bucket + 1) * window_seconds
    key = f"{settings.RATE_LIMIT_REDIS_PREFIX}:{scope_id}:{name}:{bucket}"
    return key, reset_at


def _pick_policy(db: Session, tenant_id, api_key_id) -> RateLimitPolicy | None:
    scopes = [
        (tenant_id, api_key_id),
        (tenant_id, None),
        (None, None),
    ]
    for t_id, k_id in scopes:
        q = db.query(RateLimitPolicy).filter(RateLimitPolicy.is_active.is_(True))
        if t_id is None:
            q = q.filter(RateLimitPolicy.tenant_id.is_(None))
        else:
            q = q.filter(RateLimitPolicy.tenant_id == t_id)
        if k_id is None:
            q = q.filter(RateLimitPolicy.api_key_id.is_(None))
        else:
            q = q.filter(RateLimitPolicy.api_key_id == k_id)
        policy = q.order_by(RateLimitPolicy.created_at.desc()).first()
        if policy is not None:
            return policy
    return None


def _default_limits() -> dict[str, Any]:
    return {
        "requests_per_minute": settings.DEFAULT_RPM_LIMIT,
        "requests_per_day": settings.DEFAULT_RPD_LIMIT,
        "tokens_per_minute": settings.DEFAULT_TPM_LIMIT,
        "tokens_per_day": settings.DEFAULT_TPD_LIMIT,
        "max_concurrent_requests": settings.DEFAULT_MAX_CONCURRENT_REQUESTS,
        "policy_id": None,
    }


def _limits_from_policy(policy: RateLimitPolicy | None) -> dict[str, Any]:
    defaults = _default_limits()
    if policy is None:
        return defaults
    return {
        "requests_per_minute": (
            policy.requests_per_minute
            if policy.requests_per_minute is not None
            else defaults["requests_per_minute"]
        ),
        "requests_per_day": (
            policy.requests_per_day
            if policy.requests_per_day is not None
            else defaults["requests_per_day"]
        ),
        "tokens_per_minute": (
            policy.tokens_per_minute
            if policy.tokens_per_minute is not None
            else defaults["tokens_per_minute"]
        ),
        "tokens_per_day": (
            policy.tokens_per_day
            if policy.tokens_per_day is not None
            else defaults["tokens_per_day"]
        ),
        "max_concurrent_requests": (
            policy.max_concurrent_requests
            if policy.max_concurrent_requests is not None
            else defaults["max_concurrent_requests"]
        ),
        "policy_id": str(policy.id),
    }


def resolve_scope_limits(db: Session, tenant_id, api_key_id) -> dict[str, dict[str, Any]]:
    """Resolve effective limits for tenant and API-key scopes independently.

    Tenant scope considers tenant/global policies. API-key scope considers
    API-key/tenant/global policies, allowing a key-specific quota to be
    stricter or looser than its tenant default.
    """
    if not settings.RATE_LIMIT_ENABLED:
        return {"tenant": _default_limits(), "api_key": _default_limits()}

    try:
        nested = db.begin_nested()
        try:
            tenant_policy = _pick_policy(db, tenant_id, None)
            api_key_policy = _pick_policy(db, tenant_id, api_key_id)
            nested.commit()
        except Exception:
            nested.rollback()
            raise
    except Exception:
        # Missing table / DB issue should not take down gateway; fall back to defaults.
        return {"tenant": _default_limits(), "api_key": _default_limits()}

    return {
        "tenant": _limits_from_policy(tenant_policy),
        "api_key": _limits_from_policy(api_key_policy),
    }


def resolve_limits(db: Session, tenant_id, api_key_id) -> dict[str, Any]:
    """Back-compatible effective view used for response headers."""
    scoped = resolve_scope_limits(db, tenant_id, api_key_id)
    effective = dict(scoped["tenant"])
    effective["tenant"] = scoped["tenant"]
    effective["api_key"] = scoped["api_key"]
    return effective


def _mem_get(key: str, now: int) -> int:
    item = _mem_counters.get(key)
    if not item:
        return 0
    val, exp = item
    if exp <= now:
        _mem_counters.pop(key, None)
        return 0
    return int(val)


def _mem_incr(key: str, amount: int, ttl_seconds: int, now: int) -> int:
    current = _mem_get(key, now)
    new_val = current + amount
    _mem_counters[key] = (new_val, now + ttl_seconds)
    return new_val


def _mem_decr(key: str, amount: int, now: int) -> None:
    current = _mem_get(key, now)
    if current <= amount:
        _mem_counters.pop(key, None)
    else:
        item = _mem_counters.get(key)
        if item:
            _mem_counters[key] = (current - amount, item[1])


def _incr_window(scope_id: str, name: str, amount: int, window_seconds: int) -> tuple[int, int, int]:
    key, reset_at = _window_key(scope_id, name, window_seconds)
    now = _now()
    if _redis_available():
        r = _redis()
        pipe = r.pipeline()
        pipe.incrby(key, amount)
        pipe.ttl(key)
        count, ttl = pipe.execute()
        if ttl is None or ttl < 0:
            r.expire(key, window_seconds + 5)
            ttl = window_seconds
        return int(count), reset_at, int(ttl)
    with _mem_lock:
        count = _mem_incr(key, amount, window_seconds + 5, now)
    return int(count), reset_at, window_seconds


def _get_window_count(scope_id: str, name: str, window_seconds: int) -> tuple[int, int]:
    key, reset_at = _window_key(scope_id, name, window_seconds)
    now = _now()
    if _redis_available():
        val = _redis().get(key)
        return (int(val) if val is not None else 0), reset_at
    with _mem_lock:
        return _mem_get(key, now), reset_at


def _decr_window(scope_id: str, name: str, amount: int, window_seconds: int) -> None:
    if amount <= 0:
        return
    key, _ = _window_key(scope_id, name, window_seconds)
    now = _now()
    if _redis_available():
        try:
            _redis().decrby(key, amount)
        except Exception:
            pass
        return
    with _mem_lock:
        _mem_decr(key, amount, now)


def _concurrency_key(scope_id: str) -> str:
    return f"{settings.RATE_LIMIT_REDIS_PREFIX}:{scope_id}:inflight"


def acquire_concurrency(scope_id: str, limit: int) -> tuple[bool, int]:
    key = _concurrency_key(scope_id)
    if _redis_available():
        r = _redis()
        lua = """
        local current = tonumber(redis.call('GET', KEYS[1]) or '0')
        local limit = tonumber(ARGV[1])
        if current >= limit then
          return {0, current}
        end
        current = redis.call('INCR', KEYS[1])
        redis.call('EXPIRE', KEYS[1], 300)
        return {1, current}
        """
        try:
            ok, current = r.eval(lua, 1, key, int(limit))
            return bool(int(ok)), int(current)
        except Exception:
            current = int(r.get(key) or 0)
            if current >= limit:
                return False, current
            current = int(r.incr(key))
            r.expire(key, 300)
            return True, current
    with _mem_lock:
        current = int(_mem_inflight.get(key, 0))
        if current >= limit:
            return False, current
        current += 1
        _mem_inflight[key] = current
        return True, current


def release_concurrency(scope_id: str) -> None:
    key = _concurrency_key(scope_id)
    if _redis_available():
        r = _redis()
        lua = """
        local current = tonumber(redis.call('GET', KEYS[1]) or '0')
        if current <= 1 then
          redis.call('DEL', KEYS[1])
          return 0
        end
        return redis.call('DECR', KEYS[1])
        """
        try:
            r.eval(lua, 1, key)
            return
        except Exception:
            try:
                val = int(r.get(key) or 0)
                if val <= 1:
                    r.delete(key)
                else:
                    r.decr(key)
            except Exception:
                pass
            return
    with _mem_lock:
        current = int(_mem_inflight.get(key, 0))
        if current <= 1:
            _mem_inflight.pop(key, None)
        else:
            _mem_inflight[key] = current - 1


def check_and_consume_request(db: Session, *, tenant_id, api_key_id, estimated_tokens: int) -> dict[str, Any]:
    scoped = resolve_scope_limits(db, tenant_id, api_key_id)
    tenant_limits = scoped["tenant"]
    api_key_limits = scoped["api_key"]
    if not settings.RATE_LIMIT_ENABLED:
        return {
            "limits": tenant_limits,
            "scope_id": f"tenant:{tenant_id}",
            "api_scope_id": f"api_key:{api_key_id}",
            "estimated_tokens": max(0, int(estimated_tokens)),
            "consumed": [],
            "concurrency": {"limit": None, "tenant_inflight": 0, "api_key_inflight": 0},
            "disabled": True,
            "headers": {
                "X-RateLimit-Policy": "disabled",
            },
        }

    scope_id = f"tenant:{tenant_id}"
    api_scope_id = f"api_key:{api_key_id}"
    now = _now()
    est = max(0, int(estimated_tokens))

    checks: list[tuple[str, str, int, int, str]] = []
    window_defs = (
        ("requests_per_minute", "rpm", 60, 1),
        ("requests_per_day", "rpd", 86400, 1),
        ("tokens_per_minute", "tpm", 60, est),
        ("tokens_per_day", "tpd", 86400, est),
    )
    for limit_key, name, window_seconds, amount in window_defs:
        tenant_limit = int(tenant_limits[limit_key] or 0)
        api_key_limit = int(api_key_limits[limit_key] or 0)
        if tenant_limit:
            checks.append(
                (scope_id, name, tenant_limit, amount, f"Tenant {_limit_detail(name)}")
            )
        if api_key_limit:
            checks.append(
                (api_scope_id, name, api_key_limit, amount, f"API key {_limit_detail(name)}")
            )

    window_seconds = {"rpm": 60, "rpd": 86400, "tpm": 60, "tpd": 86400}

    for sid, name, limit, amount, detail in checks:
        current, reset_at = _get_window_count(sid, name, window_seconds[name])
        if current + amount > limit:
            retry_after = max(1, reset_at - now)
            raise RateLimitError(RateLimitDecision(
                allowed=False, limit=limit, remaining=max(0, limit - current), reset_at=reset_at,
                scope=sid, window=name, retry_after_seconds=retry_after, detail=detail,
            ))

    tenant_conc_limit = int(
        tenant_limits["max_concurrent_requests"] or settings.DEFAULT_MAX_CONCURRENT_REQUESTS
    )
    key_conc_limit = int(
        api_key_limits["max_concurrent_requests"] or settings.DEFAULT_MAX_CONCURRENT_REQUESTS
    )
    tenant_ok, tenant_inflight = acquire_concurrency(scope_id, tenant_conc_limit)
    if not tenant_ok:
        raise RateLimitError(RateLimitDecision(
            allowed=False, limit=tenant_conc_limit, remaining=0, reset_at=now + 1,
            scope=scope_id, window="concurrency", retry_after_seconds=1,
            detail="Tenant concurrent request limit exceeded",
        ))
    key_ok, key_inflight = acquire_concurrency(api_scope_id, key_conc_limit)
    if not key_ok:
        release_concurrency(scope_id)
        raise RateLimitError(RateLimitDecision(
            allowed=False, limit=key_conc_limit, remaining=0, reset_at=now + 1,
            scope=api_scope_id, window="concurrency", retry_after_seconds=1,
            detail="API key concurrent request limit exceeded",
        ))

    consumed: list[tuple[str, str, int, int]] = []
    try:
        for sid, name, limit, amount, detail in checks:
            count, reset_at, _ttl = _incr_window(sid, name, amount, window_seconds[name])
            consumed.append((sid, name, amount, window_seconds[name]))
            if count > limit:
                for csid, cname, camount, cwin in consumed:
                    _decr_window(csid, cname, camount, cwin)
                raise RateLimitError(RateLimitDecision(
                    allowed=False, limit=limit, remaining=0, reset_at=reset_at,
                    scope=sid, window=name, retry_after_seconds=max(1, reset_at - now), detail=detail,
                ))
    except Exception:
        release_concurrency(api_scope_id)
        release_concurrency(scope_id)
        raise

    rpm_limit = int(tenant_limits["requests_per_minute"] or 0)
    rpm_count, rpm_reset = _get_window_count(scope_id, "rpm", 60) if rpm_limit else (0, _window_reset(60, now))
    remaining = max(0, rpm_limit - rpm_count) if rpm_limit else 0

    return {
        "limits": tenant_limits,
        "scope_id": scope_id,
        "api_scope_id": api_scope_id,
        "estimated_tokens": est,
        "consumed": consumed,
        "concurrency": {
            "tenant_limit": tenant_conc_limit,
            "api_key_limit": key_conc_limit,
            "tenant_inflight": tenant_inflight,
            "api_key_inflight": key_inflight,
        },
        "headers": {
            "X-RateLimit-Limit": str(rpm_limit),
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Reset": str(rpm_reset),
            "X-RateLimit-Policy": "tenant+api_key;rpm+rpd+tpm+tpd+concurrency",
        },
    }


def reconcile_token_usage(*, tenant_id, api_key_id, estimated_tokens: int, actual_tokens: int) -> None:
    if not settings.RATE_LIMIT_ENABLED:
        return
    est = max(0, int(estimated_tokens))
    actual = max(0, int(actual_tokens))
    delta = actual - est
    if delta == 0:
        return
    for sid in (f"tenant:{tenant_id}", f"api_key:{api_key_id}"):
        for name, win in (("tpm", 60), ("tpd", 86400)):
            if delta > 0:
                _incr_window(sid, name, delta, win)
            else:
                _decr_window(sid, name, abs(delta), win)


def release_request_concurrency(lease: dict[str, Any] | None) -> None:
    if not lease:
        return
    if not settings.RATE_LIMIT_ENABLED or lease.get("disabled"):
        return
    release_concurrency(lease.get("api_scope_id", ""))
    release_concurrency(lease.get("scope_id", ""))


def reset_in_memory_state_for_tests() -> None:
    with _mem_lock:
        _mem_counters.clear()
        _mem_inflight.clear()
