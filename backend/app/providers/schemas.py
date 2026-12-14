
from pydantic import BaseModel, Field, field_validator


class ChatMessage(BaseModel):
    role: str
    content: str = Field(max_length=120000)


class ChatCompletionRequest(BaseModel):
    model: str
    messages: list[ChatMessage] = Field(min_length=1, max_length=100)
    temperature: float = Field(default=0.7, ge=0, le=2)
    max_tokens: int = Field(default=512, gt=0, le=2048)
