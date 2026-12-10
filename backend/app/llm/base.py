from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class LLMCompletionResult:
    parsed_json: dict[str, Any]
    raw_content: str
    reasoning_content: str
    requested_model: str
    response_model: str | None
    latency_ms: int
    usage: dict[str, int] = field(default_factory=dict)


class LLMProviderError(Exception):
    """Raised when LLM API call or structured JSON extraction fails."""


class LLMProvider(ABC):
    @property
    @abstractmethod
    def provider_name(self) -> str:
        ...

    @property
    @abstractmethod
    def default_model(self) -> str:
        ...

    @abstractmethod
    def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        max_tokens: int = 4096,
    ) -> LLMCompletionResult:
        ...
