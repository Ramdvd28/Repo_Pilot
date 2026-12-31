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


@pytest.mark.asyncio
async def test_groq_provider_rejects_empty_and_whitespace_responses(mocker):
    """GroqProvider never returns empty, null, or whitespace-only text on HTTP 200."""
    from unittest.mock import AsyncMock, MagicMock

    provider = GroqProvider(api_key="mock_groq", model_name="llama-3.3-70b-versatile")
    for bad_content in ("", "   \n\t ", None):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "choices": [{"finish_reason": "stop", "message": {"content": bad_content}}]
        }
        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.post = AsyncMock(return_value=mock_resp)
        mocker.patch("app.ai.groq_provider.httpx.AsyncClient", return_value=mock_client)

        with pytest.raises(AIProviderError) as exc_info:
            await provider.generate_text("Say ok", max_tokens=64)
        assert "empty" in str(exc_info.value).lower()


@pytest.mark.asyncio
async def test_groq_provider_reasoning_budget_and_single_bounded_retry(mocker):
    """
    Reasoning models reserve headroom for low budgets and perform at most one
    bounded retry when reasoning exhausts the completion budget (finish_reason=length).
    """
    from unittest.mock import AsyncMock, MagicMock

    provider = GroqProvider(api_key="mock_groq", model_name="openai/gpt-oss-120b")
    budgets_sent = []

    resp1 = MagicMock()
    resp1.status_code = 200
    resp1.json.return_value = {
        "choices": [
            {
                "finish_reason": "length",
                "message": {"content": "", "reasoning": "internal chain of thought"},
            }
        ],
        "usage": {"completion_tokens_details": {"reasoning_tokens": 256}},
    }
    resp2 = MagicMock()
    resp2.status_code = 200
    resp2.json.return_value = {
        "choices": [{"finish_reason": "stop", "message": {"content": "Fallback OK"}}],
        "usage": {"completion_tokens_details": {"reasoning_tokens": 40}},
    }
    responses = [resp1, resp2]

    async def fake_post(_url, json=None, headers=None):
        budgets_sent.append(json["max_tokens"])
        return responses.pop(0)

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(side_effect=fake_post)
    mocker.patch("app.ai.groq_provider.httpx.AsyncClient", return_value=mock_client)

    out = await provider.generate_text("Reply concisely", max_tokens=48)
    assert out == "Fallback OK"
    assert provider.last_retry_count == 1
    assert provider.last_finish_reason == "stop"
    assert budgets_sent[0] == 256
    assert budgets_sent[1] == 768

    # Must NEVER retry more than once if retry also returns finish_reason=length with empty content
    exhausted_resp = MagicMock()
    exhausted_resp.status_code = 200
    exhausted_resp.json.return_value = {
        "choices": [
            {
                "finish_reason": "length",
                "message": {"content": "", "reasoning": "still reasoning"},
            }
        ],
        "usage": {"completion_tokens_details": {"reasoning_tokens": 768}},
    }
    post_calls = []

    async def always_exhausted(_url, json=None, headers=None):
        post_calls.append(json["max_tokens"])
        return exhausted_resp

    mock_client.post = AsyncMock(side_effect=always_exhausted)
    with pytest.raises(AIProviderError) as exc_info:
        await provider.generate_text("Complex task", max_tokens=48)
    assert len(post_calls) == 2
    assert provider.last_retry_count == 1
    assert "exhausted" in str(exc_info.value).lower()
    assert "still reasoning" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_fallback_provider_engages_groq_when_gemini_empty_or_whitespace(mocker):
    """Gemini empty/whitespace responses also fail cleanly and trigger Groq fallback."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    primary = GeminiProvider(api_key="test-gemini-key", model_name="gemini-3.5-flash-lite")
    mock_client = MagicMock()
    mock_client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text="   \n "))
    mock_client.aio.aclose = AsyncMock()
    mock_client.close = MagicMock()
    primary._client = mock_client

    fallback = GroqProvider(api_key="mock_groq")
    mocker.patch.object(fallback, "generate_text", return_value="Recovered via Groq")

    provider = FallbackAIProvider(primary=primary, fallback=fallback)
    res = await provider.generate_text("Explain module")
    assert res == "Recovered via Groq"


@pytest.mark.asyncio
async def test_groq_provider_separates_413_payload_too_large_from_429_rate_limit(mocker):
    """HTTP 413 fails immediately without retrying identical oversized payload; 429 reports rate_limit."""
    from unittest.mock import AsyncMock, MagicMock

    provider = GroqProvider(api_key="mock_groq", model_name="openai/gpt-oss-120b")

    resp_413 = MagicMock()
    resp_413.status_code = 413
    resp_413.headers = {}
    resp_413.json.return_value = {"error": {"message": "Request too large"}}

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(return_value=resp_413)
    mocker.patch("app.ai.groq_provider.httpx.AsyncClient", return_value=mock_client)

    with pytest.raises(AIProviderError) as exc_413:
        await provider.generate_text("Oversized prompt", max_tokens=2048)

    assert exc_413.value.status_code == 413
    assert exc_413.value.error_code == "payload_too_large"
    assert exc_413.value.is_retryable is False
    # Must NOT retry an identical oversized request
    mock_client.post.assert_awaited_once()

    resp_429 = MagicMock()
    resp_429.status_code = 429
    resp_429.headers = {"Retry-After": "12"}
    resp_429.json.return_value = {"error": {"message": "Rate limit reached"}}
    mock_client.post = AsyncMock(return_value=resp_429)

    with pytest.raises(AIProviderError) as exc_429:
        await provider.generate_text("Rate limited prompt", max_tokens=2048)

    assert exc_429.value.status_code == 429
    assert exc_429.value.error_code == "rate_limit"
    assert exc_429.value.is_retryable is True
    # Retry-After > 5s must not stall inside serverless budget
    mock_client.post.assert_awaited_once()


@pytest.mark.asyncio
async def test_fallback_provider_uses_override_only_for_groq_leaving_chat_and_gemini_unaffected(mocker):
    """Fallback override applies strictly when routing to Groq; Gemini primary and normal AI Chat stay unchanged."""
    from app.ai.fallback_provider import use_fallback_prompt_override

    primary = GeminiProvider(api_key="mock_gemini")
    fallback = GroqProvider(api_key="mock_groq")

    p_spy = mocker.patch.object(primary, "generate_text", return_value="Gemini response")
    f_spy = mocker.patch.object(fallback, "generate_text", return_value="Groq response")

    provider = FallbackAIProvider(primary=primary, fallback=fallback)

    # 1. Primary succeeds -> receives original full prompt; override not invoked
    builder_called = False

    def _build():
        nonlocal builder_called
        builder_called = True
        return ("COMPACT PROMPT", "COMPACT SYS", 2048)

    with use_fallback_prompt_override(_build):
        out1 = await provider.generate_text("FULL PROMPT", system_prompt="FULL SYS", max_tokens=4096)

    assert out1 == "Gemini response"
    assert builder_called is False
    assert p_spy.call_args.kwargs["prompt"] == "FULL PROMPT"
    assert p_spy.call_args.kwargs["max_tokens"] == 4096
    f_spy.assert_not_called()

    # 2. Primary fails -> Groq receives compact override
    mocker.patch.object(primary, "generate_text", side_effect=AIProviderError("429 quota", provider="gemini"))
    with use_fallback_prompt_override(_build):
        out2 = await provider.generate_text("FULL PROMPT", system_prompt="FULL SYS", max_tokens=4096)

    assert out2 == "Groq response"
    assert builder_called is True
    assert f_spy.call_args.kwargs["prompt"] == "COMPACT PROMPT"
    assert f_spy.call_args.kwargs["system_prompt"] == "COMPACT SYS"
    assert f_spy.call_args.kwargs["max_tokens"] == 2048

    # 3. AI Chat without context override sends unchanged prompt on fallback
    f_spy.reset_mock()
    out3 = await provider.generate_text("CHAT QUESTION + CHUNKS", system_prompt="CHAT SYS", max_tokens=2048)
    assert out3 == "Groq response"
    assert f_spy.call_args.kwargs["prompt"] == "CHAT QUESTION + CHUNKS"
    assert f_spy.call_args.kwargs["system_prompt"] == "CHAT SYS"


@pytest.mark.asyncio
async def test_groq_429_parses_retry_after_header_and_message_hint(mocker):
    """GroqProvider extracts retry_after cleanly and only waits for short bursts inside deadline."""
    from unittest.mock import AsyncMock, MagicMock

    provider = GroqProvider(api_key="mock_groq", model_name="openai/gpt-oss-120b")

    resp_long = MagicMock()
    resp_long.status_code = 429
    resp_long.headers = {}
    resp_long.json.return_value = {
        "error": {"message": "Rate limit reached. Please try again in 14.5s."}
    }
    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(return_value=resp_long)
    mocker.patch("app.ai.groq_provider.httpx.AsyncClient", return_value=mock_client)

    with pytest.raises(AIProviderError) as exc_info:
        await provider.generate_text("Hello", max_tokens=64)

    assert exc_info.value.status_code == 429
    assert exc_info.value.error_code == "rate_limit"
    assert exc_info.value.retry_after == pytest.approx(14.5, rel=0.01)
    mock_client.post.assert_awaited_once()

    # Short burst (<= 5s) performs one single bounded wait-retry and succeeds
    resp_short = MagicMock()
    resp_short.status_code = 429
    resp_short.headers = {"Retry-After": "0.01"}
    resp_short.json.return_value = {"error": {"message": "Rate limit"}}
    resp_ok = MagicMock()
    resp_ok.status_code = 200
    resp_ok.json.return_value = {"choices": [{"finish_reason": "stop", "message": {"content": "Recovered"}}]}
    mock_client.post = AsyncMock(side_effect=[resp_short, resp_ok])

    out = await provider.generate_text("Hello", max_tokens=64)
    assert out == "Recovered"
    assert provider.last_retry_count == 1
