from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.services.doc_generator_service import DocGeneratorService

router = APIRouter()


class DocSectionSchema(BaseModel):
    id: str
    title: str


class DocSourceSchema(BaseModel):
    evidence_id: Optional[str] = None
    evidence_key: Optional[str] = None
    fact_type: Optional[str] = None
    file_path: str
    start_line: int = 1
    end_line: int = 1
    language: Optional[str] = None
    symbol_name: Optional[str] = None
    snippet: Optional[str] = None


class TechDocsResponse(BaseModel):
    repository_id: str
    owner: str
    name: str
    status: str = "ready"
    generation_mode: str = "ai"
    repository_type: str = "unknown"
    documentation: str
    sections: List[DocSectionSchema] = Field(default_factory=list)
    sources: List[DocSourceSchema] = Field(default_factory=list)
    facts: Dict[str, Any] = Field(default_factory=dict)
    validation_warnings: List[str] = Field(default_factory=list)
    commit_sha: Optional[str] = None
    generated_at: Optional[str] = None
    indexed_revision: Optional[str] = None
    is_stale: bool = False
    insufficient_evidence: bool = False
    truncated: bool = False
    error_message: Optional[str] = None


@router.post("/{repo_id}/docs/generate", response_model=TechDocsResponse)
async def generate_technical_docs(
    repo_id: str,
    db: AsyncSession = Depends(get_db)
):
    """
    Generates (or explicitly regenerates) evidence-backed technical documentation
    and persists it to PostgreSQL. Preserves prior valid cached docs on failure.
    """
    service = DocGeneratorService(db)
    return await service.generate_technical_docs(repo_id)


@router.get("/{repo_id}/docs", response_model=TechDocsResponse)
async def get_technical_docs(
    repo_id: str,
    db: AsyncSession = Depends(get_db)
):
    """
    Retrieves previously cached technical documentation without invoking Gemini or Groq.
    Returns status='not_generated' if documentation has not been generated yet.
    """
    service = DocGeneratorService(db)
    return await service.get_cached_docs(repo_id)
