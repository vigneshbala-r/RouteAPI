
from sqlalchemy.orm import Session

from app.models.catalog import Model, Provider, ProviderModel
from app.models.routing import RoutingPolicy, RoutingPolicyModel


def select_providers(
    db: Session,
    model_record: Model,
    tenant_id,
):
    """
    Return eligible providers in routing priority order.

    Precedence:
    1. Active tenant-specific policy.
    2. Active global policy.
    3. Legacy ProviderModel priority fallback.

    An active policy with no eligible mappings fails closed.
    """

    policy = (
        db.query(RoutingPolicy)
        .filter(
            RoutingPolicy.tenant_id == tenant_id,
            RoutingPolicy.is_active.is_(True),
        )
        .order_by(RoutingPolicy.id.asc())
        .first()
    )

    if policy is None:
        policy = (
            db.query(RoutingPolicy)
            .filter(
                RoutingPolicy.tenant_id.is_(None),
                RoutingPolicy.is_active.is_(True),
            )
            .order_by(RoutingPolicy.id.asc())
            .first()
        )

    query = (
        db.query(ProviderModel, Provider)
        .join(
            Provider,
            Provider.id == ProviderModel.provider_id,
        )
        .filter(
            ProviderModel.model_id == model_record.id,
            ProviderModel.is_active.is_(True),
            Provider.is_active.is_(True),
        )
    )

    if policy is not None:
        results = (
            query.join(
                RoutingPolicyModel,
                RoutingPolicyModel.provider_model_id
                == ProviderModel.id,
            )
            .filter(
                RoutingPolicyModel.routing_policy_id == policy.id,
                RoutingPolicyModel.is_enabled.is_(True),
            )
            .order_by(
                RoutingPolicyModel.priority.asc(),
                ProviderModel.priority.asc(),
                ProviderModel.id.asc(),
            )
            .all()
        )

        if not results:
            raise LookupError(
                f"Active routing policy '{policy.name}' "
                f"has no eligible provider for model "
                f"'{model_record.name}'."
            )

        return results

    return (
        query.order_by(
            ProviderModel.priority.asc(),
            ProviderModel.id.asc(),
        ).all()
    )


def select_provider(
    db: Session,
    model_record: Model,
    tenant_id,
):
    """Backward-compatible selection of the first eligible provider."""

    providers = select_providers(
        db,
        model_record,
        tenant_id,
    )

    return providers[0] if providers else None
