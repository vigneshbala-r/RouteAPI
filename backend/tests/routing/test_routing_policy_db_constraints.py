import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal
from app.models.identity import Tenant
from app.models.routing import RoutingPolicy


def _cleanup(db, tenant_id=None, policy_ids=None):
    if policy_ids:
        db.query(RoutingPolicy).filter(RoutingPolicy.id.in_(policy_ids)).delete(synchronize_session=False)
    if tenant_id is not None:
        db.query(Tenant).filter(Tenant.id == tenant_id).delete(synchronize_session=False)
    db.commit()


def test_db_enforces_single_active_global_routing_policy():
    suffix = uuid.uuid4().hex
    policy_ids = []
    with SessionLocal() as db:
        try:
            p1 = RoutingPolicy(tenant_id=None, name=f"global-a-{suffix}", strategy="priority", is_active=True)
            db.add(p1)
            db.commit()
            db.refresh(p1)
            policy_ids.append(p1.id)

            p2 = RoutingPolicy(tenant_id=None, name=f"global-b-{suffix}", strategy="priority", is_active=True)
            db.add(p2)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
        finally:
            _cleanup(db, policy_ids=policy_ids)


def test_db_allows_multiple_inactive_global_routing_policies():
    suffix = uuid.uuid4().hex
    policy_ids = []
    with SessionLocal() as db:
        try:
            for i in range(2):
                p = RoutingPolicy(tenant_id=None, name=f"global-inactive-{i}-{suffix}", strategy="priority", is_active=False)
                db.add(p)
                db.commit()
                db.refresh(p)
                policy_ids.append(p.id)
        finally:
            _cleanup(db, policy_ids=policy_ids)


def test_db_enforces_single_active_tenant_routing_policy():
    suffix = uuid.uuid4().hex
    policy_ids = []
    tenant_id = None
    with SessionLocal() as db:
        try:
            tenant = Tenant(name=f"Tenant {suffix}", slug=f"tenant-{suffix}", is_active=True)
            db.add(tenant)
            db.commit()
            db.refresh(tenant)
            tenant_id = tenant.id

            p1 = RoutingPolicy(tenant_id=tenant.id, name=f"tenant-a-{suffix}", strategy="priority", is_active=True)
            db.add(p1)
            db.commit()
            db.refresh(p1)
            policy_ids.append(p1.id)

            p2 = RoutingPolicy(tenant_id=tenant.id, name=f"tenant-b-{suffix}", strategy="priority", is_active=True)
            db.add(p2)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
        finally:
            _cleanup(db, tenant_id=tenant_id, policy_ids=policy_ids)


def test_db_allows_active_policies_for_different_tenants():
    suffix = uuid.uuid4().hex
    policy_ids = []
    tenant_ids = []
    with SessionLocal() as db:
        try:
            for i in range(2):
                tenant = Tenant(name=f"Tenant {i} {suffix}", slug=f"tenant-{i}-{suffix}", is_active=True)
                db.add(tenant)
                db.commit()
                db.refresh(tenant)
                tenant_ids.append(tenant.id)

                p = RoutingPolicy(tenant_id=tenant.id, name=f"tenant-pol-{i}-{suffix}", strategy="priority", is_active=True)
                db.add(p)
                db.commit()
                db.refresh(p)
                policy_ids.append(p.id)
        finally:
            # delete policies then tenants
            if policy_ids:
                db.query(RoutingPolicy).filter(RoutingPolicy.id.in_(policy_ids)).delete(synchronize_session=False)
            for tid in tenant_ids:
                db.query(Tenant).filter(Tenant.id == tid).delete(synchronize_session=False)
            db.commit()
