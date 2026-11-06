from typing import Literal

from pydantic import BaseModel, Field


class GenerationOutput(BaseModel):
    status: Literal["answer", "clarify", "abstain"]

    answer: str = ""

    clarification_question: str = ""

    citation_chunk_ids: list[str] = Field(
        default_factory=list
    )