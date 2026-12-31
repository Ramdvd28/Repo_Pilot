import os
import math
import hashlib
import random
import asyncio
import inspect
import logging
from typing import List, Optional
from app.ai.base import AIProvider, AIProviderError
from app.core.config import settings

logger = logging.getLogger("repopilot.ai.gemini")

try:
    from google import genai
    from google.genai import types as genai_types
    HAS_GENAI_SDK = True
except ImportError:
    HAS_GENAI_SDK = False

try:
    import google.generativeai as legacy_genai
    HAS_LEGACY_GEMINI_SDK = True
except ImportError:
    HAS_LEGACY_GEMINI_SDK = False


_TASK_TYPE_MAP = {
    "retrieval_document": "RETRIEVAL_DOCUMENT",
    "retrieval_query": "RETRIEVAL_QUERY",
    "semantic_similarity": "SEMANTIC_SIMILARITY",
    "classification": "CLASSIFICATION",
    "clustering": "CLUSTERING",
}


def _normalize_task_type(task_type: str) -> str:
    return _TASK_TYPE_MAP.get(task_type.lower(), task_type.upper())


def _l2_normalize(vector: List[float]) -> List[float]:
    """L2-normalizes a vector so cosine similarity and inner product align on MRL truncated dimensions."""
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0.0:
        return vector
    return [v / norm for v in vector]


def _fit_dimensions(embedding: List[float], dim: int) -> List[float]:
    if len(embedding) > dim:
        embedding = embedding[:dim]
    elif len(embedding) < dim:
        embedding = embedding + [0.0] * (dim - len(embedding))
    return _l2_normalize(embedding)


class GeminiProvider(AIProvider):
    def __init__(self, api_key: Optional[str] = None, model_name: Optional[str] = None):
        # Respect explicit api_key=None if caller intentionally constructs unconfigured provider
        self.api_key = api_key if api_key is not None else (settings.GEMINI_API_KEY or os.getenv("GEMINI_API_KEY"))
        self.model_name = model_name or settings.GEMINI_MODEL or "gemini-3.8-flash"
        self.last_finish_reason: Optional[str] = None
        self._client = None
        if HAS_GENAI_SDK and self.api_key:
            self._client = genai.Client(api_key=self.api_key)
        elif HAS_LEGACY_GEMINI_SDK and self.api_key:
            legacy_genai.configure(api_key=self.api_key)

    def _get_client(self):
        """Returns the active google-genai Client, creating one if previously closed."""
        if self._client is None and HAS_GENAI_SDK and self.api_key:
            self._client = genai.Client(api_key=self.api_key)
        return self._client

    async def _close_client(self, client) -> None:
        """Closes async and sync transports on a google-genai Client safely."""
        if client is None:
            return
        try:
            aio_obj = getattr(client, "aio", None)
            aclose_fn = getattr(aio_obj, "aclose", None) if aio_obj is not None else None
            if callable(aclose_fn):
                res = aclose_fn()
                if inspect.isawaitable(res):
                    await res
        except Exception as close_err:
            logger.debug("Ignoring error while closing Gemini async client: %s", close_err)

        try:
            close_fn = getattr(client, "close", None)
            if callable(close_fn):
                close_fn()
        except Exception as close_err:
            logger.debug("Ignoring error while closing Gemini sync client: %s", close_err)

        if client is self._client:
            self._client = None

    async def aclose(self) -> None:
        """Explicitly closes any active Gemini SDK client held by this provider."""
        await self._close_client(self._client)

    def is_configured(self) -> bool:
        """Returns True if a live Gemini API key and SDK client are available."""
        return bool(self.api_key and (HAS_GENAI_SDK or HAS_LEGACY_GEMINI_SDK))

    async def generate_text(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 2048
    ) -> str:
        self.last_finish_reason = None
        if self.api_key and HAS_GENAI_SDK:
            client = self._get_client()
            if client is not None:
                try:
                    config_kwargs = {
                        "system_instruction": system_prompt,
                        "temperature": temperature,
                        "max_output_tokens": max_tokens,
                    }
                    if hasattr(genai_types, "ThinkingConfig"):
                        config_kwargs["thinking_config"] = genai_types.ThinkingConfig(thinking_level="LOW")
                    config = genai_types.GenerateContentConfig(**config_kwargs)

                    response = await asyncio.wait_for(
                        client.aio.models.generate_content(
                            model=self.model_name,
                            contents=prompt,
                            config=config,
                        ),
                        timeout=settings.AI_TIMEOUT_SECONDS,
                    )
                    candidates = getattr(response, "candidates", None) or []
                    if candidates:
                        raw_reason = getattr(candidates[0], "finish_reason", None)
                        self.last_finish_reason = str(raw_reason) if raw_reason is not None else None
                    if response and isinstance(getattr(response, "text", None), str) and response.text.strip():
                        return response.text
                    raise AIProviderError("Gemini returned an empty or blocked response", provider="gemini")
                except asyncio.TimeoutError as e:
                    msg = f"Gemini API request timed out after {settings.AI_TIMEOUT_SECONDS}s (model={self.model_name})"
                    logger.error(msg)
                    raise AIProviderError(msg, provider="gemini") from e
                except Exception as e:
                    if isinstance(e, AIProviderError):
                        raise
                    detail = str(e) or repr(e)
                    logger.error("Gemini API error (%s, model=%s): %s", type(e).__name__, self.model_name, detail)
                    raise AIProviderError(f"Gemini API error ({type(e).__name__}): {detail}", provider="gemini") from e
                finally:
                    await self._close_client(client)

        if self.api_key and HAS_LEGACY_GEMINI_SDK:
            try:
                full_prompt = f"{system_prompt}\n\n{prompt}" if system_prompt else prompt
                model = legacy_genai.GenerativeModel(self.model_name)
                generation_config = legacy_genai.types.GenerationConfig(
                    temperature=temperature,
                    max_output_tokens=max_tokens
                )
                try:
                    coro = model.generate_content_async(
                        full_prompt,
                        generation_config=generation_config
                    )
                    response = await asyncio.wait_for(coro, timeout=settings.AI_TIMEOUT_SECONDS)
                except AttributeError:
                    response = await asyncio.wait_for(
                        asyncio.to_thread(
                            model.generate_content,
                            full_prompt,
                            generation_config=generation_config
                        ),
                        timeout=settings.AI_TIMEOUT_SECONDS
                    )

                if response and isinstance(getattr(response, "text", None), str) and response.text.strip():
                    return response.text

                raise AIProviderError("Gemini returned an empty or blocked response", provider="gemini")
            except asyncio.TimeoutError as e:
                msg = f"Gemini API request timed out after {settings.AI_TIMEOUT_SECONDS}s (model={self.model_name})"
                logger.error(msg)
                raise AIProviderError(msg, provider="gemini") from e
            except Exception as e:
                if isinstance(e, AIProviderError):
                    raise
                detail = str(e) or repr(e)
                logger.error("Gemini API error (%s, model=%s): %s", type(e).__name__, self.model_name, detail)
                raise AIProviderError(f"Gemini API error ({type(e).__name__}): {detail}", provider="gemini") from e

        # Fallback when GEMINI_API_KEY is not configured (offline / local development)
        return (
            "[Google Gemini Provider - Fallback Response]\n"
            "This repository analysis response was generated using local repository context matching. "
            "To enable live Gemini models, please configure GEMINI_API_KEY in your .env file.\n\n"
            f"Based on the repository context:\n{prompt[:300]}..."
        )

    async def generate_embedding(self, text: str, task_type: str = "retrieval_document") -> List[float]:
        """Generates a single embedding vector using Gemini Embedding 2 (or offline deterministic fallback when unconfigured)."""
        dim = getattr(settings, "EMBEDDING_DIMENSIONS", None) or getattr(settings, "EMBEDDING_DIMENSION", 768)
        if not self.api_key:
            # Deterministic pseudo-embedding vector fallback when API key is not configured
            seed = int(hashlib.md5(text.encode("utf-8")).hexdigest(), 16)
            rng = random.Random(seed)
            return _l2_normalize([rng.uniform(-1.0, 1.0) for _ in range(dim)])

        embeddings = await self.generate_embeddings_batch([text], task_type=task_type)
        return embeddings[0]

    async def generate_embeddings_batch(
        self,
        texts: List[str],
        task_type: str = "retrieval_document"
    ) -> List[List[float]]:
        """
        Generates embeddings for a list of texts using the supported Gemini Embedding 2 API
        (`google-genai` `models.embed_content` with `output_dimensionality` and `task_type`).
        Raises AIProviderError on live API failures so callers never store invalid vectors.
        """
        if not texts:
            return []

        dim = getattr(settings, "EMBEDDING_DIMENSIONS", None) or getattr(settings, "EMBEDDING_DIMENSION", 768)
        model_name = getattr(settings, "GEMINI_EMBEDDING_MODEL", None) or getattr(settings, "EMBEDDING_MODEL", "gemini-embedding-2")
        norm_task = _normalize_task_type(task_type)

        if not self.api_key:
            results = []
            for item in texts:
                seed = int(hashlib.md5(item.encode("utf-8")).hexdigest(), 16)
                rng = random.Random(seed)
                results.append(_l2_normalize([rng.uniform(-1.0, 1.0) for _ in range(dim)]))
            return results

        if HAS_GENAI_SDK:
            client = self._get_client()
            if client is not None:
                try:
                    config = genai_types.EmbedContentConfig(
                        task_type=norm_task,
                        output_dimensionality=dim,
                    )
                    # Wrap each text as an explicit Content object: for multimodal models like
                    # gemini-embedding-2, passing a raw list[str] merges strings into one Content.
                    content_items = [
                        genai_types.Content(parts=[genai_types.Part.from_text(text=item)])
                        for item in texts
                    ]
                    response = await asyncio.wait_for(
                        client.aio.models.embed_content(
                            model=model_name,
                            contents=content_items,
                            config=config,
                        ),
                        timeout=settings.AI_TIMEOUT_SECONDS,
                    )
                    if not response or not getattr(response, "embeddings", None):
                        raise AIProviderError("Gemini Embedding API returned no embeddings", provider="gemini")

                    vectors = [_fit_dimensions(list(emb.values), dim) for emb in response.embeddings]
                    if len(vectors) != len(texts):
                        raise AIProviderError(
                            f"Gemini Embedding API count mismatch: expected {len(texts)}, got {len(vectors)}",
                            provider="gemini",
                        )
                    return vectors
                except asyncio.TimeoutError as e:
                    msg = f"Gemini Embedding API request timed out after {settings.AI_TIMEOUT_SECONDS}s (model={model_name})"
                    logger.error(msg)
                    raise AIProviderError(msg, provider="gemini") from e
                except Exception as e:
                    if isinstance(e, AIProviderError):
                        raise
                    detail = str(e) or repr(e)
                    logger.error("Gemini Embedding API error (%s, model=%s): %s", type(e).__name__, model_name, detail)
                    raise AIProviderError(f"Gemini Embedding API error ({type(e).__name__}): {detail}", provider="gemini") from e
                finally:
                    await self._close_client(client)

        if HAS_LEGACY_GEMINI_SDK:
            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(
                        legacy_genai.embed_content,
                        model=model_name,
                        content=texts if len(texts) > 1 else texts[0],
                        task_type=task_type,
                        output_dimensionality=dim,
                    ),
                    timeout=settings.AI_TIMEOUT_SECONDS,
                )
                raw = result.get("embedding")
                if raw is None:
                    raise AIProviderError("Gemini legacy Embedding API returned no embedding", provider="gemini")
                if len(texts) == 1 and isinstance(raw, list) and raw and isinstance(raw[0], (int, float)):
                    return [_fit_dimensions(list(raw), dim)]
                return [_fit_dimensions(list(vec), dim) for vec in raw]
            except asyncio.TimeoutError as e:
                msg = f"Gemini Embedding API request timed out after {settings.AI_TIMEOUT_SECONDS}s (model={model_name})"
                logger.error(msg)
                raise AIProviderError(msg, provider="gemini") from e
            except Exception as e:
                if isinstance(e, AIProviderError):
                    raise
                detail = str(e) or repr(e)
                logger.error("Gemini Embedding API error (%s, model=%s): %s", type(e).__name__, model_name, detail)
                raise AIProviderError(f"Gemini Embedding API error ({type(e).__name__}): {detail}", provider="gemini") from e

        raise AIProviderError("No Gemini SDK installed for embeddings", provider="gemini")
