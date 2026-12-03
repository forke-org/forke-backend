from typing import Protocol, TypeVar

from pydantic import BaseModel


T = TypeVar("T", bound=BaseModel)


class LLMProvider(Protocol):

    def generate_structured(
        self,
        prompt: str,
        response_schema: type[T]
    ) -> T:
        ...