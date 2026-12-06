import time
import hashlib
from typing import Dict, Any, List, Set
from pgvector import Vector as PgVector
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, text
from fastapi import HTTPException, status

from app.models.schema_models import RepositoryFile, CodeChunk
from app.services.clone_service import CloneService
from app.services.file_scanner_service import FileScannerService
from app.services.chunker_service import CodeChunkerService
from app.services.repo_service import RepositoryService
from app.core.database import pgvector_available, is_serverless_env
from app.core.config import settings

# Track in-flight ingestions per repository_id to prevent concurrent duplicate ingestion
_active_ingestions: Set[str] = set()


class IngestionService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.clone_service = CloneService()
        self.scanner_service = FileScannerService()
        self.chunker_service = CodeChunkerService()
        self.repo_service = RepositoryService(db)

    async def _collect_existing_embeddings(self, repo_id: str) -> Dict[str, List[float]]:
        """
        Collects previously stored embeddings for unchanged code chunks so re-indexing
        avoids redundant Gemini Embedding API calls.
        """
        if not pgvector_available():
            return {}

        current_model = settings.GEMINI_EMBEDDING_MODEL or "gemini-embedding-2"
        reused: Dict[str, List[float]] = {}
        try:
            stmt = text("""
                SELECT content, embedding::text AS embedding_text
                FROM code_chunks
                WHERE repository_id = :repo_id
                  AND embedding IS NOT NULL
                  AND embedding_model = :model
            """)
            result = await self.db.execute(stmt, {"repo_id": repo_id, "model": current_model})
            for row in result.fetchall():
                if row.content and row.embedding_text:
                    vec = PgVector._from_text(row.embedding_text)
                    content_hash = hashlib.sha256(row.content.encode("utf-8")).hexdigest()
                    reused[content_hash] = vec
        except Exception as e:
            print(f"[Ingestion] Could not load cached DB embeddings before re-ingest: {e}")

        return reused

    async def ingest_repository(self, repo_id: str) -> Dict[str, Any]:
        start_time = time.time()

        # 1. Fetch Repository record
        repo = await self.repo_service.get_by_id(repo_id)
        if not repo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Repository '{repo_id}' not found."
            )

        # 2. Prevent duplicate concurrent ingestion for the same repository
        if repo.id in _active_ingestions:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Repository ingestion is already in progress. Please wait for it to finish."
            )

        _active_ingestions.add(repo.id)
        try:
            # 3. Clone repository to storage
            cloned_dir = await self.clone_service.clone_repository(
                repo_id=repo.id,
                github_url=repo.github_url,
                default_branch=repo.default_branch or "main"
            )

            # 4. Scan directory tree
            scanned_files = self.scanner_service.scan_repository(cloned_dir)

            # 5. Snapshot existing valid embeddings before replacing chunks (cache reuse)
            reused_embeddings = await self._collect_existing_embeddings(repo.id)

            # 6. Clear existing files and chunks in DB for this repo_id
            await self.db.execute(delete(RepositoryFile).where(RepositoryFile.repository_id == repo.id))
            await self.db.execute(delete(CodeChunk).where(CodeChunk.repository_id == repo.id))

            total_files_indexed = 0
            total_chunks_created = 0
            languages_count: Dict[str, int] = {}

            # 7. Process files and generate chunks
            for file_info in scanned_files:
                rel_path = file_info["file_path"]
                full_path = file_info["full_path"]
                language = file_info["language"]
                size_bytes = file_info["size_bytes"]
                total_lines = file_info["total_lines"]

                # Save RepositoryFile model
                file_record = RepositoryFile(
                    repository_id=repo.id,
                    file_path=rel_path,
                    language=language,
                    size_bytes=size_bytes,
                    total_lines=total_lines
                )
                self.db.add(file_record)
                total_files_indexed += 1

                if language:
                    languages_count[language] = languages_count.get(language, 0) + 1

                # Read file content safely for chunking
                try:
                    with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                        content = f.read()
                except Exception:
                    continue

                # Generate chunks
                chunks_data = self.chunker_service.chunk_file_content(
                    content=content,
                    file_path=rel_path,
                    language=language
                )

                for chunk_dict in chunks_data:
                    chunk_record = CodeChunk(
                        repository_id=repo.id,
                        file_path=chunk_dict["file_path"],
                        language=chunk_dict["language"],
                        start_line=chunk_dict["start_line"],
                        end_line=chunk_dict["end_line"],
                        symbol_name=chunk_dict["symbol_name"],
                        content=chunk_dict["content"]
                    )
                    self.db.add(chunk_record)
                    total_chunks_created += 1

            await self.db.commit()

            # 8. Generate and store Gemini embeddings in pgvector (bounded by serverless time budget)
            embedding_stats = None
            if pgvector_available() and settings.SEMANTIC_RAG_ENABLED:
                try:
                    from app.rag.vector_store import VectorStoreService
                    vector_store = VectorStoreService(self.db)
                    budget = settings.INGESTION_EMBEDDING_BUDGET_SECONDS if is_serverless_env() else None
                    embedding_stats = await vector_store.embed_chunks(
                        repo.id,
                        reused_embeddings=reused_embeddings,
                        max_duration_seconds=budget,
                    )
                    print(f"[Ingestion] Embeddings processed: {embedding_stats}")
                except Exception as e:
                    print(f"[Ingestion] Embedding generation failed (non-fatal): {e}")
                    embedding_stats = {"error": str(e)}

            duration = round(time.time() - start_time, 2)

            result = {
                "repository_id": repo.id,
                "status": "success",
                "files_indexed": total_files_indexed,
                "chunks_created": total_chunks_created,
                "languages_found": languages_count,
                "ingestion_time_seconds": duration
            }

            if embedding_stats:
                result["embeddings"] = embedding_stats

            return result
        finally:
            _active_ingestions.discard(repo.id)
