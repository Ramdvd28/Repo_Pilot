from pathlib import Path
from typing import Any, Dict, List, Optional
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException, status

from app.analyzers.architecture_analyzer import ArchitectureAnalyzer
from app.models.schema_models import Analysis, CodeChunk, RepositoryFile
from app.services.clone_service import CloneService
from app.services.repo_service import RepositoryService

ARCH_GRAPH_ANALYSIS_TYPE = "architecture_graph"
ARCH_GRAPH_VERSION = 4
SUPPORTED_CACHED_VERSIONS = {2, 3, 4}


class ArchitectureService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.clone_service = CloneService()
        self.repo_service = RepositoryService(db)
        self.analyzer = ArchitectureAnalyzer()

    @staticmethod
    def _has_directory_contents(repo_dir: Path) -> bool:
        return repo_dir.exists() and repo_dir.is_dir() and any(repo_dir.iterdir())

    async def _load_indexed_files(self, repo_id: str) -> List[Dict[str, Any]]:
        files_res = await self.db.execute(
            select(RepositoryFile)
            .where(RepositoryFile.repository_id == repo_id)
            .order_by(RepositoryFile.file_path.asc())
        )
        repo_files = files_res.scalars().all()
        if not repo_files:
            return []

        chunks_res = await self.db.execute(
            select(
                CodeChunk.file_path,
                CodeChunk.start_line,
                CodeChunk.end_line,
                CodeChunk.content,
            )
            .where(CodeChunk.repository_id == repo_id)
            .order_by(
                CodeChunk.file_path.asc(),
                CodeChunk.start_line.asc(),
                CodeChunk.end_line.asc(),
            )
        )
        chunks_by_path: Dict[str, List[tuple]] = {}
        for file_path, start_line, end_line, chunk_content in chunks_res.all():
            if chunk_content:
                chunks_by_path.setdefault(file_path, []).append(
                    (start_line, end_line, chunk_content)
                )

        def _reconstruct_chunks(entries: List[tuple]) -> str:
            reconstructed_lines: List[str] = []
            last_end = 0
            for start_line, end_line, chunk_content in entries:
                lines = chunk_content.splitlines()
                if not lines:
                    continue
                if isinstance(start_line, int) and start_line >= 1:
                    if start_line <= last_end:
                        overlap = last_end - start_line + 1
                        lines = lines[overlap:]
                    inferred_end = end_line if isinstance(end_line, int) else (start_line + len(chunk_content.splitlines()) - 1)
                    if inferred_end > last_end:
                        last_end = inferred_end
                reconstructed_lines.extend(lines)
            return "\n".join(reconstructed_lines)

        return [
            {
                "file_path": rf.file_path,
                "language": rf.language,
                "content": _reconstruct_chunks(chunks_by_path.get(rf.file_path, [])),
            }
            for rf in repo_files
        ]

    async def _get_cached_graph(self, repo_id: str) -> Optional[Dict[str, Any]]:
        res = await self.db.execute(
            select(Analysis)
            .where(
                Analysis.repository_id == repo_id,
                Analysis.analysis_type == ARCH_GRAPH_ANALYSIS_TYPE,
            )
            .order_by(Analysis.created_at.desc())
        )
        cached = res.scalars().first()
        if not cached or not isinstance(cached.report_json, dict):
            return None

        payload = cached.report_json
        if (
            payload.get("version") in SUPPORTED_CACHED_VERSIONS
            and isinstance(payload.get("nodes"), list)
            and isinstance(payload.get("edges"), list)
            and "repository_name" in payload
        ):
            return {
                "repository_name": payload["repository_name"],
                "repository_type": payload.get("repository_type", "unknown"),
                "entrypoint": payload.get("entrypoint"),
                "analysis_version": payload.get("version", 2),
                "total_nodes": payload.get("total_nodes", len(payload["nodes"])),
                "total_edges": payload.get("total_edges", len(payload["edges"])),
                "nodes": payload["nodes"],
                "edges": payload["edges"],
            }
        return None

    async def _save_cached_graph(self, repo_id: str, graph: Dict[str, Any]) -> None:
        await self.db.execute(
            delete(Analysis).where(
                Analysis.repository_id == repo_id,
                Analysis.analysis_type == ARCH_GRAPH_ANALYSIS_TYPE,
            )
        )
        record = Analysis(
            repository_id=repo_id,
            analysis_type=ARCH_GRAPH_ANALYSIS_TYPE,
            summary=(
                f"Architecture graph with {graph['total_nodes']} node(s) "
                f"and {graph['total_edges']} edge(s)."
            ),
            report_json={
                "version": ARCH_GRAPH_VERSION,
                **graph,
            },
        )
        self.db.add(record)
        await self.db.commit()

    async def get_architecture_graph(
        self, repo_id: str, force_refresh: bool = False
    ) -> Dict[str, Any]:
        repo = await self.repo_service.get_by_id(repo_id)
        if not repo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Repository '{repo_id}' not found."
            )

        if not force_refresh:
            cached = await self._get_cached_graph(repo_id)
            if cached is not None:
                return cached

        # 1. Prefer indexed PostgreSQL RepositoryFile + CodeChunk records (serverless-safe)
        indexed_files = await self._load_indexed_files(repo_id)
        if indexed_files:
            graph = self.analyzer.analyze_indexed_files(
                files=indexed_files,
                repo_name=repo.name,
            )
            await self._save_cached_graph(repo_id, graph)
            return graph

        # 2. Fallback to non-empty cloned repository directory if not ingested yet
        repo_dir = self.clone_service.get_repo_dir(repo_id)
        if not self._has_directory_contents(repo_dir):
            try:
                repo_dir = await self.clone_service.clone_repository(
                    repo_id=repo.id,
                    github_url=repo.github_url,
                    default_branch=repo.default_branch or "main"
                )
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Failed to clone repository for architecture analysis: {exc}",
                )

        if not self._has_directory_contents(repo_dir):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Repository has no indexed files and cloning produced an empty directory. "
                    "Please ingest the repository before generating the architecture graph."
                ),
            )

        graph = self.analyzer.analyze_repository(repo_dir=repo_dir, repo_name=repo.name)
        await self._save_cached_graph(repo_id, graph)
        return graph
