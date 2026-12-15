
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.routing import select_provider, select_providers


def make_query(first_result=None, all_result=None):
    query = MagicMock()
    query.filter.return_value = query
    query.join.return_value = query
    query.order_by.return_value = query
    query.first.return_value = first_result
    query.all.return_value = (
        all_result
        if all_result is not None
        else ([first_result] if first_result is not None else [])
    )
    return query


def test_legacy_fallback_returns_provider():
    expected = (
        SimpleNamespace(id="mapping-1"),
        SimpleNamespace(name="Provider A"),
    )

    db = MagicMock()
    db.query.side_effect = [
        make_query(None),
        make_query(None),
        make_query(all_result=[expected]),
    ]

    result = select_provider(
        db,
        SimpleNamespace(id="model-1", name="test-model"),
        "tenant-1",
    )

    assert result == expected
    assert db.query.call_count == 3


def test_tenant_policy_takes_precedence_over_global_policy():
    tenant_policy = SimpleNamespace(
        id="tenant-policy",
        name="Tenant policy",
    )

    expected = (
        SimpleNamespace(id="tenant-mapping"),
        SimpleNamespace(name="Tenant Provider"),
    )

    db = MagicMock()
    db.query.side_effect = [
        make_query(tenant_policy),
        make_query(all_result=[expected]),
    ]

    result = select_provider(
        db,
        SimpleNamespace(id="model-1", name="test-model"),
        "tenant-1",
    )

    assert result == expected
    assert db.query.call_count == 2


def test_global_policy_is_used_when_tenant_has_no_policy():
    global_policy = SimpleNamespace(
        id="global-policy",
        name="Global policy",
    )

    expected = (
        SimpleNamespace(id="global-mapping"),
        SimpleNamespace(name="Global Provider"),
    )

    db = MagicMock()
    db.query.side_effect = [
        make_query(None),
        make_query(global_policy),
        make_query(all_result=[expected]),
    ]

    result = select_provider(
        db,
        SimpleNamespace(id="model-1", name="test-model"),
        "tenant-1",
    )

    assert result == expected
    assert db.query.call_count == 3


def test_tenant_policy_without_eligible_provider_raises_error():
    tenant_policy = SimpleNamespace(
        id="tenant-policy",
        name="Tenant policy",
    )

    db = MagicMock()
    db.query.side_effect = [
        make_query(tenant_policy),
        make_query(all_result=[]),
    ]

    with pytest.raises(
        LookupError,
        match="has no eligible provider",
    ):
        select_provider(
            db,
            SimpleNamespace(id="model-1", name="test-model"),
            "tenant-1",
        )

    assert db.query.call_count == 2


def test_select_providers_returns_all_ordered_candidates():
    first = (
        SimpleNamespace(id="mapping-1"),
        SimpleNamespace(name="Provider A"),
    )
    second = (
        SimpleNamespace(id="mapping-2"),
        SimpleNamespace(name="Provider B"),
    )

    db = MagicMock()
    db.query.side_effect = [
        make_query(None),
        make_query(None),
        make_query(all_result=[first, second]),
    ]

    result = select_providers(
        db,
        SimpleNamespace(id="model-1", name="test-model"),
        "tenant-1",
    )

    assert result == [first, second]
    assert db.query.call_count == 3
