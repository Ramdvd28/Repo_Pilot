import pytest
from app.ai.base import AIProviderError
from app.ai.factory import get_ai_provider
from app.ai.gemini_provider import GeminiProvider
from app.ai.groq_provider import GroqProvider
from app.ai.fallback_provider import FallbackAIProvider


def test_ai_provider_factory():
    default_p = get_ai_provider()
    assert isinstance(default_p, FallbackAIProvider)
    assert isinstance(default_p.primary, GeminiProvider)
    assert isinstance(default_p.fallback, GroqProvider)

    gemini_p = get_ai_provider("gemini")
    assert isinstance(gemini_p, GeminiProvider)

    groq_p = get_ai_provider("groq")
    assert isinstance(groq_p, GroqProvider)


@pytest.mark.asyncio
async def test_gemini_provider_fallback():
    provider = GeminiProvider(api_key=None)
    text = await provider.generate_text("Explain database connection.")
    assert "Fallback Response" in text or len(text) > 10

    embedding = await provider.generate_embedding("class Database:")
    assert len(embedding) == 768


@pytest.mark.asyncio
async def test_groq_provider_fallback():
    provider = GroqProvider(api_key=None)
    text = await provider.generate_text("Explain routing architecture.")
    assert "Fallback Response" in text or len(text) > 10

    embedding = await provider.generate_embedding("def route(): pass")
    assert len(embedding) == 768


@pytest.mark.asyncio
async def test_fallback_provider_primary_success(mocker):
    primary = GeminiProvider(api_key="mock_key")
    fallback = GroqProvider(api_key="mock_key")

    mocker.patch.object(primary, "generate_text", return_value="Gemini primary answer")
    fallback_mock = mocker.patch.object(fallback, "generate_text", return_value="Groq fallback answer")

    provider = FallbackAIProvider(primary=primary, fallback=fallback)
    result = await provider.generate_text("What does this project do?")

    assert result == "Gemini primary answer"
    # Fallback must NOT be called when primary succeeds
    fallback_mock.assert_not_called()


@pytest.mark.asyncio
async def test_fallback_provider_groq_on_gemini_quota_error(mocker):
    primary = GeminiProvider(api_key="mock_key")
    fallback = GroqProvider(api_key="mock_key")

    # Simulate Gemini 429 quota exhaustion / rate limit
    mocker.patch.object(
        primary,
        "generate_text",
        side_effect=AIProviderError("ResourceExhausted: 429 Quota reached", provider="gemini")
    )
    mocker.patch.object(fallback, "generate_text", return_value="Groq fallback answer after Gemini 429")

    provider = FallbackAIProvider(primary=primary, fallback=fallback)
    result = await provider.generate_text("What does this project do?")

    assert result == "Groq fallback answer after Gemini 429"


@pytest.mark.asyncio
async def test_fallback_provider_both_fail_sanitized_error(mocker):
    primary = GeminiProvider(api_key="mock_key")
    fallback = GroqProvider(api_key="mock_key")

    mocker.patch.object(
        primary,
        "generate_text",
        side_effect=AIProviderError("Gemini error with sensitive info https://api.internal/key=secret", provider="gemini")
    )
    mocker.patch.object(
        fallback,
        "generate_text",
        side_effect=AIProviderError("Groq error with sensitive info https://api.internal/key=secret", provider="groq")
    )

    provider = FallbackAIProvider(primary=primary, fallback=fallback)
    
    with pytest.raises(AIProviderError) as exc_info:
        await provider.generate_text("Any query")

    # Ensure sensitive provider error or URLs are NOT exposed to user
    err_str = str(exc_info.value)
    assert "secret" not in err_str
    assert "https://" not in err_str
    assert "AI service is temporarily unavailable. Please try again in a moment." in err_str


@pytest.mark.asyncio
async def test_gemini_works_without_groq_key_and_fails_cleanly_if_gemini_errors(mocker):
    """Missing GROQ_API_KEY must not break Gemini, and Gemini failures raise a clean error instead of Groq stub text."""
    primary = GeminiProvider(api_key="live_gemini_key")
    fallback = GroqProvider(api_key=None)
    fallback.api_key = None  # Ensure env var does not populate key

    mocker.patch.object(primary, "generate_text", return_value="Gemini live response")
    provider = FallbackAIProvider(primary=primary, fallback=fallback)

    res = await provider.generate_text("Explain module X")
    assert res == "Gemini live response"

    # When Gemini fails and GROQ_API_KEY is missing, must raise clean AIProviderError (not Groq offline demo stub)
    mocker.patch.object(
        primary,
        "generate_text",
        side_effect=AIProviderError("Gemini 503 https://internal/secret", provider="gemini")
    )
    with pytest.raises(AIProviderError) as exc_info:
        await provider.generate_text("Explain module X")

    assert "AI service is temporarily unavailable. Please try again in a moment." in str(exc_info.value)
    assert "secret" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_gemini_generate_text_configures_low_thinking_and_closes_client():
    """GeminiProvider uses thinking_level=LOW, max_output_tokens=2048, and closes SDK client."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    provider = GeminiProvider(api_key="test-gemini-key")
    mock_client = MagicMock()
    mock_client.aio.models.generate_content = AsyncMock(
        return_value=SimpleNamespace(text="Concise answer")
    )
    mock_client.aio.aclose = AsyncMock()
    mock_client.close = MagicMock()
    provider._client = mock_client

    result = await provider.generate_text("Explain auth", system_prompt="Be concise")

    assert result == "Concise answer"
    cfg = mock_client.aio.models.generate_content.call_args.kwargs["config"]
    assert cfg.max_output_tokens == 2048
    assert cfg.thinking_config is not None
    assert str(cfg.thinking_config.thinking_level).endswith("LOW")
    mock_client.aio.aclose.assert_awaited_once()
    mock_client.close.assert_called_once()
    assert provider._client is None


@pytest.mark.asyncio
async def test_gemini_generate_text_timeout_logs_clear_error_and_closes_client(caplog):
    """asyncio.TimeoutError raises an informative AIProviderError, logs details, and closes client."""
    import asyncio
    import logging
    from unittest.mock import AsyncMock, MagicMock

    provider = GeminiProvider(api_key="test-gemini-key", model_name="gemini-3.8-flash")
    mock_client = MagicMock()
    mock_client.aio.models.generate_content = AsyncMock(side_effect=asyncio.TimeoutError())
    mock_client.aio.aclose = AsyncMock()
    mock_client.close = MagicMock()
    provider._client = mock_client

    with caplog.at_level(logging.ERROR, logger="repopilot.ai.gemini"):
        with pytest.raises(AIProviderError) as exc_info:
            await provider.generate_text("Explain large module")

    assert "timed out" in str(exc_info.value).lower()
    assert "gemini-3.8-flash" in str(exc_info.value)
    assert any("timed out" in rec.message.lower() for rec in caplog.records)
    mock_client.aio.aclose.assert_awaited_once()
    mock_client.close.assert_called_once()
    assert provider._client is None


@pytest.mark.asyncio
async def test_gemini_embedding_timeout_raises_clear_error_and_closes_client(caplog):
    """asyncio.TimeoutError during embeddings raises clear AIProviderError and closes client."""
    import asyncio
    import logging
    from unittest.mock import AsyncMock, MagicMock

    provider = GeminiProvider(api_key="test-gemini-key")
    mock_client = MagicMock()
    mock_client.aio.models.embed_content = AsyncMock(side_effect=asyncio.TimeoutError())
    mock_client.aio.aclose = AsyncMock()
    mock_client.close = MagicMock()
    provider._client = mock_client

    with caplog.at_level(logging.ERROR, logger="repopilot.ai.gemini"):
        with pytest.raises(AIProviderError) as exc_info:
            await provider.generate_embeddings_batch(["chunk text"])

    assert "timed out" in str(exc_info.value).lower()
    assert any("timed out" in rec.message.lower() for rec in caplog.records)
    mock_client.aio.aclose.assert_awaited_once()
    mock_client.close.assert_called_once()


@pytest.mark.asyncio
async def test_fallback_provider_engages_groq_on_gemini_timeout(mocker):
    """FallbackAIProvider routes to Groq when Gemini times out."""
    primary = GeminiProvider(api_key="mock_gemini")
    fallback = GroqProvider(api_key="mock_groq")

    mocker.patch.object(
        primary,
        "generate_text",
        side_effect=AIProviderError("Gemini API request timed out after 30.0s (model=gemini-3.8-flash)", provider="gemini")
    )
    mocker.patch.object(fallback, "generate_text", return_value="Groq timeout fallback answer")

    provider = FallbackAIProvider(primary=primary, fallback=fallback)
    result = await provider.generate_text("Explain this repository")

    assert result == "Groq timeout fallback answer"
