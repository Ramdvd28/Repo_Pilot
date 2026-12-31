from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional


class AIProviderError(Exception):
    """
    Exception raised when an AI provider fails due to rate limits, quota exhaustion,
    payload size limits, timeouts, or service errors.
    """
    def __init__(
        self,
        message: str,
        provider: Optional[str] = None,
        is_retryable: bool = True,
        status_code: Optional[int] = None,
        error_code: Optional[str] = None,
        retry_after: Optional[float] = None,
    ):
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.is_retryable = is_retryable
        self.status_code = status_code
        self.error_code = error_code
        self.retry_after = retry_after


class AIProvider(ABC):
    """
    Abstract Base Class for AI Providers (Google Gemini, Groq).
    Enforces standardized interfaces for text generation and vector embeddings.
    """

    @abstractmethod
    async def generate_text(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 2048
    ) -> str:
        """Generates text completion for a prompt."""
        pass

    @abstractmethod
    async def generate_embedding(self, text: str, task_type: str = "retrieval_document") -> List[float]:
        """Generates vector embedding for input text."""
        pass
