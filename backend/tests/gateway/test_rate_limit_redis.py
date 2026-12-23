"""Exercise the Redis-backed rate-limit path with fakeredis.

No Redis server is required; fakeredis implements the Redis commands used by
app.services.rate_limit, so the same code path that runs in production is
executed here.
"""

import fakeredis
import pytest

import app.services.rate_limit as rate_limit


@pytest.fixture
def fake_redis(monkeypatch):
    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(rate_limit, "redis_client", client)
    monkeypatch.setattr(rate_limit, "_redis_ok_until", 0.0)
    monkeypatch.setattr(rate_limit, "_redis_down_until", 0.0)
    monkeypatch.setattr(rate_limit, "_redis_fallback_warned", False)
    rate_limit.reset_in_memory_state_for_tests()
    yield client
    client.flushall()
    rate_limit.reset_in_memory_state_for_tests()


def test_redis_is_preferred_when_available(fake_redis):
    assert rate_limit._redis_available() is True

    count, reset_at, ttl = rate_limit._incr_window("scope-1", "rpm", 3, 60)
    assert count == 3
    assert ttl > 0

    # The counter lives in Redis, not in the in-memory fallback.
    keys = fake_redis.keys("*")
    assert len(keys) == 1
    assert rate_limit._mem_counters == {}

    count, _ = rate_limit._get_window_count("scope-1", "rpm", 60)
    assert count == 3

    rate_limit._decr_window("scope-1", "rpm", 2, 60)
    count, _ = rate_limit._get_window_count("scope-1", "rpm", 60)
    assert count == 1


def test_redis_concurrency_lease_roundtrip(fake_redis):
    ok, current = rate_limit.acquire_concurrency("scope-c", 2)
    assert ok is True
    assert current == 1

    ok, current = rate_limit.acquire_concurrency("scope-c", 2)
    assert ok is True
    assert current == 2

    ok, current = rate_limit.acquire_concurrency("scope-c", 2)
    assert ok is False
    assert current == 2

    rate_limit.release_concurrency("scope-c")
    ok, current = rate_limit.acquire_concurrency("scope-c", 2)
    assert ok is True
    assert current == 2

    rate_limit.release_concurrency("scope-c")
    rate_limit.release_concurrency("scope-c")


def test_falls_back_to_memory_when_redis_is_down(monkeypatch):
    class DownRedis:
        def ping(self):
            raise ConnectionError("redis down")

        def __getattr__(self, name):
            raise ConnectionError("redis down")

    monkeypatch.setattr(rate_limit, "redis_client", DownRedis())
    monkeypatch.setattr(rate_limit, "_redis_ok_until", 0.0)
    monkeypatch.setattr(rate_limit, "_redis_down_until", 0.0)
    monkeypatch.setattr(rate_limit, "_redis_fallback_warned", False)
    rate_limit.reset_in_memory_state_for_tests()

    try:
        assert rate_limit._redis_available() is False

        count, _, _ = rate_limit._incr_window("scope-m", "rpm", 2, 60)
        assert count == 2

        # Counter was stored in the in-memory fallback.
        assert any("scope-m" in key for key in rate_limit._mem_counters)

        # Subsequent calls short-circuit on the cached "down" state
        # instead of hammering Redis on every request.
        assert rate_limit._redis_available() is False
    finally:
        rate_limit.reset_in_memory_state_for_tests()
