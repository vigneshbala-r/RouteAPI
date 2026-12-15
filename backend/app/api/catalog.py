
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.auth.api_keys import get_current_tenant
from app.core.database import get_db
from app.models.catalog import Model
from app.models.identity import ApiKey
from app.schemas.catalog import ModelListResponse, ModelResponse

router = APIRouter(prefix="/models", tags=["Model Catalogue"])


@router.get("", response_model=ModelListResponse)
def list_models(
    api_key: ApiKey = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    models = (
        db.query(Model)
        .filter(Model.is_active.is_(True))
        .order_by(Model.name.asc())
        .all()
    )

    return ModelListResponse(data=models)


@router.get("/{model_id}", response_model=ModelResponse)
def get_model(
    model_id: UUID,
    api_key: ApiKey = Depends(get_current_tenant),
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

    return model
