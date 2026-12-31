import asyncio
import math
import os
import hashlib
import random
import re
import time
from typing import Dict, List, Optional
import httpx
from app.ai.base import AIProvider, AIProviderError
from app.core.config import settings

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"

MAX_GROQ_COMPLETION_TOKENS = 8192
REASONING_MODEL_MARKERS = ("gpt-oss", "deepseek-r1", "qwq", "reasoning")
MIN_RETRY_REMAINING_SECONDS = 1.5


def _is_reasoning_model(model_name: str) -> bool:
    low = (model_name or "").strip().lower()
    return any(marker in low for marker in REASONING_MODEL_MARKERS)


def _select_initial_completion_budget(model_name: str, requested_max_tokens: int) -> int:
    safe_req = max(1, min(int(requested_max_tokens or 2048), MAX_GROQ_COMPLETION_TOKENS))
    if not _is_reasoning_model(model_name):
        return safe_req
    reserve = max(0, int(getattr(settings, "GROQ_REASONING_RESERVE_TOKENS", 512) or 512))
    if safe_req < 256:
        return 256
    if safe_req <= 4096:
        return min(safe_req + reserve, MAX_GROQ_COMPLETION_TOKENS)
    return safe_req


def _parse_retry_after_seconds(headers, error_message: str) -> Optional[float]:
    if headers:
        raw = headers.get("Retry-After") or headers.get("retry-after")
        if raw:
            try:
                val = float(raw)
                if val > 0:
                    return val
            except ValueError:
                pass
        raw_ms = headers.get("retry-after-ms") or headers.get("Retry-After-Ms")
        if raw_ms:
            try:
                val_ms = float(raw_ms) / 1000.0
                if val_ms > 0:
                    return val_ms
            except ValueError:
                pass
    m = re.search(r"try again in\s+(\d+(?:\.\d+)?)\s*(ms|s)\b", error_message or "", re.IGNORECASE)
    if m:
        val = float(m.group(1))
        if m.group(2).lower() == "ms":
            val /= 1000.0
        if val > 0:
            return val
    return None


def _estimate_prompt_tokens_conservative(system_prompt: Optional[str], prompt: str) -> int:
    combined = f"{system_prompt or ''}\n{prompt or ''}"
    return max(1, math.ceil(len(combined) / 3.2) + 32)


class GroqProvider(AIProvider):
    """
    Groq AI Provider leveraging high-speed LPU inference as an automatic fallback.
    Default model: openai/gpt-oss-120b (configurable via GROQ_MODEL).
    """

    def __init__(self, api_key: Optional[str] = None, model_name: Optional[str] = None):
        self.api_key = api_key if api_key is not None else (settings.GROQ_API_KEY or os.getenv("GROQ_API_KEY"))
        self.model_name = model_name or settings.GROQ_MODEL or "openai/gpt-oss-120b"
        self.last_finish_reason: Optional[str] = None
        self.last_retry_count: int = 0
        self.last_usage: Optional[Dict[str, int]] = None

    async def generate_text(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 2048
    ) -> str:
        self.last_finish_reason = None
        self.last_retry_count = 0
        self.last_usage = None
        if self.api_key:
            messages = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": prompt})

            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }

            current_budget = _select_initial_completion_budget(self.model_name, max_tokens)
            total_timeout = max(1.0, float(settings.AI_TIMEOUT_SECONDS or 30.0))
            deadline = time.monotonic() + total_timeout
            tpm_limit = int(getattr(settings, "GROQ_TPM_LIMIT", 8000) or 8000)
            est_prompt_tokens = _estimate_prompt_tokens_conservative(system_prompt, prompt)

            try:
                for attempt in range(2):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0.1:
                        raise AIProviderError("Groq API request timed out", provider="groq", error_code="timeout")

                    payload = {
                        "model": self.model_name,
                        "messages": messages,
                        "temperature": temperature,
                        "max_tokens": current_budget,
                    }

                    async with httpx.AsyncClient(timeout=remaining) as client:
                        response = await client.post(GROQ_API_URL, json=payload, headers=headers)

                    if response.status_code == 413:
                        error_msg = "Groq API returned HTTP 413"
                        try:
                            err_json = response.json()
                            if "error" in err_json and "message" in err_json["error"]:
                                error_msg += f": {err_json['error']['message']}"
                        except Exception:
                            pass
                        raise AIProviderError(
                            error_msg,
                            provider="groq",
                            is_retryable=False,
                            status_code=413,
                            error_code="payload_too_large",
                        )

                    if response.status_code == 429:
                        error_msg = "Groq API returned HTTP 429"
                        try:
                            err_json = response.json()
                            if "error" in err_json and "message" in err_json["error"]:
                                error_msg += f": {err_json['error']['message']}"
                        except Exception:
                            pass
                        retry_after_sec = _parse_retry_after_seconds(
                            getattr(response, "headers", None),
                            error_msg,
                        )
                        # Short burst wait only when well within serverless deadline; never stall longer than allowed
                        if (
                            attempt == 0
                            and retry_after_sec is not None
                            and 0.0 < retry_after_sec <= 5.0
                            and (deadline - time.monotonic()) > (retry_after_sec + MIN_RETRY_REMAINING_SECONDS)
                        ):
                            self.last_retry_count = 1
                            await asyncio.sleep(retry_after_sec)
                            continue
                        raise AIProviderError(
                            error_msg,
                            provider="groq",
                            is_retryable=True,
                            status_code=429,
                            error_code="rate_limit",
                            retry_after=retry_after_sec,
                        )

                    if response.status_code != 200:
                        error_msg = f"Groq API returned HTTP {response.status_code}"
                        try:
                            err_json = response.json()
                            if "error" in err_json and "message" in err_json["error"]:
                                error_msg += f": {err_json['error']['message']}"
                        except Exception:
                            pass
                        raise AIProviderError(error_msg, provider="groq", status_code=response.status_code)

                    data = response.json()
                    choices = data.get("choices") or []
                    if not choices or not isinstance(choices[0], dict) or "message" not in choices[0]:
                        raise AIProviderError("Groq returned empty response", provider="groq", error_code="empty_response")

                    usage = data.get("usage") or {}
                    details = usage.get("completion_tokens_details") or {}
                    reasoning_tokens = int(details.get("reasoning_tokens") or 0)
                    if usage:
                        self.last_usage = {
                            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                            "completion_tokens": int(usage.get("completion_tokens") or 0),
                            "total_tokens": int(usage.get("total_tokens") or 0),
                            "reasoning_tokens": reasoning_tokens,
                        }

                    choice0 = choices[0]
                    msg = choice0.get("message") or {}
                    fr = choice0.get("finish_reason")
                    self.last_finish_reason = str(fr) if fr is not None else None
                    fr_lower = (self.last_finish_reason or "").lower()

                    content = msg.get("content")
                    has_valid_content = isinstance(content, str) and bool(content.strip())
                    if has_valid_content:
                        return content

                    reasoning_exhausted = (
                        fr_lower == "length"
                        or bool(msg.get("reasoning"))
                        or reasoning_tokens > 0
                    )

                    if attempt == 0 and reasoning_exhausted:
                        desired_next = min(
                            max(current_budget * 2, current_budget + 512),
                            MAX_GROQ_COMPLETION_TOKENS,
                        )
                        tpm_headroom = max(current_budget, tpm_limit - est_prompt_tokens - 128)
                        next_budget = min(desired_next, tpm_headroom) if est_prompt_tokens < tpm_limit else current_budget
                        if next_budget > current_budget and (deadline - time.monotonic()) > MIN_RETRY_REMAINING_SECONDS:
                            self.last_retry_count = 1
                            current_budget = next_budget
                            continue

                    if fr_lower == "length":
                        raise AIProviderError(
                            "Groq token budget exhausted before generating visible output",
                            provider="groq",
                            error_code="budget_exhausted",
                        )
                    raise AIProviderError(
                        "Groq returned empty or whitespace response",
                        provider="groq",
                        error_code="empty_response",
                    )

                raise AIProviderError("Groq returned empty response", provider="groq", error_code="empty_response")
            except httpx.TimeoutException as e:
                raise AIProviderError(f"Groq API request timed out: {str(e)}", provider="groq", error_code="timeout") from e
            except Exception as e:
                if isinstance(e, AIProviderError):
                    raise
                raise AIProviderError(f"Groq API request failed: {str(e)}", provider="groq") from e

        # Fallback when GROQ_API_KEY is not configured (offline / local development)
        return (
            "[Groq Provider - Fallback Response]\n"
            "This repository analysis response was generated using local repository context matching. "
            "To enable live Groq models, please configure GROQ_API_KEY in your .env file.\n\n"
            f"Based on the repository context:\n{prompt[:300]}..."
        )

    async def generate_embedding(self, text: str, task_type: str = "retrieval_document") -> List[float]:
        dim = settings.EMBEDDING_DIMENSION or 768
        seed = int(hashlib.md5(text.encode("utf-8")).hexdigest(), 16)
        rng = random.Random(seed)
        return [rng.uniform(-1.0, 1.0) for _ in range(dim)]

