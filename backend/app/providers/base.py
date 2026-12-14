from abc import ABC, abstractmethod
from typing import Any


class BaseProvider(ABC):

    @abstractmethod
    async def generate(
        self,
        model: str,
        messages: list[dict[str, Any]],
        **kwargs,
    ) -> dict[str, Any]:
        pass