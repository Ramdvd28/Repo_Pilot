import pytest
from httpx import AsyncClient
from pathlib import Path


@pytest.mark.asyncio
async def test_security_api_endpoints(async_client: AsyncClient, mocker, tmp_path):
    mock_meta = {
        "github_url": "https://github.com/sample/secrepo",
        "owner": "sample",
        "name": "secrepo",
        "description": "Security test repository",
        "stars": 1,
        "forks": 0,
        "open_issues": 0,
        "default_branch": "main",
        "primary_language": "Python",
        "languages": {"Python": 100},
        "topics": []
    }

    mocker.patch(
        "app.services.github_service.GitHubService.fetch_repository_metadata",
        return_value=mock_meta
    )

    resp = await async_client.post(
        "/api/v1/repos/analyze",
        json={"github_url": "https://github.com/sample/secrepo"}
    )
    assert resp.status_code == 200
    repo_id = resp.json()["id"]

    # Mock CloneService to point to dummy repo directory with vulnerable code
    dummy_repo_dir = tmp_path / "dummy_sec_repo"
    dummy_repo_dir.mkdir()
    (dummy_repo_dir / "app.py").write_text("api_key = 'AKIA1234567890SECRETKEY'\n")

    mocker.patch(
        "app.services.clone_service.CloneService.clone_repository",
        return_value=dummy_repo_dir
    )
    mocker.patch(
        "app.services.clone_service.CloneService.get_repo_dir",
        return_value=dummy_repo_dir
    )

    # 1. Trigger security scan
    scan_resp = await async_client.post(f"/api/v1/repos/{repo_id}/security/scan")
    assert scan_resp.status_code == 200
    scan_data = scan_resp.json()
    assert "counts" in scan_data
    assert "findings" in scan_data

    # 2. GET security findings
    sec_resp = await async_client.get(f"/api/v1/repos/{repo_id}/security")
    assert sec_resp.status_code == 200
    sec_findings = sec_resp.json()
    assert len(sec_findings) >= 1
    assert all(f["tool_name"] == "Built-in Static Rules" for f in sec_findings)

    # 3. GET persistent scan status
    status_resp = await async_client.get(f"/api/v1/repos/{repo_id}/security/status")
    assert status_resp.status_code == 200
    status_data = status_resp.json()
    assert status_data["status"] == "completed_with_findings"
    assert status_data["total_findings"] == len(sec_findings)

    # 4. GET quality findings
    qual_resp = await async_client.get(f"/api/v1/repos/{repo_id}/quality")
    assert qual_resp.status_code == 200
    qual_findings = qual_resp.json()
    assert len(qual_findings) >= 1


@pytest.mark.asyncio
async def test_clean_repository_scan_returns_zero_findings_and_no_fallback(
    async_client: AsyncClient, mocker, tmp_path
):
    mock_meta = {
        "github_url": "https://github.com/pallets/markupsafe",
        "owner": "pallets",
        "name": "markupsafe",
        "description": "Safely add untrusted strings to HTML/XML markup.",
        "stars": 100,
        "forks": 10,
        "open_issues": 1,
        "default_branch": "main",
        "primary_language": "Python",
        "languages": {"Python": 100},
        "topics": [],
    }
    mocker.patch(
        "app.services.github_service.GitHubService.fetch_repository_metadata",
        return_value=mock_meta,
    )

    resp = await async_client.post(
        "/api/v1/repos/analyze",
        json={"github_url": "https://github.com/pallets/markupsafe"},
    )
    assert resp.status_code == 200
    repo_id = resp.json()["id"]

    # Initially never scanned
    initial_status = await async_client.get(f"/api/v1/repos/{repo_id}/security/status")
    assert initial_status.status_code == 200
    assert initial_status.json()["status"] == "never_scanned"
    assert initial_status.json()["total_findings"] == 0

    # Clean cloned repository (no secrets, injections, or vulnerable manifests)
    clean_repo_dir = tmp_path / "clean_markupsafe"
    (clean_repo_dir / "src" / "markupsafe").mkdir(parents=True)
    (clean_repo_dir / "src" / "markupsafe" / "__init__.py").write_text(
        "def escape(value: str) -> str:\n    return value.replace('&', '&amp;')\n"
    )
    (clean_repo_dir / "pyproject.toml").write_text('[project]\nname = "MarkupSafe"\n')

    mocker.patch(
        "app.services.clone_service.CloneService.get_repo_dir",
        return_value=clean_repo_dir,
    )

    scan_resp = await async_client.post(f"/api/v1/repos/{repo_id}/security/scan")
    assert scan_resp.status_code == 200
    scan_data = scan_resp.json()
    assert scan_data["total_findings"] == 0
    assert scan_data["findings"] == []
    assert scan_data["counts"] == {"critical": 0, "high": 0, "medium": 0, "low": 0}
    assert scan_data["scan_status"] == "completed_clean"

    # Confirm no fabricated SEMGREP-CORS-WILDCARD / backend/app/main.py finding
    sec_resp = await async_client.get(f"/api/v1/repos/{repo_id}/security")
    assert sec_resp.status_code == 200
    assert sec_resp.json() == []

    # Confirm persistent clean scan completion status
    post_status = await async_client.get(f"/api/v1/repos/{repo_id}/security/status")
    assert post_status.status_code == 200
    post_data = post_status.json()
    assert post_data["status"] == "completed_clean"
    assert post_data["total_findings"] == 0
    assert post_data["last_scanned_at"] is not None


@pytest.mark.asyncio
async def test_security_scan_fails_cleanly_on_empty_clone_directory(
    async_client: AsyncClient, mocker, tmp_path
):
    mock_meta = {
        "github_url": "https://github.com/sample/emptyrepo",
        "owner": "sample",
        "name": "emptyrepo",
        "description": "Empty clone test repo",
        "stars": 1,
        "forks": 0,
        "open_issues": 0,
        "default_branch": "main",
        "primary_language": "Python",
        "languages": {"Python": 100},
        "topics": [],
    }
    mocker.patch(
        "app.services.github_service.GitHubService.fetch_repository_metadata",
        return_value=mock_meta,
    )

    resp = await async_client.post(
        "/api/v1/repos/analyze",
        json={"github_url": "https://github.com/sample/emptyrepo"},
    )
    assert resp.status_code == 200
    repo_id = resp.json()["id"]

    empty_dir = tmp_path / "empty_clone_dir"
    empty_dir.mkdir()

    mocker.patch(
        "app.services.clone_service.CloneService.get_repo_dir",
        return_value=empty_dir,
    )
    mocker.patch(
        "app.services.clone_service.CloneService.clone_repository",
        return_value=empty_dir,
    )

    scan_resp = await async_client.post(f"/api/v1/repos/{repo_id}/security/scan")
    assert scan_resp.status_code == 422
    assert "empty" in scan_resp.json()["detail"].lower()

    status_resp = await async_client.get(f"/api/v1/repos/{repo_id}/security/status")
    assert status_resp.status_code == 200
    status_data = status_resp.json()
    assert status_data["status"] == "failed"
    assert "empty" in (status_data["error_message"] or "").lower()
