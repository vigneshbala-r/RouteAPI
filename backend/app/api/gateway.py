
import hashlib
import json
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.api_keys import get_current_tenant
from app.core.database import get_db
from app.models.billing import Wallet, WalletTransaction
from app.models.catalog import Model
from app.models.gateway import GatewayRequest, UsageRecord
from app.models.identity import ApiKey
from app.providers.openai_provider import OpenAIProvider
from app.providers.schemas import ChatCompletionRequest
from app.services.billing import (
    reserve_wallet,
    settle_wallet,
    release_wallet,
)

router = APIRouter(prefix="/gateway", tags=["Gateway"])

MAX_INPUT_TOKENS = 30000
MAX_OUTPUT_TOKENS = 2048
TOKENS_PER_CHARACTER_ESTIMATE = 4
RESERVATION_BUFFER = Decimal("1.25")


def create_request_hash(payload: ChatCompletionRequest) -> str:
    """Create a stable SHA-256 fingerprint of the request body."""
    serialized = json.dumps(
        payload.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


@router.get("/test")
def test_gateway(
    api_key: ApiKey = Depends(get_current_tenant),
):
    return {
        "message": "API key authentication successful",
        "tenant_id": str(api_key.tenant_id),
        "tenant_name": api_key.tenant.name,
    }


@router.post("/chat")
async def chat_completion(
    payload: ChatCompletionRequest,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
    ),
    api_key: ApiKey = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    # Validate idempotency key.
    if idempotency_key is not None:
        if not idempotency_key.strip() or len(idempotency_key) > 255:
            raise HTTPException(
                status_code=422,
                detail="Idempotency-Key must contain 1-255 characters.",
            )

    request_hash = create_request_hash(payload)

    # Check idempotency before model lookup.
    # A successful request must remain replayable even if the model
    # is subsequently deactivated.
    if idempotency_key:
        existing_request = (
            db.query(GatewayRequest)
            .filter(
                GatewayRequest.tenant_id == api_key.tenant_id,
                GatewayRequest.idempotency_key == idempotency_key,
            )
            .first()
        )

        if existing_request:
            if existing_request.request_hash != request_hash:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "This Idempotency-Key was already used "
                        "with a different request payload."
                    ),
                )

            if (
                existing_request.status == "success"
                and existing_request.response_data is not None
            ):
                return existing_request.response_data

            raise HTTPException(
                status_code=409,
                detail=(
                    "This idempotency key has already been used "
                    "or is processing."
                ),
            )

    model_record = (
        db.query(Model)
        .filter(
            Model.name == payload.model,
            Model.is_active.is_(True),
        )
        .first()
    )

    if not model_record:
        raise HTTPException(
            status_code=404,
            detail="Model not found or inactive in RouteAPI",
        )

    if payload.max_tokens > MAX_OUTPUT_TOKENS:
        raise HTTPException(
            status_code=422,
            detail="Maximum output token limit exceeded",
        )

    # Estimate input tokens.
    estimated_input_tokens = sum(
        max(
            1,
            (
                len(message.content)
                + TOKENS_PER_CHARACTER_ESTIMATE
                - 1
            ) // TOKENS_PER_CHARACTER_ESTIMATE,
        )
        for message in payload.messages
    )

    if estimated_input_tokens > MAX_INPUT_TOKENS:
        raise HTTPException(
            status_code=422,
            detail="Estimated input token limit exceeded",
        )

    input_price = Decimal(str(model_record.input_price))
    output_price = Decimal(str(model_record.output_price))

    # Estimate maximum request cost.
    estimated_cost = (
        Decimal(MAX_INPUT_TOKENS) * input_price
        + Decimal(MAX_OUTPUT_TOKENS) * output_price
    ) / Decimal("1000000")

    reserve_amount = estimated_cost * RESERVATION_BUFFER

    wallet = (
        db.query(Wallet)
        .filter(Wallet.tenant_id == api_key.tenant_id)
        .with_for_update()
        .first()
    )

    if not wallet:
        raise HTTPException(
            status_code=404,
            detail="Wallet not found",
        )

    available_balance = wallet.balance - wallet.reserved_balance

    if available_balance < reserve_amount:
        raise HTTPException(
            status_code=402,
            detail=(
                "Insufficient available wallet balance for "
                "the maximum request reservation."
            ),
        )

    gateway_request = GatewayRequest(
        tenant_id=api_key.tenant_id,
        api_key_id=api_key.id,
        model_id=model_record.id,
        status="pending",
        idempotency_key=idempotency_key,
        request_hash=request_hash,
    )

    request_id = None
    provider_succeeded = False
    reserved_amount = None

    try:
        db.add(gateway_request)
        db.flush()

        request_id = gateway_request.id

        reserved_amount = reserve_wallet(
            db,
            wallet,
            str(request_id),
            reserve_amount,
        )

        # Persist request and reservation before calling provider.
        db.commit()

        provider = OpenAIProvider()

        messages = [
            message.model_dump()
            for message in payload.messages
        ]

        result = await provider.generate(
            model=payload.model,
            messages=messages,
            temperature=payload.temperature,
            max_tokens=payload.max_tokens,
        )

        provider_succeeded = True

        # Provider must return valid usage information.
        usage = result.get("usage")

        if not isinstance(usage, dict):
            raise ValueError(
                "Provider response is missing valid usage information"
            )

        if (
            "prompt_tokens" not in usage
            or "completion_tokens" not in usage
        ):
            raise ValueError(
                "Provider response is missing token usage fields"
            )

        input_tokens = int(usage["prompt_tokens"])
        output_tokens = int(usage["completion_tokens"])

        if input_tokens < 0 or output_tokens < 0:
            raise ValueError("Provider returned invalid token usage")

        if (
            input_tokens > MAX_INPUT_TOKENS
            or output_tokens > MAX_OUTPUT_TOKENS
        ):
            raise ValueError(
                "Provider returned token usage above configured limits"
            )

        total_cost = (
            Decimal(input_tokens) * input_price
            + Decimal(output_tokens) * output_price
        ) / Decimal("1000000")

        # Lock wallet and reservation before settlement.
        wallet = (
            db.query(Wallet)
            .filter(Wallet.id == wallet.id)
            .with_for_update()
            .first()
        )

        reservation = (
            db.query(WalletTransaction)
            .filter(
                WalletTransaction.reference_id
                == f"{request_id}:reservation"
            )
            .with_for_update()
            .first()
        )

        if not wallet or not reservation:
            raise ValueError(
                "Wallet or reservation not found during settlement"
            )

        settle_wallet(
            db,
            wallet,
            reservation,
            total_cost,
            reserved_amount,
            str(request_id),
        )

        gateway_request = (
            db.query(GatewayRequest)
            .filter(GatewayRequest.id == request_id)
            .with_for_update()
            .one()
        )

        gateway_request.status = "success"

        db.add(
            UsageRecord(
                request_id=request_id,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                total_cost=total_cost,
            )
        )

        # Save the complete response in the same transaction
        # as wallet settlement and usage recording.
        response_body = {
            "tenant_id": str(api_key.tenant_id),
            "result": result,
            "usage_saved": True,
            "cost_inr": str(total_cost),
            "wallet_balance": str(wallet.balance),
            "reserved_balance": str(wallet.reserved_balance),
        }

        gateway_request.response_data = response_body

        db.commit()

        return response_body

    except IntegrityError as exc:
        db.rollback()

        # Handle simultaneous requests using the same idempotency key.
        constraint_name = getattr(
            getattr(exc.orig, "diag", None),
            "constraint_name",
            None,
        )

        if constraint_name == "uq_gateway_request_idempotency":
            existing_request = (
                db.query(GatewayRequest)
                .filter(
                    GatewayRequest.tenant_id == api_key.tenant_id,
                    GatewayRequest.idempotency_key == idempotency_key,
                )
                .first()
            )

            if (
                existing_request
                and existing_request.request_hash == request_hash
                and existing_request.status == "success"
                and existing_request.response_data is not None
            ):
                return existing_request.response_data

            raise HTTPException(
                status_code=409,
                detail=(
                    "This idempotency key is already being processed "
                    "or has already been used."
                ),
            ) from exc

        raise HTTPException(
            status_code=500,
            detail="Database integrity error during gateway request.",
        ) from exc

    except Exception as exc:
        db.rollback()

        if request_id is not None and not provider_succeeded:
            try:
                wallet = (
                    db.query(Wallet)
                    .filter(Wallet.tenant_id == api_key.tenant_id)
                    .with_for_update()
                    .first()
                )

                reservation = (
                    db.query(WalletTransaction)
                    .filter(
                        WalletTransaction.reference_id
                        == f"{request_id}:reservation"
                    )
                    .with_for_update()
                    .first()
                )

                if (
                    wallet
                    and reservation
                    and reservation.status == "pending"
                ):
                    release_wallet(
                        wallet,
                        reservation,
                        reservation.amount,
                    )

                failed_request = (
                    db.query(GatewayRequest)
                    .filter(GatewayRequest.id == request_id)
                    .first()
                )

                if failed_request:
                    failed_request.status = "failed"

                db.commit()

            except Exception:
                db.rollback()
                print(
                    "BILLING RELEASE REQUIRED: "
                    f"request_id={request_id}"
                )

        elif request_id is not None and provider_succeeded:
            print(
                "BILLING RECONCILIATION REQUIRED: "
                f"request_id={request_id}, error={exc}"
            )

        print(
            f"Gateway Error: {type(exc).__name__}: {exc}"
        )

        if isinstance(exc, HTTPException):
            raise exc

        if provider_succeeded:
            raise HTTPException(
                status_code=500,
                detail=(
                    "Provider succeeded but billing settlement requires "
                    "reconciliation. Contact support with the request ID: "
                    f"{request_id}"
                ),
            ) from exc

        raise HTTPException(
            status_code=502,
            detail="AI provider request or billing failed",
        ) from exc


@router.get("/usage")
def get_usage(
    api_key: ApiKey = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    records = (
        db.query(UsageRecord)
        .join(GatewayRequest)
        .filter(
            GatewayRequest.tenant_id == api_key.tenant_id
        )
        .order_by(UsageRecord.created_at.desc())
        .all()
    )

    total_input_tokens = sum(
        record.input_tokens for record in records
    )

    total_output_tokens = sum(
        record.output_tokens for record in records
    )

    total_cost = sum(
        (record.total_cost for record in records),
        Decimal("0"),
    )

    return {
        "total_requests": len(records),
        "total_input_tokens": total_input_tokens,
        "total_output_tokens": total_output_tokens,
        "total_tokens": total_input_tokens + total_output_tokens,
        "total_cost_inr": str(total_cost),
        "records": [
            {
                "request_id": str(record.request_id),
                "input_tokens": record.input_tokens,
                "output_tokens": record.output_tokens,
                "total_cost_inr": str(record.total_cost),
                "created_at": record.created_at,
            }
            for record in records
        ],
    }


@router.get("/wallet")
def get_wallet(
    api_key: ApiKey = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    wallet = (
        db.query(Wallet)
        .filter(Wallet.tenant_id == api_key.tenant_id)
        .first()
    )

    if not wallet:
        raise HTTPException(
            status_code=404,
            detail="Wallet not found",
        )

    return {
        "currency": wallet.currency,
        "balance": str(wallet.balance),
        "reserved_balance": str(wallet.reserved_balance),
        "available_balance": str(
            wallet.balance - wallet.reserved_balance
        ),
    }
