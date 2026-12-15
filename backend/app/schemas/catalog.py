
import uuid
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class ModelResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    display_name: str
    input_price: Decimal
    output_price: Decimal


class ModelListResponse(BaseModel):
    object: str = "list"
    data: list[ModelResponse]
