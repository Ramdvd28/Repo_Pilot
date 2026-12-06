from typing import List, Dict, Any, Optional
from pathlib import Path
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, select
from fastapi import HTTPException, status

from app.models.schema_models import SecurityFinding, CodeQualityFinding, Analysis
from app.services.clone_service import CloneService
from app.services.repo_service import RepositoryService
from app.analyzers.security_analyzer import SecurityAnalyzer
from app.analyzers.dependency_analyzer import DependencyAnalyzer
from app.ai.factory import get_ai_provider

SECURITY_SCAN_ANALYSIS_TYPE = "security_scan"
EMPTY_COUNTS = {"critical": 0, "high": 0, "medium": 0, "low": 0}


class SecurityService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.clone_service = CloneService()
        self.repo_service = RepositoryService(db)
        self.security_analyzer = SecurityAnalyzer()
        self.dependency_analyzer = DependencyAnalyzer()
        self.ai_provider = get_ai_provider()

    @staticmethod
    def _has_directory_contents(repo_dir: Path) -> bool:
        return repo_dir.exists() and repo_dir.is_dir() and any(repo_dir.iterdir())

    async def _record_scan_analysis(
        self,
        repo_id: str,
        scan_status: str,
        total_findings: int,
        counts: Dict[str, int],
        summary: str,
        error_message: Optional[str] = None,
    ) -> Analysis:
        await self.db.execute(
            delete(Analysis).where(
                Analysis.repository_id == repo_id,
                Analysis.analysis_type == SECURITY_SCAN_ANALYSIS_TYPE,
            )
        )
        record = Analysis(
            repository_id=repo_id,
            analysis_type=SECURITY_SCAN_ANALYSIS_TYPE,
            summary=summary,
            report_json={
                "status": scan_status,
                "total_findings": total_findings,
                "counts": dict(counts),
                "error_message": error_message,
            },
        )
        self.db.add(record)
        return record

    async def _record_scan_failure(self, repo_id: str, error_message: str) -> None:
        try:
            await self._record_scan_analysis(
                repo_id=repo_id,
                scan_status="failed",
                total_findings=0,
                counts=dict(EMPTY_COUNTS),
                summary=error_message,
                error_message=error_message,
            )
            await self.db.commit()
        except Exception:
            await self.db.rollback()

    async def get_scan_status(self, repo_id: str) -> Dict[str, Any]:
        repo = await self.repo_service.get_by_id(repo_id)
        if not repo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Repository '{repo_id}' not found."
            )

        analysis_res = await self.db.execute(
            select(Analysis)
            .where(
                Analysis.repository_id == repo_id,
                Analysis.analysis_type == SECURITY_SCAN_ANALYSIS_TYPE,
            )
            .order_by(Analysis.created_at.desc())
        )
        latest_analysis = analysis_res.scalars().first()

        findings_res = await self.db.execute(
            select(SecurityFinding).where(SecurityFinding.repository_id == repo_id)
        )
        findings = findings_res.scalars().all()
        counts = dict(EMPTY_COUNTS)
        for finding in findings:
            sev = (finding.severity or "medium").lower()
            if sev in counts:
                counts[sev] += 1
        total_findings = len(findings)

        if latest_analysis is not None:
            report = latest_analysis.report_json or {}
            raw_status = report.get("status")
            scanned_at = latest_analysis.created_at.isoformat() if latest_analysis.created_at else None

            if raw_status == "failed":
                return {
                    "repository_id": repo_id,
                    "status": "failed",
                    "total_findings": 0,
                    "counts": dict(EMPTY_COUNTS),
                    "last_scanned_at": scanned_at,
                    "error_message": report.get("error_message") or latest_analysis.summary or "Security scan failed.",
                }

            return {
                "repository_id": repo_id,
                "status": "completed_with_findings" if total_findings > 0 else "completed_clean",
                "total_findings": total_findings,
                "counts": counts,
                "last_scanned_at": scanned_at,
                "error_message": None,
            }

        # Backward compatibility if legacy findings exist before scan-status tracking
        if total_findings > 0:
            return {
                "repository_id": repo_id,
                "status": "completed_with_findings",
                "total_findings": total_findings,
                "counts": counts,
                "last_scanned_at": None,
                "error_message": None,
            }

        return {
            "repository_id": repo_id,
            "status": "never_scanned",
            "total_findings": 0,
            "counts": dict(EMPTY_COUNTS),
            "last_scanned_at": None,
            "error_message": None,
        }

    async def run_security_scan(self, repo_id: str) -> Dict[str, Any]:
        repo = await self.repo_service.get_by_id(repo_id)
        if not repo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Repository '{repo_id}' not found."
            )

        repo_dir = self.clone_service.get_repo_dir(repo_id)
        if not self._has_directory_contents(repo_dir):
            try:
                repo_dir = await self.clone_service.clone_repository(
                    repo_id=repo.id,
                    github_url=repo.github_url,
                    default_branch=repo.default_branch or "main"
                )
            except HTTPException as exc:
                await self._record_scan_failure(repo_id, str(exc.detail))
                raise
            except Exception as exc:
                err_msg = f"Failed to clone repository for security scan: {exc}"
                await self._record_scan_failure(repo_id, err_msg)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=err_msg,
                )

        if not self._has_directory_contents(repo_dir):
            err_msg = (
                "Cloned repository directory is missing or empty. "
                "Cannot perform security scan."
            )
            await self._record_scan_failure(repo_id, err_msg)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=err_msg,
            )

        try:
            # 1. Run built-in static security rules
            static_findings = self.security_analyzer.scan_directory(repo_dir)

            # 2. Run dependency version checks
            dep_findings = self.dependency_analyzer.audit_dependencies(repo_dir)
        except HTTPException as exc:
            await self._record_scan_failure(repo_id, str(exc.detail))
            raise
        except Exception as exc:
            err_msg = f"Security scan failed while analyzing repository files: {exc}"
            await self._record_scan_failure(repo_id, err_msg)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=err_msg,
            )

        all_raw_findings = static_findings + dep_findings

        # Clear previous findings only after successful scan execution
        await self.db.execute(delete(SecurityFinding).where(SecurityFinding.repository_id == repo_id))
        await self.db.execute(delete(CodeQualityFinding).where(CodeQualityFinding.repository_id == repo_id))

        counts = dict(EMPTY_COUNTS)
        processed_findings = []

        for item in all_raw_findings:
            sev = item.get("severity", "medium").lower()
            if sev in counts:
                counts[sev] += 1

            # AI Explanation & Remediation Suggestion (gracefully degrades if AI fails)
            ai_prompt = (
                f"Vulnerability Rule: {item['rule_id']}\n"
                f"Scanner Tool: {item['tool_name']}\n"
                f"Severity: {sev}\n"
                f"File: {item['file_path']} Line {item.get('line_number', 1)}\n"
                f"Description: {item['description']}\n\n"
                f"Provide a concise 2-sentence developer explanation and a recommended code fix for this vulnerability."
            )

            try:
                explanation = await self.ai_provider.generate_text(
                    prompt=ai_prompt,
                    system_prompt="You are a senior Application Security (AppSec) engineer providing vulnerability remediation advice.",
                    temperature=0.1,
                    max_tokens=250
                )
            except Exception:
                explanation = (
                    f"{item['description']} Review {item['file_path']} line "
                    f"{item.get('line_number', 1)} and apply secure configuration or input handling."
                )

            finding_record = SecurityFinding(
                repository_id=repo_id,
                tool_name=item["tool_name"],
                severity=sev,
                file_path=item["file_path"],
                line_number=item.get("line_number", 1),
                rule_id=item["rule_id"],
                description=item["description"],
                ai_explanation=explanation
            )
            self.db.add(finding_record)

            # Also record in CodeQuality table for quality overview
            quality_record = CodeQualityFinding(
                repository_id=repo_id,
                tool_name=item["tool_name"],
                category="Security & Hardening",
                file_path=item["file_path"],
                line_number=item.get("line_number", 1),
                message=item["description"],
                ai_suggestion=explanation
            )
            self.db.add(quality_record)

            processed_findings.append({
                "rule_id": item["rule_id"],
                "tool_name": item["tool_name"],
                "severity": sev,
                "file_path": item["file_path"],
                "line_number": item.get("line_number", 1),
                "description": item["description"],
                "ai_explanation": explanation
            })

        total_findings = len(processed_findings)
        scan_status = "completed_with_findings" if total_findings > 0 else "completed_clean"
        summary_msg = (
            f"Security scan completed with {total_findings} finding(s)."
            if total_findings > 0
            else "Security scan completed with 0 findings detected."
        )
        analysis_record = await self._record_scan_analysis(
            repo_id=repo_id,
            scan_status="completed",
            total_findings=total_findings,
            counts=counts,
            summary=summary_msg,
        )

        await self.db.commit()
        scanned_at = analysis_record.created_at.isoformat() if analysis_record.created_at else None

        return {
            "repository_id": repo_id,
            "scan_status": scan_status,
            "scanned_at": scanned_at,
            "error_message": None,
            "total_findings": total_findings,
            "counts": counts,
            "findings": processed_findings
        }
