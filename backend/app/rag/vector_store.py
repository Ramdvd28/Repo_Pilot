import re
import time
import hashlib
from collections import OrderedDict
from typing import List, Dict, Any, Optional, Tuple
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import text
from app.models.schema_models import CodeChunk
from app.core.database import pgvector_available
from app.core.config import settings


class EmbeddingCache:
    """
    Bounded LRU in-memory cache for embedding vectors keyed by
    (model, dimensions, task_type, content_sha256).
    Prevents duplicate Gemini Embedding API calls for repeated queries and code chunks.
    """

    def __init__(self, max_size: int = 5000):
        self.max_size = max_size
        self._store: OrderedDict[str, List[float]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def build_key(text_content: str, task_type: str, model_name: str, dimensions: int) -> str:
        payload = f"{model_name}:{dimensions}:{task_type}:{text_content}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, key: str) -> Optional[List[float]]:
        vec = self._store.get(key)
        if vec is not None:
            self._store.move_to_end(key)
            self.hits += 1
            return vec
        self.misses += 1
        return None

    def set(self, key: str, embedding: List[float]) -> None:
        if key in self._store:
            self._store.move_to_end(key)
            self._store[key] = embedding
            return
        if len(self._store) >= self.max_size:
            self._store.popitem(last=False)
        self._store[key] = embedding

    def clear(self) -> None:
        self._store.clear()
        self.hits = 0
        self.misses = 0

    def __len__(self) -> int:
        return len(self._store)

    def __contains__(self, key: str) -> bool:
        return key in self._store


# Shared module-level cache instance
_embedding_cache = EmbeddingCache(max_size=5000)


def get_embedding_cache() -> EmbeddingCache:
    return _embedding_cache


def clear_embedding_cache() -> None:
    _embedding_cache.clear()


def _content_hash(text_content: str) -> str:
    """Deterministic SHA-256 hash helper."""
    return hashlib.sha256(text_content.encode("utf-8")).hexdigest()


def format_chunk_for_embedding(
    file_path: str,
    content: str,
    symbol_name: Optional[str] = None,
    language: Optional[str] = None,
) -> str:
    """Formats a code chunk with structural metadata for richer semantic embedding."""
    header_parts = [f"File: {file_path}"]
    if language:
        header_parts.append(f"Language: {language}")
    if symbol_name:
        header_parts.append(f"Symbol: {symbol_name}")
    header = " | ".join(header_parts)
    return f"{header}\n\n{content}"


class VectorStoreService:
    def __init__(self, db: AsyncSession, embedding_provider=None):
        self.db = db
        self._embedding_provider = embedding_provider

    def _get_provider(self):
        if self._embedding_provider is not None:
            return self._embedding_provider
        from app.ai.gemini_provider import GeminiProvider
        self._embedding_provider = GeminiProvider()
        return self._embedding_provider

    async def search_relevant_chunks(
        self,
        repository_id: str,
        query: str,
        top_k: int = 5
    ) -> List[CodeChunk]:
        """
        Retrieves the top_k most relevant CodeChunks scoped strictly to repository_id.
        Uses pgvector cosine similarity over Gemini Embedding 2 vectors when available,
        and falls back cleanly to TF-IDF if pgvector, Gemini API key, or embeddings are unavailable.
        """
        if settings.SEMANTIC_RAG_ENABLED and pgvector_available():
            try:
                results = await self._semantic_search(repository_id, query, top_k)
                if results:
                    return results
            except Exception as e:
                print(f"[VectorStore] Semantic search failed, falling back to TF-IDF: {e}")

        return await self._tfidf_search(repository_id, query, top_k)

    async def _semantic_search(
        self,
        repository_id: str,
        query: str,
        top_k: int
    ) -> List[CodeChunk]:
        """Cosine similarity search using PostgreSQL pgvector (<=> cosine distance)."""
        provider = self._get_provider()
        if not provider.is_configured():
            return []

        query_embedding = await self._get_embedding(query, task_type="retrieval_query")
        if not query_embedding:
            return []

        vec_str = "[" + ",".join(str(float(x)) for x in query_embedding) + "]"

        # Cosine distance (<=>) restricted strictly to the selected repository
        stmt = text("""
            SELECT id, repository_id, file_path, language, start_line, end_line,
                   symbol_name, content, embedding_model, created_at,
                   1 - (embedding <=> CAST(CAST(:query_vec AS text) AS vector)) AS similarity
            FROM code_chunks
            WHERE repository_id = :repo_id
              AND embedding IS NOT NULL
            ORDER BY embedding <=> CAST(CAST(:query_vec AS text) AS vector)
            LIMIT :top_k
        """)

        result = await self.db.execute(stmt, {
            "query_vec": vec_str,
            "repo_id": repository_id,
            "top_k": top_k
        })
        rows = result.fetchall()

        if not rows:
            return []

        chunks = []
        for row in rows:
            chunks.append(CodeChunk(
                id=row.id,
                repository_id=row.repository_id,
                file_path=row.file_path,
                language=row.language,
                start_line=row.start_line,
                end_line=row.end_line,
                symbol_name=row.symbol_name,
                content=row.content,
                embedding_model=row.embedding_model,
                created_at=row.created_at
            ))
        return chunks

    async def _get_embedding(
        self,
        text_content: str,
        task_type: str = "retrieval_document"
    ) -> Optional[List[float]]:
        """Generates a single embedding with LRU caching. Returns None if API is unavailable or fails."""
        provider = self._get_provider()
        if not provider.is_configured():
            return None

        model_name = settings.GEMINI_EMBEDDING_MODEL or "gemini-embedding-2"
        dimensions = settings.EMBEDDING_DIMENSIONS or 768
        cache_key = EmbeddingCache.build_key(text_content, task_type, model_name, dimensions)

        cached = _embedding_cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            embedding = await provider.generate_embedding(text_content, task_type=task_type)
            if embedding:
                _embedding_cache.set(cache_key, embedding)
                return embedding
        except Exception as e:
            print(f"[VectorStore] Embedding generation failed: {e}")

        return None

    async def _get_embeddings_batch(
        self,
        texts: List[str],
        task_type: str = "retrieval_document"
    ) -> List[Optional[List[float]]]:
        """Batch-generates embeddings while serving cache hits without API calls."""
        if not texts:
            return []

        provider = self._get_provider()
        if not provider.is_configured():
            return [None] * len(texts)

        model_name = settings.GEMINI_EMBEDDING_MODEL or "gemini-embedding-2"
        dimensions = settings.EMBEDDING_DIMENSIONS or 768

        results: List[Optional[List[float]]] = [None] * len(texts)
        uncached_indices: List[int] = []
        uncached_texts: List[str] = []
        uncached_keys: List[str] = []

        for idx, text_content in enumerate(texts):
            key = EmbeddingCache.build_key(text_content, task_type, model_name, dimensions)
            cached = _embedding_cache.get(key)
            if cached is not None:
                results[idx] = cached
            else:
                uncached_indices.append(idx)
                uncached_texts.append(text_content)
                uncached_keys.append(key)

        if uncached_texts:
            try:
                generated = await provider.generate_embeddings_batch(uncached_texts, task_type=task_type)
                for idx, key, vec in zip(uncached_indices, uncached_keys, generated):
                    _embedding_cache.set(key, vec)
                    results[idx] = vec
            except Exception as e:
                print(f"[VectorStore] Batch embedding failed: {e}")

        return results

    async def embed_chunks(
        self,
        repository_id: str,
        batch_size: int = 50,
        reused_embeddings: Optional[Dict[str, List[float]]] = None,
        max_duration_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Generates and stores Gemini Embedding 2 vectors for all code chunks in a repository.
        - Reuses unchanged embeddings passed in `reused_embeddings` (keyed by formatted content hash).
        - Uses LRU cache to eliminate redundant API calls.
        - Batches uncached chunks and commits per batch for resumability.
        - Stops gracefully if `max_duration_seconds` is reached to avoid serverless timeouts.
        - Skips safely when Gemini API key is missing so pseudo-vectors are never persisted.
        """
        current_model = settings.GEMINI_EMBEDDING_MODEL or "gemini-embedding-2"
        dimensions = settings.EMBEDDING_DIMENSIONS or 768
        start_time = time.monotonic()

        stmt = select(CodeChunk).where(
            CodeChunk.repository_id == repository_id
        ).where(
            (CodeChunk.embedding == None) |  # noqa: E711
            (CodeChunk.embedding_model == None) |  # noqa: E711
            (CodeChunk.embedding_model != current_model)
        )
        result = await self.db.execute(stmt)
        chunks = result.scalars().all()

        if not chunks:
            total_stmt = select(CodeChunk).where(CodeChunk.repository_id == repository_id)
            total_result = await self.db.execute(total_stmt)
            total = len(total_result.scalars().all())
            return {
                "total_chunks": total,
                "embedded": 0,
                "reused": 0,
                "skipped": total,
                "failed": 0,
                "partial": False,
                "model": current_model,
                "dimensions": dimensions,
            }

        provider = self._get_provider()
        has_api_key = provider.is_configured()

        embedded = 0
        reused = 0
        skipped = 0
        failed = 0
        partial = False

        for i in range(0, len(chunks), batch_size):
            if max_duration_seconds is not None and i > 0 and (time.monotonic() - start_time) >= max_duration_seconds:
                partial = True
                remaining = len(chunks) - i
                skipped += remaining
                print(
                    f"[VectorStore] Reached embedding time budget ({max_duration_seconds:.1f}s) for repo {repository_id}; "
                    f"committed {embedded + reused} chunks, deferred {remaining} chunks (TF-IDF fallback active)."
                )
                break

            batch = chunks[i:i + batch_size]
            pending_chunks: List[CodeChunk] = []
            pending_texts: List[str] = []

            for chunk in batch:
                formatted_text = format_chunk_for_embedding(
                    file_path=chunk.file_path,
                    content=chunk.content,
                    symbol_name=chunk.symbol_name,
                    language=chunk.language,
                )
                content_key = _content_hash(chunk.content)
                reused_vec = reused_embeddings.get(content_key) if reused_embeddings else None

                if reused_vec is not None:
                    try:
                        vec_str = "[" + ",".join(str(float(x)) for x in reused_vec) + "]"
                        await self.db.execute(text(
                            "UPDATE code_chunks SET embedding = CAST(CAST(:vec AS text) AS vector), embedding_model = :model "
                            "WHERE id = :chunk_id"
                        ), {
                            "vec": vec_str,
                            "model": current_model,
                            "chunk_id": chunk.id,
                        })
                        # Warm in-memory cache too
                        cache_key = EmbeddingCache.build_key(formatted_text, "retrieval_document", current_model, dimensions)
                        _embedding_cache.set(cache_key, reused_vec)
                        reused += 1
                    except Exception as e:
                        print(f"[VectorStore] Failed to store reused embedding for chunk {chunk.id}: {e}")
                        failed += 1
                else:
                    pending_chunks.append(chunk)
                    pending_texts.append(formatted_text)

            if pending_chunks:
                if not has_api_key:
                    skipped += len(pending_chunks)
                else:
                    vectors = await self._get_embeddings_batch(pending_texts, task_type="retrieval_document")
                    for chunk, vec in zip(pending_chunks, vectors):
                        if vec is not None:
                            try:
                                vec_str = "[" + ",".join(str(float(x)) for x in vec) + "]"
                                await self.db.execute(text(
                                    "UPDATE code_chunks SET embedding = CAST(CAST(:vec AS text) AS vector), embedding_model = :model "
                                    "WHERE id = :chunk_id"
                                ), {
                                    "vec": vec_str,
                                    "model": current_model,
                                    "chunk_id": chunk.id,
                                })
                                embedded += 1
                            except Exception as e:
                                print(f"[VectorStore] Failed to store embedding for chunk {chunk.id}: {e}")
                                failed += 1
                        else:
                            failed += 1

            await self.db.commit()

        return {
            "total_chunks": len(chunks),
            "embedded": embedded,
            "reused": reused,
            "skipped": skipped,
            "failed": failed,
            "partial": partial,
            "model": current_model,
            "dimensions": dimensions,
        }

    async def _tfidf_search(
        self,
        repository_id: str,
        query: str,
        top_k: int
    ) -> List[CodeChunk]:
        """TF-IDF / term overlap fallback search (used when semantic retrieval is unavailable)."""
        stmt = select(CodeChunk).where(CodeChunk.repository_id == repository_id)
        result = await self.db.execute(stmt)
        chunks = result.scalars().all()

        if not chunks:
            return []

        query_words = set(re.findall(r"\w+", query.lower()))
        if not query_words:
            return list(chunks[:top_k])

        scored_chunks = []
        for chunk in chunks:
            score = 0.0
            content_lower = chunk.content.lower()
            file_path_lower = chunk.file_path.lower()
            symbol_lower = (chunk.symbol_name or "").lower()

            for word in query_words:
                if len(word) < 2:
                    continue
                # Match in symbol name gives highest weight
                if symbol_lower and word in symbol_lower:
                    score += 10.0
                # Match in file path gives strong weight
                if word in file_path_lower:
                    score += 5.0
                # Match in content
                content_count = content_lower.count(word)
                if content_count > 0:
                    score += min(content_count, 5) * 1.5

            if score > 0:
                scored_chunks.append((score, chunk))

        # Sort by relevance score descending
        scored_chunks.sort(key=lambda x: x[0], reverse=True)

        if scored_chunks:
            return [chunk for score, chunk in scored_chunks[:top_k]]

        # Fallback to top_k initial chunks if no direct term match
        return list(chunks[:top_k])
