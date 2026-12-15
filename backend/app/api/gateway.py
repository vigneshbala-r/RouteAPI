
import hashlib
import json
import time
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.api_keys import get_current_tenant
from app.core.database import get_db
from app.models.billing import Wallet, WalletTransaction
from app.models.catalog import Model
from app.models.gateway import GatewayRequest, ProviderAttempt, UsageRecord
from app.models.identity import ApiKey
from app.providers.factory import create_provider
from app.providers.exceptions import (
    ProviderAvailabilityError,
    ProviderOutcomeUnknown,
    ProviderRetryableError,
)
from app.providers.schemas import ChatCompletionRequest
from app.services.billing import (
    reserve_wallet,
    settle_wallet,
    release_wallet,
)
from app.services.circuit_breaker import (
    claim_provider,
    record_provider_failure,
    record_provider_success,
)
from app.services.routing import select_providers
from app.services.rate_limit import (
    RateLimitError,
    check_and_consume_request,
    reconcile_token_usage,
    release_request_concurrency,
)

router = APIRouter(prefix="/gateway", tags=["Gateway"])

MAX_INPUT_TOKENS = 30000
MAX_OUTPUT_TOKENS = 2048
TOKENS_PER_CHARACTER_ESTIMATE = 4
RESERVATION_BUFFER = Decimal("1.25")


def create_request_hash(payload: ChatCompletionRequest) -> str:
    serialized = json.dumps(
        payload.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


@router.get("/test")
def test_gateway(api_key: ApiKey = Depends(get_current_tenant)):
    return {
        "message": "API key authentication successful",
        "tenant_id": str(api_key.tenant_id),
        "tenant_name": api_key.tenant.name,
    }


@router.post("/chat")
async def chat_completion(
    payload: ChatCompletionRequest,
    response: Response,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
    ),
    api_key: ApiKey = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    if idempotency_key is not None:
        idempotency_key = idempotency_key.strip()

        if not idempotency_key or len(idempotency_key) > 255:
            raise HTTPException(
                status_code=422,
                detail="Idempotency-Key must contain 1-255 characters.",
            )

    request_hash = create_request_hash(payload)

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

    try:
        provider_candidates = select_providers(
            db,
            model_record,
            api_key.tenant_id,
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
        ) from exc

    if not provider_candidates:
        raise HTTPException(
            status_code=503,
            detail="No active provider is configured for this model.",
        )

    if payload.max_tokens > MAX_OUTPUT_TOKENS:
        raise HTTPException(
            status_code=422,
            detail="Maximum output token limit exceeded",
        )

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

    rate_limit_lease = None
    estimated_total_tokens = estimated_input_tokens + int(payload.max_tokens)
    try:
        rate_limit_lease = check_and_consume_request(
            db,
            tenant_id=api_key.tenant_id,
            api_key_id=api_key.id,
            estimated_tokens=estimated_total_tokens,
        )
    except RateLimitError as exc:
        headers = {
            "Retry-After": str(exc.decision.retry_after_seconds or 1),
            "X-RateLimit-Limit": str(exc.decision.limit),
            "X-RateLimit-Remaining": str(exc.decision.remaining),
            "X-RateLimit-Reset": str(exc.decision.reset_at),
            "X-RateLimit-Scope": exc.decision.scope,
            "X-RateLimit-Window": exc.decision.window,
        }
        raise HTTPException(
            status_code=429,
            detail=exc.decision.detail or "Rate limit exceeded",
            headers=headers,
        ) from exc

    for k, v in (rate_limit_lease.get("headers") or {}).items():
        response.headers[k] = v

    input_price = Decimal(str(model_record.input_price))
    output_price = Decimal(str(model_record.output_price))

    estimated_cost = (
        Decimal(estimated_input_tokens) * input_price
        + Decimal(payload.max_tokens) * output_price
    ) / Decimal("1000000")

    reserve_amount = (
        estimated_cost * RESERVATION_BUFFER
    ).quantize(Decimal("0.00000001"))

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
                "Insufficient available wallet balance "
                "for this request reservation."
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

    provider = None
    provider_attempt_id = None
    attempt_started_at = None
    circuit_generation = None
    current_provider_id = None

    availability_failures = 0
    circuit_open_skips = 0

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

        db.commit()

        messages = [
            message.model_dump()
            for message in payload.messages
        ]

        result = None

        for provider_mapping, provider_record in provider_candidates:

            provider = None
            provider_attempt_id = None
            attempt_started_at = None
            circuit_generation = None
            current_provider_id = provider_record.id

            provider = create_provider(provider_record)

            # Claim the provider and capture its health generation.
            circuit_generation = claim_provider(current_provider_id)

            if circuit_generation is None:
                circuit_open_skips += 1

                print(
                    "PROVIDER CIRCUIT OPEN: "
                    f"request_id={request_id}, "
                    f"provider_id={provider_record.id}"
                )

                continue

            provider_attempt = ProviderAttempt(
                request_id=request_id,
                provider_id=provider_mapping.provider_id,
                status="pending",
            )

            db.add(provider_attempt)
            db.flush()

            provider_attempt_id = provider_attempt.id

            db.commit()

            attempt_started_at = time.perf_counter()

            try:
                result = await provider.generate(
                    model=provider_mapping.provider_model_name,
                    messages=messages,
                    idempotency_key=f"routeapi-{request_id}",
                    temperature=payload.temperature,
                    max_tokens=payload.max_tokens,
                )

            except ProviderAvailabilityError as exc:
                availability_failures += 1

                attempt_latency_ms = int(
                    (time.perf_counter() - attempt_started_at) * 1000
                )

                failed_attempt = (
                    db.query(ProviderAttempt)
                    .filter(
                        ProviderAttempt.id == provider_attempt_id
                    )
                    .with_for_update()
                    .one()
                )

                failed_attempt.status = "failed"
                failed_attempt.provider_request_id = (
                    getattr(provider, "last_request_id", None)
                )
                failed_attempt.latency_ms = attempt_latency_ms
                failed_attempt.error_message = str(exc)[:1000]

                db.commit()

                try:
                    record_provider_failure(
                        provider_record.id,
                        circuit_generation,
                    )
                except Exception as health_exc:
                    print(
                        "PROVIDER HEALTH UPDATE FAILED: "
                        f"provider_id={provider_record.id}, "
                        f"error={health_exc}"
                    )

                print(
                    "PROVIDER AVAILABILITY FAILURE: "
                    f"request_id={request_id}, "
                    f"provider_id={provider_record.id}, "
                    f"error={exc}"
                )

                continue

            except ProviderRetryableError as exc:
                attempt_latency_ms = int(
                    (time.perf_counter() - attempt_started_at) * 1000
                )

                failed_attempt = (
                    db.query(ProviderAttempt)
                    .filter(
                        ProviderAttempt.id == provider_attempt_id
                    )
                    .with_for_update()
                    .one()
                )

                failed_attempt.status = "failed"
                failed_attempt.provider_request_id = (
                    getattr(provider, "last_request_id", None)
                )
                failed_attempt.latency_ms = attempt_latency_ms
                failed_attempt.error_message = str(exc)[:1000]

                db.commit()

                print(
                    "PROVIDER RATE LIMIT: "
                    f"request_id={request_id}, "
                    f"provider_id={provider_record.id}, "
                    f"error={exc}"
                )

                continue

            provider_succeeded = True

            attempt_latency_ms = int(
                (time.perf_counter() - attempt_started_at) * 1000
            )

            try:
                record_provider_success(
                    provider_record.id,
                    circuit_generation,
                )
            except Exception as health_exc:
                print(
                    "PROVIDER HEALTH SUCCESS UPDATE FAILED: "
                    f"provider_id={provider_record.id}, "
                    f"error={health_exc}"
                )

            successful_attempt = (
                db.query(ProviderAttempt)
                .filter(
                    ProviderAttempt.id == provider_attempt_id
                )
                .with_for_update()
                .one()
            )

            successful_attempt.status = "success"
            successful_attempt.provider_request_id = (
                provider.last_request_id
            )
            successful_attempt.latency_ms = attempt_latency_ms

            db.commit()

            break

        if not provider_succeeded:

            if availability_failures or circuit_open_skips:
                raise ProviderAvailabilityError(
                    "All available providers are unhealthy "
                    "or their circuits are open."
                )

            raise ProviderRetryableError(
                "All eligible providers exhausted their rate-limit retries."
            )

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

        try:
            reconcile_token_usage(
                tenant_id=api_key.tenant_id,
                api_key_id=api_key.id,
                estimated_tokens=estimated_total_tokens,
                actual_tokens=input_tokens + output_tokens,
            )
        except Exception:
            pass

        return response_body

    except IntegrityError as exc:
        db.rollback()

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

    except ProviderOutcomeUnknown as exc:
        db.rollback()

        # Timeout/network unknowns are availability signals for the circuit breaker.
        if circuit_generation is not None and current_provider_id is not None:
            try:
                record_provider_failure(
                    current_provider_id,
                    circuit_generation,
                )
            except Exception as health_exc:
                print(
                    "PROVIDER HEALTH UNKNOWN-OUTCOME UPDATE FAILED: "
                    f"request_id={request_id}, error={health_exc}"
                )

        if request_id is not None:
            try:
                unknown_request = (
                    db.query(GatewayRequest)
                    .filter(GatewayRequest.id == request_id)
                    .with_for_update()
                    .one_or_none()
                )

                unknown_attempt = None

                if provider_attempt_id is not None:
                    unknown_attempt = (
                        db.query(ProviderAttempt)
                        .filter(
                            ProviderAttempt.id == provider_attempt_id
                        )
                        .with_for_update()
                        .one_or_none()
                    )

                if unknown_request:
                    unknown_request.status = "unknown"

                if unknown_attempt:
                    unknown_attempt.status = "unknown"
                    unknown_attempt.provider_request_id = (
                        getattr(provider, "last_request_id", None)
                    )

                    if attempt_started_at is not None:
                        unknown_attempt.latency_ms = int(
                            (time.perf_counter() - attempt_started_at)
                            * 1000
                        )

                    unknown_attempt.error_message = str(exc)[:1000]

                db.commit()

            except Exception:
                db.rollback()
                print(
                    "UNKNOWN PROVIDER OUTCOME REQUIRES RECONCILIATION: "
                    f"request_id={request_id}"
                )

        print(
            "PROVIDER OUTCOME UNKNOWN: "
            f"request_id={request_id}, error={exc}"
        )

        raise HTTPException(
            status_code=504,
            detail=(
                "Provider outcome is unknown. The wallet reservation "
                "has been retained pending reconciliation. Do not "
                "submit this request with a new idempotency key. "
                f"Request ID: {request_id}"
            ),
        ) from exc

    except ProviderAvailabilityError as exc:
        db.rollback()

        if request_id is not None:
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
                    .with_for_update()
                    .one_or_none()
                )

                if failed_request:
                    failed_request.status = "failed"

                db.commit()

            except Exception:
                db.rollback()
                print(
                    "PROVIDER AVAILABILITY BILLING RELEASE "
                    "REQUIRES RECONCILIATION: "
                    f"request_id={request_id}"
                )

        print(
            "NO HEALTHY PROVIDER AVAILABLE: "
            f"request_id={request_id}, error={exc}"
        )

        raise HTTPException(
            status_code=503,
            detail=(
                "No healthy provider is currently available. "
                f"Request ID: {request_id}"
            ),
        ) from exc

    except ProviderRetryableError as exc:
        db.rollback()

        if request_id is not None:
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
                    .with_for_update()
                    .one_or_none()
                )

                if failed_request:
                    failed_request.status = "failed"

                db.commit()

            except Exception:
                db.rollback()
                print(
                    "RATE LIMIT FAILURE BILLING RELEASE "
                    "REQUIRES RECONCILIATION: "
                    f"request_id={request_id}"
                )

        print(
            "ALL PROVIDERS RATE LIMITED: "
            f"request_id={request_id}, error={exc}"
        )

        raise HTTPException(
            status_code=502,
            detail=(
                "All eligible providers are currently rate limited. "
                f"Request ID: {request_id}"
            ),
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
                    .with_for_update()
                    .first()
                )

                failed_attempt = None

                if provider_attempt_id is not None:
                    failed_attempt = (
                        db.query(ProviderAttempt)
                        .filter(
                            ProviderAttempt.id == provider_attempt_id
                        )
                        .with_for_update()
                        .first()
                    )

                if failed_request:
                    failed_request.status = "failed"

                if failed_attempt:
                    failed_attempt.status = "failed"
                    failed_attempt.provider_request_id = (
                        getattr(provider, "last_request_id", None)
                    )

                    if attempt_started_at is not None:
                        failed_attempt.latency_ms = int(
                            (time.perf_counter() - attempt_started_at)
                            * 1000
                        )

                    failed_attempt.error_message = str(exc)[:1000]

                db.commit()

            except Exception:
                db.rollback()
                print(
                    "BILLING RELEASE OR ATTEMPT UPDATE REQUIRED: "
                    f"request_id={request_id}"
                )

        elif request_id is not None and provider_succeeded:
            print(
                "BILLING RECONCILIATION REQUIRED: "
                f"request_id={request_id}, error={exc}"
            )

        print(f"Gateway Error: {type(exc).__name__}: {exc}")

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

    finally:
        release_request_concurrency(rate_limit_lease)

@router.get("/usage")
def get_usage(
    api_key: ApiKey = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    records = (
        db.query(UsageRecord)
        .join(GatewayRequest)
        .filter(GatewayRequest.tenant_id == api_key.tenant_id)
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
