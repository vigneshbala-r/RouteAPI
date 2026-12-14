import httpx

from app.providers.base import BaseProvider
from app.core.config import settings


class OpenAIProvider(BaseProvider):

    def __init__(self):
        self.api_key = settings.TOPBILLING_API_KEY
        self.base_url = settings.TOPBILLING_BASE_URL

    async def generate(
        self,
        model: str,
        messages: list[dict],
        **kwargs,
    ) -> dict:

        if not self.api_key:
            raise ValueError("Top Billing API key is not configured")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "model": model,
            "messages": messages,
            **kwargs,
        }

        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                headers=headers,
                json=payload,
            )

            response.raise_for_status()
            return response.json()