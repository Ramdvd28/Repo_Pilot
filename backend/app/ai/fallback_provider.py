import logging
from typing import List, Optional
from app.ai.base import AIProvider, AIProviderError
from app.ai.gemini_provider import GeminiProvider
from app.ai.groq_provider import GroqProvider

logger = logging.getLogger("repopilot.ai.fallback")


class FallbackAIProvider(AIProvider):
    """
    Intelligent resilient AI provider that orchestrates primary and fallback providers:
    1. Attempts Gemini first (Primary).
    2. If Gemini fails due to quota exhaustion (429), rate limits, timeouts, or service errors,
       automatically attempts Groq (Fallback) with identical prompt & context.
    3. If both providers fail, securely logs the internal details and raises a clean,
       user-friendly AIProviderError without leaking keys, URLs, or internal stack traces.
    """

    def __init__(
        self,
        primary: Optional[AIProvider] = None,
        fallback: Optional[AIProvider] = None
    ):
        self.primary = primary or GeminiProvider()
        self.fallback = fallback or GroqProvider()
        self.last_finish_reason: Optional[str] = None

    async def generate_text(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 2048
    ) -> str:
        self.last_finish_reason = None
        primary_error: Optional[Exception] = None

        # 1. Attempt Gemini (Primary)
        primary_has_key = bool(getattr(self.primary, "api_key", None))
        fallback_has_key = bool(getattr(self.fallback, "api_key", None))

        try:
            # If primary has no API key but fallback does, skip directly to fallback
            if not primary_has_key and fallback_has_key:
                logger.info("Gemini API key not configured; routing request directly to Groq fallback.")
                res = await self.fallback.generate_text(
                    prompt=prompt,
                    system_prompt=system_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens
                )
                self.last_finish_reason = getattr(self.fallback, "last_finish_reason", None)
                return res

            res = await self.primary.generate_text(
                prompt=prompt,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens
            )
            self.last_finish_reason = getattr(self.primary, "last_finish_reason", None)
            return res
        except Exception as exc:
            primary_error = exc
            logger.warning(
                "Primary AI provider (Gemini) failed (%s). Cause: %s",
                type(exc).__name__,
                str(exc) or repr(exc)
            )

        # If Gemini was configured and failed, do not return Groq's offline stub when GROQ_API_KEY is absent
        if primary_has_key and not fallback_has_key:
            logger.error(
                "Groq fallback skipped because GROQ_API_KEY is not configured. Primary error (%s): %s",
                type(primary_error).__name__,
                str(primary_error) or repr(primary_error)
            )
            raise AIProviderError(
                "AI service is temporarily unavailable. Please try again in a moment.",
                provider="fallback"
            ) from primary_error

        # 2. Attempt Groq (Automatic Fallback)
        try:
            res = await self.fallback.generate_text(
                prompt=prompt,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens
            )
            self.last_finish_reason = getattr(self.fallback, "last_finish_reason", None)
            return res
        except Exception as fallback_exc:
            logger.error(
                "Both AI providers failed. Primary error: %s | Fallback error: %s",
                str(primary_error),
                str(fallback_exc)
            )
            # Raise sanitized user-friendly error
            raise AIProviderError(
                "AI service is temporarily unavailable. Please try again in a moment.",
                provider="fallback"
            ) from fallback_exc

    async def generate_embedding(self, text: str, task_type: str = "retrieval_document") -> List[float]:
        try:
            return await self.primary.generate_embedding(text, task_type=task_type)
        except Exception as e:
            logger.warning("Primary embedding generation failed (%s). Falling back.", str(e))
            return await self.fallback.generate_embedding(text, task_type=task_type)

