from abc import ABC, abstractmethod
from typing import Any, AsyncIterator, Iterator


class BaseProvider(ABC):

    @abstractmethod
    async def generate(
        self,
        model: str,
        messages: list[dict[str, Any]],
        **kwargs,
    ) -> dict[str, Any]:
        pass

    @abstractmethod
    async def stream_generate(
        self,
        model: str,
        messages: list[dict[str, Any]],
        **kwargs,
    ) -> AsyncIterator[dict[str, Any]]:
        pass