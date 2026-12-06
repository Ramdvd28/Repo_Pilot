import pytest
from httpx import AsyncClient
from pathlib import Path


@pytest.mark.asyncio
async def test_ingest_and_query_files(async_client: AsyncClient, mocker, tmp_path):
    # 1. Create dummy repository via analyze mock
    mock_meta = {
        "github_url": "https://github.com/sample/testrepo",
        "owner": "sample",
        "name": "testrepo",
        "description": "Test repository",
        "stars": 10,
        "forks": 2,
        "open_issues": 1,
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
        json={"github_url": "https://github.com/sample/testrepo"}
    )
    assert resp.status_code == 200
    repo_data = resp.json()
    repo_id = repo_data["id"]

    # Mock CloneService to point to tmp_path dummy repo
    dummy_repo_dir = tmp_path / "dummy_cloned_repo"
    dummy_repo_dir.mkdir()
    (dummy_repo_dir / "app.py").write_text("def hello():\n    print('world')\n")
    (dummy_repo_dir / "README.md").write_text("# Test Repo\nSample documentation\n")

    mocker.patch(
        "app.services.clone_service.CloneService.clone_repository",
        return_value=dummy_repo_dir
    )
    mocker.patch(
        "app.services.clone_service.CloneService.get_repo_dir",
        return_value=dummy_repo_dir
    )

    # 2. Trigger Ingest
    ingest_resp = await async_client.post(f"/api/v1/repos/{repo_id}/ingest")
    assert ingest_resp.status_code == 200
    ingest_data = ingest_resp.json()
    assert ingest_data["files_indexed"] == 2
    assert ingest_data["chunks_created"] >= 2

    # 3. GET files list
    files_resp = await async_client.get(f"/api/v1/repos/{repo_id}/files")
    assert files_resp.status_code == 200
    files = files_resp.json()
    assert len(files) == 2
    file_paths = [f["file_path"] for f in files]
    assert "app.py" in file_paths
    assert "README.md" in file_paths

    # 4. GET file content safely
    content_resp = await async_client.get(f"/api/v1/repos/{repo_id}/files/content?path=app.py")
    assert content_resp.status_code == 200
    content_data = content_resp.json()
    assert "def hello():" in content_data["content"]

    # 5. Path traversal security test on endpoint
    traversal_resp = await async_client.get(f"/api/v1/repos/{repo_id}/files/content?path=../../etc/passwd")
    assert traversal_resp.status_code == 403

    # 6. Sequential re-ingestion must still work (manual Ingest Repository button)
    reingest_resp = await async_client.post(f"/api/v1/repos/{repo_id}/ingest")
    assert reingest_resp.status_code == 200
    assert reingest_resp.json()["files_indexed"] == 2


@pytest.mark.asyncio
async def test_duplicate_concurrent_ingestion_rejected_with_409(async_client: AsyncClient, mocker, tmp_path):
    """Concurrent ingestion requests for the same repository must be rejected with HTTP 409."""
    import asyncio
    from app.services.ingestion_service import _active_ingestions

    mock_meta = {
        "github_url": "https://github.com/sample/dup-ingest",
        "owner": "sample",
        "name": "dup-ingest",
        "description": "Duplicate lock test",
        "stars": 1,
        "forks": 0,
        "open_issues": 0,
        "default_branch": "main",
        "primary_language": "Python",
        "languages": {"Python": 100},
        "topics": []
    }
    mocker.patch("app.services.github_service.GitHubService.fetch_repository_metadata", return_value=mock_meta)

    resp = await async_client.post("/api/v1/repos/analyze", json={"github_url": "https://github.com/sample/dup-ingest"})
    assert resp.status_code == 200
    repo_id = resp.json()["id"]

    # Simulate an already in-flight ingestion for repo_id
    _active_ingestions.add(repo_id)
    try:
        dup_resp = await async_client.post(f"/api/v1/repos/{repo_id}/ingest")
        assert dup_resp.status_code == 409
        assert "already in progress" in dup_resp.json()["detail"].lower()
    finally:
        _active_ingestions.discard(repo_id)


@pytest.mark.asyncio
async def test_analyze_then_ingest_enables_rag_chat_retrieval(async_client: AsyncClient, mocker, tmp_path):
    """Verify sequential analyze -> ingest -> chat retrieves indexed code chunks."""
    mock_meta = {
        "github_url": "https://github.com/pallets/itsdangerous-test",
        "owner": "pallets",
        "name": "itsdangerous-test",
        "description": "Cryptographic signing helpers",
        "stars": 100,
        "forks": 10,
        "open_issues": 2,
        "default_branch": "main",
        "primary_language": "Python",
        "languages": {"Python": 100},
        "topics": []
    }
    mocker.patch("app.services.github_service.GitHubService.fetch_repository_metadata", return_value=mock_meta)

    analyze_resp = await async_client.post(
        "/api/v1/repos/analyze",
        json={"github_url": "https://github.com/pallets/itsdangerous-test"}
    )
    assert analyze_resp.status_code == 200
    repo_id = analyze_resp.json()["id"]

    dummy_dir = tmp_path / "itsdangerous_clone"
    dummy_dir.mkdir()
    (dummy_dir / "signer.py").write_text("class TimestampSigner:\n    def sign(self, value):\n        return f'{value}.sig'\n")

    mocker.patch("app.services.clone_service.CloneService.clone_repository", return_value=dummy_dir)
    ingest_resp = await async_client.post(f"/api/v1/repos/{repo_id}/ingest")
    assert ingest_resp.status_code == 200
    assert ingest_resp.json()["chunks_created"] >= 1

    mocker.patch(
        "app.ai.fallback_provider.FallbackAIProvider.generate_text",
        return_value="TimestampSigner in signer.py handles cryptographic signing."
    )
    chat_resp = await async_client.post(
        f"/api/v1/repos/{repo_id}/chat",
        json={"question": "How does TimestampSigner work?"}
    )
    assert chat_resp.status_code == 200
    chat_data = chat_resp.json()
    assert len(chat_data["sources"]) >= 1
    assert chat_data["sources"][0]["file_path"] == "signer.py"
