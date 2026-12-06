"""
Tests for the Semantic RAG pipeline:
- Gemini Embedding 2 integration (single + batch, task_type, output_dimensionality=768, normalization)
- PostgreSQL pgvector cosine similarity query construction & repository scoping
- Top-5 retrieval & metadata preservation
- In-memory LRU embedding cache & DB re-ingestion embedding reuse
- Automatic TF-IDF fallback when pgvector, API keys, or embeddings are unavailable
- IngestionService integration with embedding generation
- Alembic migration offline SQL generation
"""
import math
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.ai.base import AIProviderError
from app.ai.gemini_provider import GeminiProvider
from app.core.config import settings
from app.core.database import pgvector_available, set_pgvector_available
from app.models.repository import Repository
from app.models.schema_models import CodeChunk
from app.rag.rag_engine import RAGEngine
from app.rag.vector_store import (
    EmbeddingCache,
    VectorStoreService,
    clear_embedding_cache,
    format_chunk_for_embedding,
    get_embedding_cache,
)


@pytest.fixture(autouse=True)
def reset_cache_and_pgvector_flag():
    clear_embedding_cache()
    orig = pgvector_available()
    yield
    clear_embedding_cache()
    set_pgvector_available(orig)


@pytest.mark.asyncio
async def test_gemini_embedding_2_supported_api_and_normalization(mocker):
    """GeminiProvider uses google-genai SDK with model='gemini-embedding-2', output_dimensionality=768, and normalizes vectors."""
    provider = GeminiProvider(api_key="test-gemini-key")

    mock_response = SimpleNamespace(
        embeddings=[SimpleNamespace(values=[3.0, 4.0] + [0.0] * 766)]
    )
    mock_embed = AsyncMock(return_value=mock_response)
    provider._client = MagicMock()
    provider._client.aio.models.embed_content = mock_embed

    vec = await provider.generate_embedding("def authenticate(): pass", task_type="retrieval_query")

    assert len(vec) == 768
    # [3, 4, 0...] normalized to [0.6, 0.8, 0...]
    assert math.isclose(vec[0], 0.6, rel_tol=1e-5)
    assert math.isclose(vec[1], 0.8, rel_tol=1e-5)
    assert math.isclose(math.sqrt(sum(x * x for x in vec)), 1.0, rel_tol=1e-5)

    mock_embed.assert_awaited_once()
    call_kwargs = mock_embed.call_args.kwargs
    assert call_kwargs["model"] == (settings.GEMINI_EMBEDDING_MODEL or "gemini-embedding-2")
    assert len(call_kwargs["contents"]) == 1
    assert call_kwargs["contents"][0].parts[0].text == "def authenticate(): pass"
    assert call_kwargs["config"].task_type == "RETRIEVAL_QUERY"
    assert call_kwargs["config"].output_dimensionality == 768


@pytest.mark.asyncio
async def test_gemini_embedding_2_batch_uses_separate_content_objects():
    """Batching multiple code chunks sends separate Content objects so gemini-embedding-2 does not merge them."""
    from google.genai import _transformers as genai_t

    provider = GeminiProvider(api_key="test-gemini-key")
    mock_response = SimpleNamespace(
        embeddings=[
            SimpleNamespace(values=[1.0] + [0.0] * 767),
            SimpleNamespace(values=[0.0, 1.0] + [0.0] * 766),
        ]
    )
    mock_embed = AsyncMock(return_value=mock_response)
    provider._client = MagicMock()
    provider._client.aio.models.embed_content = mock_embed

    vectors = await provider.generate_embeddings_batch(["chunk alpha", "chunk beta"], task_type="retrieval_document")

    assert len(vectors) == 2
    sent_contents = mock_embed.call_args.kwargs["contents"]
    assert len(sent_contents) == 2
    assert len(genai_t.t_contents(sent_contents)) == 2
    assert mock_embed.call_args.kwargs["config"].task_type == "RETRIEVAL_DOCUMENT"
    assert mock_embed.call_args.kwargs["config"].output_dimensionality == 768


@pytest.mark.asyncio
async def test_gemini_embedding_live_failure_raises_error():
    """When configured with an API key, live API failures raise AIProviderError instead of storing random vectors."""
    provider = GeminiProvider(api_key="test-gemini-key")
    provider._client = MagicMock()
    provider._client.aio.models.embed_content = AsyncMock(side_effect=RuntimeError("429 Quota exceeded"))

    with pytest.raises(AIProviderError):
        await provider.generate_embedding("some code", task_type="retrieval_document")


@pytest.mark.asyncio
async def test_embedding_cache_prevents_duplicate_api_calls(db_session):
    """EmbeddingCache avoids redundant embedding API calls for identical repeated queries and chunks."""
    provider = MagicMock()
    provider.is_configured.return_value = True
    provider.generate_embedding = AsyncMock(return_value=[0.1] * 768)
    provider.generate_embeddings_batch = AsyncMock(return_value=[[0.2] * 768])

    vs = VectorStoreService(db_session, embedding_provider=provider)

    # First query call -> cache miss -> invokes API once
    v1 = await vs._get_embedding("How does auth work?", task_type="retrieval_query")
    # Second identical query -> cache hit -> does NOT invoke API
    v2 = await vs._get_embedding("How does auth work?", task_type="retrieval_query")

    assert v1 == v2
    assert provider.generate_embedding.await_count == 1
    cache = get_embedding_cache()
    assert cache.hits >= 1

    # Different task_type uses distinct cache key (asymmetric retrieval safety)
    await vs._get_embedding("How does auth work?", task_type="retrieval_document")
    assert provider.generate_embedding.await_count == 2


@pytest.mark.asyncio
async def test_embedding_cache_lru_eviction():
    """EmbeddingCache enforces max_size via LRU eviction."""
    cache = EmbeddingCache(max_size=2)
    cache.set("k1", [1.0])
    cache.set("k2", [2.0])
    assert cache.get("k1") == [1.0]  # k1 becomes most recently used
    cache.set("k3", [3.0])           # k2 should be evicted
    assert "k1" in cache
    assert "k2" not in cache
    assert "k3" in cache


@pytest.mark.asyncio
async def test_semantic_cosine_similarity_query_and_repo_isolation(db_session):
    """
    When pgvector is enabled, search_relevant_chunks executes cosine similarity search (<=>)
    restricted strictly to the target repository_id and top_k=5, preserving all chunk metadata.
    """
    set_pgvector_available(True)

    provider = MagicMock()
    provider.is_configured.return_value = True
    provider.generate_embedding = AsyncMock(return_value=[0.5] * 768)

    fake_row = SimpleNamespace(
        id="chunk-1",
        repository_id="repo-target",
        file_path="backend/app/auth/jwt.py",
        language="Python",
        start_line=12,
        end_line=48,
        symbol_name="verify_jwt_token",
        content="def verify_jwt_token(token: str): return decode(token)",
        embedding_model="gemini-embedding-2",
        created_at=None,
        similarity=0.94,
    )

    mock_result = MagicMock()
    mock_result.fetchall.return_value = [fake_row]

    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=mock_result)

    vs = VectorStoreService(mock_db, embedding_provider=provider)
    results = await vs.search_relevant_chunks(
        repository_id="repo-target",
        query="How are JWT tokens verified?",
        top_k=5,
    )

    assert len(results) == 1
    chunk = results[0]
    assert chunk.repository_id == "repo-target"
    assert chunk.file_path == "backend/app/auth/jwt.py"
    assert chunk.start_line == 12
    assert chunk.end_line == 48
    assert chunk.symbol_name == "verify_jwt_token"
    assert chunk.language == "Python"
    assert chunk.embedding_model == "gemini-embedding-2"

    # Inspect executed SQL statement & bind params
    mock_db.execute.assert_awaited_once()
    sql_clause, params = mock_db.execute.call_args.args
    sql_text = str(sql_clause)
    assert "<=>" in sql_text
    assert "WHERE repository_id = :repo_id" in sql_text
    assert "embedding IS NOT NULL" in sql_text
    assert "LIMIT :top_k" in sql_text
    assert params["repo_id"] == "repo-target"
    assert params["top_k"] == 5
    assert params["query_vec"].startswith("[0.5,")


@pytest.mark.asyncio
async def test_semantic_search_falls_back_to_tfidf_on_error_or_empty_vectors(db_session):
    """
    If pgvector semantic search raises an error or returns no embedded rows,
    search_relevant_chunks gracefully falls back to TF-IDF over repository chunks.
    """
    set_pgvector_available(True)

    repo = Repository(
        id="repo-fallback",
        github_url="https://github.com/test/fallback",
        owner="test",
        name="fallback",
        default_branch="main",
    )
    db_session.add(repo)
    await db_session.commit()

    chunk = CodeChunk(
        repository_id="repo-fallback",
        file_path="app/payments.py",
        language="Python",
        start_line=10,
        end_line=30,
        symbol_name="process_stripe_charge",
        content="def process_stripe_charge(amount):\n    return stripe.Charge.create(amount=amount)\n",
    )
    db_session.add(chunk)
    await db_session.commit()

    provider = MagicMock()
    provider.is_configured.return_value = True
    provider.generate_embedding = AsyncMock(side_effect=AIProviderError("Embedding API timeout", provider="gemini"))

    vs = VectorStoreService(db_session, embedding_provider=provider)
    results = await vs.search_relevant_chunks("repo-fallback", "How are Stripe payments processed?", top_k=5)

    assert len(results) == 1
    assert results[0].file_path == "app/payments.py"
    assert results[0].symbol_name == "process_stripe_charge"


@pytest.mark.asyncio
async def test_embed_chunks_batches_and_reuses_cached_embeddings(db_session):
    """
    embed_chunks skips uncached API calls for chunks present in reused_embeddings or EmbeddingCache,
    and batches remaining chunks into Gemini Embedding 2 calls.
    """
    repo = Repository(
        id="repo-embed-batch",
        github_url="https://github.com/test/embed-batch",
        owner="test",
        name="embed-batch",
        default_branch="main",
    )
    db_session.add(repo)
    await db_session.commit()

    c1 = CodeChunk(
        repository_id="repo-embed-batch",
        file_path="a.py",
        language="Python",
        start_line=1,
        end_line=5,
        symbol_name="fn_a",
        content="def fn_a(): return 1",
    )
    c2 = CodeChunk(
        repository_id="repo-embed-batch",
        file_path="b.py",
        language="Python",
        start_line=1,
        end_line=5,
        symbol_name="fn_b",
        content="def fn_b(): return 2",
    )
    db_session.add_all([c1, c2])
    await db_session.commit()

    # Track SQL UPDATE calls without requiring a real PostgreSQL vector column
    mock_db = MagicMock()
    chunks_result = MagicMock()
    chunks_result.scalars.return_value.all.return_value = [c1, c2]
    mock_db.execute = AsyncMock(side_effect=[chunks_result, MagicMock(), MagicMock()])
    mock_db.commit = AsyncMock()

    provider = MagicMock()
    provider.is_configured.return_value = True
    provider.generate_embeddings_batch = AsyncMock(return_value=[[0.9] * 768])

    import hashlib
    reused_hash = hashlib.sha256(c1.content.encode("utf-8")).hexdigest()
    reused_map = {reused_hash: [0.1] * 768}

    vs = VectorStoreService(mock_db, embedding_provider=provider)
    stats = await vs.embed_chunks("repo-embed-batch", batch_size=50, reused_embeddings=reused_map)

    assert stats["reused"] == 1
    assert stats["embedded"] == 1
    assert stats["failed"] == 0
    # Only c2 (uncached) should have been sent to Gemini batch embedding API
    provider.generate_embeddings_batch.assert_awaited_once()
    sent_texts = provider.generate_embeddings_batch.call_args.args[0]
    assert len(sent_texts) == 1
    assert "fn_b" in sent_texts[0]
    assert "b.py" in sent_texts[0]


@pytest.mark.asyncio
async def test_ingestion_triggers_embedding_when_pgvector_available(async_client, mocker, tmp_path):
    """IngestionService calls VectorStoreService.embed_chunks during repository indexing when pgvector is enabled."""
    set_pgvector_available(True)

    mock_meta = {
        "github_url": "https://github.com/sample/semantic-ingest",
        "owner": "sample",
        "name": "semantic-ingest",
        "description": "Semantic ingest test",
        "stars": 1,
        "forks": 0,
        "open_issues": 0,
        "default_branch": "main",
        "primary_language": "Python",
        "languages": {"Python": 100},
        "topics": [],
    }
    mocker.patch("app.services.github_service.GitHubService.fetch_repository_metadata", return_value=mock_meta)

    resp = await async_client.post(
        "/api/v1/repos/analyze",
        json={"github_url": "https://github.com/sample/semantic-ingest"},
    )
    assert resp.status_code == 200
    repo_id = resp.json()["id"]

    dummy_repo_dir = tmp_path / "cloned_semantic"
    dummy_repo_dir.mkdir()
    (dummy_repo_dir / "service.py").write_text("def handle_order(order_id):\n    return order_id\n")

    mocker.patch("app.services.clone_service.CloneService.clone_repository", return_value=dummy_repo_dir)
    mocker.patch("app.rag.vector_store.VectorStoreService.embed_chunks", new=AsyncMock(return_value={
        "total_chunks": 1, "embedded": 1, "reused": 0, "skipped": 0, "failed": 0,
        "model": "gemini-embedding-2", "dimensions": 768,
    }))

    ingest_resp = await async_client.post(f"/api/v1/repos/{repo_id}/ingest")
    assert ingest_resp.status_code == 200
    data = ingest_resp.json()
    assert data["embeddings"]["embedded"] == 1
    assert data["embeddings"]["model"] == "gemini-embedding-2"


@pytest.mark.asyncio
async def test_rag_engine_requests_top_5_and_does_not_send_entire_repo(db_session, mocker):
    """RAGEngine retrieves top_k=5 chunks and sends only focused top-5 context to the LLM (not all chunks)."""
    repo = Repository(
        id="repo-top5-rag",
        github_url="https://github.com/test/top5-rag",
        owner="test",
        name="top5-rag",
        default_branch="main",
    )
    db_session.add(repo)
    await db_session.commit()

    for i in range(12):
        db_session.add(CodeChunk(
            repository_id="repo-top5-rag",
            file_path=f"src/mod_{i}.py",
            language="Python",
            start_line=1,
            end_line=10,
            symbol_name=f"func_{i}",
            content=f"def func_{i}(): return 'auth handler {i}'",
        ))
    await db_session.commit()

    rag = RAGEngine(db_session)
    search_spy = mocker.spy(rag.vector_store, "search_relevant_chunks")
    gen_mock = mocker.patch.object(rag.ai_provider, "generate_text", return_value="Auth works via func_0.")

    answer, sources = await rag.answer_question("repo-top5-rag", "How does auth handler work?")

    assert answer == "Auth works via func_0."
    search_spy.assert_awaited_once_with(repository_id="repo-top5-rag", query="How does auth handler work?", top_k=5)
    assert len(sources) == 5
    prompt_sent = gen_mock.call_args.kwargs["prompt"]
    assert prompt_sent.count("--- Source ") == 5


@pytest.mark.asyncio
async def test_tfidf_fallback_search(db_session):
    """TF-IDF fallback works when pgvector is unavailable (SQLite tests)."""
    set_pgvector_available(False)

    repo = Repository(
        id="test-tfidf-repo",
        github_url="https://github.com/test/tfidf-repo",
        owner="test",
        name="tfidf-repo",
        default_branch="main",
    )
    db_session.add(repo)
    await db_session.commit()

    chunks = [
        CodeChunk(
            repository_id="test-tfidf-repo",
            file_path="app/auth.py",
            language="Python",
            start_line=1,
            end_line=20,
            symbol_name="authenticate_user",
            content="def authenticate_user(username, password):\n    # Verify credentials and return JWT token\n    return jwt.encode(payload, secret)\n",
        ),
        CodeChunk(
            repository_id="test-tfidf-repo",
            file_path="app/database.py",
            language="Python",
            start_line=1,
            end_line=15,
            symbol_name="get_connection",
            content="def get_connection():\n    return psycopg2.connect(database='mydb')\n",
        ),
    ]
    db_session.add_all(chunks)
    await db_session.commit()

    vs = VectorStoreService(db_session)
    results = await vs.search_relevant_chunks("test-tfidf-repo", "How does authentication work?", top_k=5)
    assert len(results) > 0
    assert results[0].file_path == "app/auth.py"


@pytest.mark.asyncio
async def test_search_scoped_to_repository_tfidf(db_session):
    """TF-IDF fallback search is strictly restricted to the requested repository."""
    set_pgvector_available(False)

    repo_a = Repository(id="repo-a", github_url="https://github.com/test/repo-a", owner="test", name="repo-a")
    repo_b = Repository(id="repo-b", github_url="https://github.com/test/repo-b", owner="test", name="repo-b")
    db_session.add_all([repo_a, repo_b])
    await db_session.commit()

    db_session.add_all([
        CodeChunk(repository_id="repo-a", file_path="main.py", language="Python", start_line=1, end_line=5, symbol_name="main", content="def main(): pass"),
        CodeChunk(repository_id="repo-b", file_path="secret.py", language="Python", start_line=1, end_line=5, symbol_name="main", content="def main(): secret"),
    ])
    await db_session.commit()

    vs = VectorStoreService(db_session)
    results = await vs.search_relevant_chunks("repo-a", "main", top_k=5)
    assert {c.repository_id for c in results} == {"repo-a"}


def test_format_chunk_for_embedding():
    """Embedding text formatting preserves file path, language, symbol, and code content."""
    text = format_chunk_for_embedding(
        file_path="backend/app/auth.py",
        content="def login(): pass",
        symbol_name="login",
        language="Python",
    )
    assert "File: backend/app/auth.py" in text
    assert "Language: Python" in text
    assert "Symbol: login" in text
    assert "def login(): pass" in text


def test_alembic_pgvector_migration_offline_sql():
    """Verify Alembic migration generates valid PostgreSQL pgvector SQL (extension, column, HNSW cosine index)."""
    import os
    backend_dir = Path(__file__).resolve().parent.parent
    cmd = [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"]
    env = {**os.environ, "DATABASE_URL": "postgresql://repopilot:pass@localhost:5432/repopilot_db"}

    proc = subprocess.run(cmd, cwd=str(backend_dir), env=env, capture_output=True, text=True, check=True)
    sql = proc.stdout
    assert "CREATE EXTENSION IF NOT EXISTS vector" in sql
    assert "vector(768)" in sql
    assert "vector_cosine_ops" in sql
    assert "embedding_model" in sql


@pytest.mark.asyncio
async def test_embed_chunks_respects_serverless_time_budget(db_session):
    """When max_duration_seconds is exhausted between batches, embed_chunks stops gracefully and marks partial=True."""
    c1 = CodeChunk(repository_id="repo-budget", file_path="a.py", language="Python", start_line=1, end_line=5, symbol_name="a", content="def a(): pass")
    c2 = CodeChunk(repository_id="repo-budget", file_path="b.py", language="Python", start_line=1, end_line=5, symbol_name="b", content="def b(): pass")

    mock_db = MagicMock()
    chunks_result = MagicMock()
    chunks_result.scalars.return_value.all.return_value = [c1, c2]
    mock_db.execute = AsyncMock(side_effect=[chunks_result, MagicMock()])
    mock_db.commit = AsyncMock()

    provider = MagicMock()
    provider.is_configured.return_value = True
    provider.generate_embeddings_batch = AsyncMock(return_value=[[0.1] * 768])

    vs = VectorStoreService(mock_db, embedding_provider=provider)
    # batch_size=1, max_duration_seconds=0.0 allows batch 0 then stops cleanly before batch 1
    stats = await vs.embed_chunks("repo-budget", batch_size=1, max_duration_seconds=0.0)

    assert stats["embedded"] == 1
    assert stats["partial"] is True
    assert stats["skipped"] == 1
    assert provider.generate_embeddings_batch.await_count == 1
