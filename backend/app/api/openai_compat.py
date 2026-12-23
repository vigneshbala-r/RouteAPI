
"""OpenAI-compatible /v1 aliases.

These routes mirror the OpenAI wire format so existing OpenAI SDK clients can
talk to RouteAPI by changing only the base URL. Authentication accepts either
``X-API-Key`` or ``Authorization: Bearer rt_live_...``. All requests are
delegated to the regular gateway path, so routing, rate limiting, idempotency,
circuit breakers, and billing behave exactly as on /gateway/chat.
"""

from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy.orm import Session

from app.auth.api_keys import resolve_api_key
from app.api.gateway import chat_completion
from app.core.database import get_db
from app.models.catalog import Model
from app.models.identity import ApiKey
from app.providers.schemas import ChatCompletionRequest

router = APIRouter(prefix="/v1", tags=["OpenAI Compatibility"])


def get_current_tenant_compat(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> ApiKey:
    raw_key = x_api_key
    if not raw_key and authorization:
        scheme, _, credentials = authorization.partition(" ")
        if scheme.lower() == "bearer" and credentials.strip():
            raw_key = credentials.strip()
    if not raw_key:
        raise HTTPException(
            status_code=401,
            detail="API key required. Send X-API-Key or Authorization: Bearer.",
        )
    return resolve_api_key(raw_key, db)


def _model_object(model: Model) -> dict:
    return {
        "id": str(model.id),
        "object": "model",
        "name": model.name,
        "display_name": model.display_name,
        "created": int(model.created_at.timestamp()),
        "owned_by": "routeapi",
        "pricing": {
            "input_per_million": str(model.input_price),
            "output_per_million": str(model.output_price),
            "currency": "INR",
        },
    }


@router.get("/models")
def list_models_compat(
    api_key: ApiKey = Depends(get_current_tenant_compat),
    db: Session = Depends(get_db),
):
    models = (
        db.query(Model)
        .filter(Model.is_active.is_(True))
        .order_by(Model.name.asc())
        .all()
    )
    return {
        "object": "list",
        "data": [_model_object(model) for model in models],
    }


@router.get("/models/{model_id}")
def get_model_compat(
    model_id: UUID,
    api_key: ApiKey = Depends(get_current_tenant_compat),
    db: Session = Depends(get_db),
):
    model = (
        db.query(Model)
        .filter(
            Model.id == model_id,
            Model.is_active.is_(True),
        )
        .first()
    )
    if not model:
        raise HTTPException(
            status_code=404,
            detail="Model not found or inactive",
        )
    return _model_object(model)


@router.post("/chat/completions")
async def chat_completions_compat(
    payload: ChatCompletionRequest,
    response: Response,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
    ),
    api_key: ApiKey = Depends(get_current_tenant_compat),
    db: Session = Depends(get_db),
):
    body = await chat_completion(
        payload=payload,
        response=response,
        idempotency_key=idempotency_key,
        api_key=api_key,
        db=db,
    )

    result = body.get("result") or {}

    return {
        "id": result.get("id") or f"chatcmpl-{uuid4().hex}",
        "object": "chat.completion",
        "created": int(__import__("time").time()),
        "model": payload.model,
        "choices": result.get("choices", []),
        "usage": result.get("usage"),
        "routeapi": {
            "tenant_id": body.get("tenant_id"),
            "cost_inr": body.get("cost_inr"),
            "wallet_balance": body.get("wallet_balance"),
            "reserved_balance": body.get("reserved_balance"),
        },
    }
