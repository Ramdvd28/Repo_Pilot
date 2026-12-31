from contextlib import contextmanager
from contextvars import ContextVar
import logging
from typing import Callable, List, Optional, Tuple
from app.ai.base import AIProvider, AIProviderError
from app.ai.gemini_provider import GeminiProvider
from app.ai.groq_provider import GroqProvider

logger = logging.getLogger("repopilot.ai.fallback")

# Optional async-safe override supplying (prompt, system_prompt, max_tokens) ONLY when
# routing to the fallback provider (e.g., compact Groq documentation budget).
_FALLBACK_OVERRIDE_VAR: ContextVar[
    Optional[Callable[[], Tuple[str, Optional[str], int]]]
] = ContextVar("repopilot_fallback_override", default=None)


@contextmanager
def use_fallback_prompt_override(builder: Callable[[], Tuple[str, Optional[str], int]]):
    token = _FALLBACK_OVERRIDE_VAR.set(builder)
    try:
        yield
    finally:
        _FALLBACK_OVERRIDE_VAR.reset(token)


class FallbackAIProvider(AIProvider):
    """
    Intelligent resilient AI provider that orchestrates primary and fallback providers:
    1. Attempts Gemini first (Primary).
    2. If Gemini fails due to quota exhaustion (429), rate limits, timeouts, or service errors,
       automatically attempts Groq (Fallback) using any active compact fallback budget override.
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
        self.last_provider_used: Optional[str] = None
        self.last_usage: Optional[dict] = None
        self.last_retry_count: int = 0

    def _resolve_fallback_args(
        self,
        prompt: str,
        system_prompt: Optional[str],
        max_tokens: int,
    ) -> Tuple[str, Optional[str], int]:
        override_fn = _FALLBACK_OVERRIDE_VAR.get()
        if callable(override_fn):
            fb_prompt, fb_sys, fb_max = override_fn()
            return fb_prompt, fb_sys if fb_sys is not None else system_prompt, fb_max
        return prompt, system_prompt, max_tokens

    def _record_metadata(self, provider_label: str, provider_obj: AIProvider) -> None:
        self.last_provider_used = provider_label
        self.last_finish_reason = getattr(provider_obj, "last_finish_reason", None)
        self.last_usage = getattr(provider_obj, "last_usage", None)
        self.last_retry_count = int(getattr(provider_obj, "last_retry_count", 0) or 0)

    async def generate_text(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 2048
    ) -> str:
        self.last_finish_reason = None
        self.last_provider_used = None
        self.last_usage = None
        self.last_retry_count = 0
        primary_error: Optional[Exception] = None

        # 1. Attempt Gemini (Primary)
        primary_has_key = bool(getattr(self.primary, "api_key", None))
        fallback_has_key = bool(getattr(self.fallback, "api_key", None))

        try:
            # If primary has no API key but fallback does, skip directly to fallback
            if not primary_has_key and fallback_has_key:
                logger.info("Gemini API key not configured; routing request directly to Groq fallback.")
                fb_prompt, fb_sys, fb_max = self._resolve_fallback_args(prompt, system_prompt, max_tokens)
                res = await self.fallback.generate_text(
                    prompt=fb_prompt,
                    system_prompt=fb_sys,
                    temperature=temperature,
                    max_tokens=fb_max,
                )
                self._record_metadata("groq", self.fallback)
                return res

            res = await self.primary.generate_text(
                prompt=prompt,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens
            )
            self._record_metadata("gemini", self.primary)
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

        # 2. Attempt Groq (Automatic Fallback with compact budget override if provided)
        try:
            fb_prompt, fb_sys, fb_max = self._resolve_fallback_args(prompt, system_prompt, max_tokens)
            res = await self.fallback.generate_text(
                prompt=fb_prompt,
                system_prompt=fb_sys,
                temperature=temperature,
                max_tokens=fb_max,
            )
            self._record_metadata("groq", self.fallback)
            return res
        except Exception as fallback_exc:
            logger.error(
                "Both AI providers failed. Primary error: %s | Fallback error: %s",
                str(primary_error),
                str(fallback_exc)
            )
            # Raise sanitized user-friendly error preserving non-sensitive error classification
            raise AIProviderError(
                "AI service is temporarily unavailable. Please try again in a moment.",
                provider="fallback",
                is_retryable=getattr(fallback_exc, "is_retryable", True),
                status_code=getattr(fallback_exc, "status_code", None),
                error_code=getattr(fallback_exc, "error_code", None),
                retry_after=getattr(fallback_exc, "retry_after", None),
            ) from fallback_exc

    async def generate_embedding(self, text: str, task_type: str = "retrieval_document") -> List[float]:
        try:
            return await self.primary.generate_embedding(text, task_type=task_type)
        except Exception as e:
            logger.warning("Primary embedding generation failed (%s). Falling back.", str(e))
            return await self.fallback.generate_embedding(text, task_type=task_type)

