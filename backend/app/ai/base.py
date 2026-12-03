from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class LLMResponse:
    """Raw provider output plus the token accounting we log per call."""

    text: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLMError(RuntimeError):
    """Provider failure; ``retryable`` decides whether the single retry runs."""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


class LLMProvider(Protocol):
    name: str
    model: str

    def complete(self, *, system: str, prompt: str, max_tokens: int) -> LLMResponse:
        """Run one completion. Implementations raise :class:`LLMError` on failure."""
        ...
