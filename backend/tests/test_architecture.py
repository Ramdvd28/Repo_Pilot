import json
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from app.analyzers.architecture_analyzer import ArchitectureAnalyzer
from app.models.schema_models import Analysis, RepositoryFile, CodeChunk


def test_architecture_analyzer_extracts_graph(tmp_path):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()

    (repo_dir / "backend").mkdir()
    (repo_dir / "backend" / "main.py").write_text("from fastapi import FastAPI\n")
    (repo_dir / "frontend").mkdir()
    (repo_dir / "frontend" / "page.tsx").write_text("export default function Page() {}\n")

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "test-repo")

    assert res["repository_name"] == "test-repo"
    assert res["total_nodes"] >= 4
    assert res["total_edges"] >= 3

    node_ids = [n["id"] for n in res["nodes"]]
    assert "node-entry" in node_ids
    assert "node-backend" in node_ids
    assert "node-frontend" in node_ids


@pytest.mark.asyncio
async def test_architecture_api_endpoints(async_client: AsyncClient, mocker, tmp_path):
    mock_meta = {
        "github_url": "https://github.com/sample/archrepo",
        "owner": "sample",
        "name": "archrepo",
        "description": "Architecture test repository",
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
        json={"github_url": "https://github.com/sample/archrepo"}
    )
    assert resp.status_code == 200
    repo_id = resp.json()["id"]

    dummy_repo_dir = tmp_path / "dummy_arch"
    dummy_repo_dir.mkdir()
    (dummy_repo_dir / "main.py").write_text("print('hello')\n")

    mocker.patch("app.services.clone_service.CloneService.clone_repository", return_value=dummy_repo_dir)
    mocker.patch("app.services.clone_service.CloneService.get_repo_dir", return_value=dummy_repo_dir)

    arch_resp = await async_client.get(f"/api/v1/repos/{repo_id}/architecture")
    assert arch_resp.status_code == 200
    data = arch_resp.json()
    assert "nodes" in data
    assert "edges" in data


def test_nodegoat_architecture_excludes_repopilot_defaults(tmp_path):
    repo_dir = tmp_path / "NodeGoat"
    (repo_dir / "app" / "routes").mkdir(parents=True)
    (repo_dir / "app" / "data").mkdir(parents=True)
    (repo_dir / "app" / "views").mkdir(parents=True)
    (repo_dir / "config").mkdir(parents=True)

    (repo_dir / "package.json").write_text(
        json.dumps(
            {
                "name": "NodeGoat",
                "main": "server.js",
                "dependencies": {
                    "express": "^4.17.1",
                    "mongodb": "^3.6.0",
                    "mongoose": "^5.11.0",
                    "swig": "^1.4.2",
                },
            }
        )
    )
    (repo_dir / "server.js").write_text(
        "const express = require('express');\n"
        "const routes = require('./app/routes');\n"
        "const config = require('./config/config');\n"
    )
    (repo_dir / "app" / "routes" / "index.js").write_text(
        "const config = require('../../config/config');\n"
        "const UserDAO = require('../data/user-dao');\n"
    )
    (repo_dir / "app" / "data" / "user-dao.js").write_text(
        "const mongodb = require('mongodb');\n"
    )
    (repo_dir / "app" / "views" / "login.html").write_text("<h1>Login</h1>\n")
    (repo_dir / "config" / "config.js").write_text("module.exports = { port: 4000 };\n")
    (repo_dir / "docker-compose.yml").write_text("services:\n  mongo:\n    image: mongo:4\n")

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "NodeGoat")

    serialized = json.dumps(res).lower()
    for forbidden in ("fastapi", "pgvector", "postgresql", "gemini", "groq", "github rest api", "next.js", "monaco"):
        assert forbidden not in serialized, f"Unexpected RepoPilot term '{forbidden}' in NodeGoat graph"

    labels = " | ".join(n["data"]["label"] for n in res["nodes"])
    assert "Express.js" in labels
    assert "Swig Templates" in labels
    assert "MongoDB" in labels
    assert any(e["id"] == "edge-mod-app-config" for e in res["edges"])

    # Verify evidence-backed technologies & real file paths with no fabricated values
    node_by_id = {n["id"]: n for n in res["nodes"]}
    backend_data = node_by_id["node-backend"]["data"]
    assert "Express.js" in backend_data["technologies"]
    assert "package.json" in backend_data["files"]
    assert "app/routes/index.js" in backend_data["files"]
    assert "manifest" not in backend_data["files"]

    db_data = node_by_id["node-db"]["data"]
    assert any("MongoDB" in t for t in db_data["technologies"])
    assert "app/data/user-dao.js" in db_data["files"]
    assert "manifest" not in db_data["files"]

    mod_app_data = node_by_id["node-mod-app"]["data"]
    assert all(f.startswith("app/") for f in mod_app_data["files"])


def test_minimal_repository_omits_unsupported_components(tmp_path):
    repo_dir = tmp_path / "minimal"
    repo_dir.mkdir()
    (repo_dir / "hello.py").write_text("print('hello world')\n")
    (repo_dir / "README.md").write_text("# Minimal Repo\n")

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "minimal")

    assert res["total_nodes"] == 1
    assert res["total_edges"] == 0
    assert [n["id"] for n in res["nodes"]] == ["node-entry"]


@pytest.mark.asyncio
async def test_fastapi_indexed_files_architecture_and_empty_clone_guard(
    async_client: AsyncClient, db_session: AsyncSession, mocker, tmp_path
):
    mocker.patch(
        "app.services.github_service.GitHubService.fetch_repository_metadata",
        return_value={
            "github_url": "https://github.com/sample/fastapi-service",
            "owner": "sample",
            "name": "fastapi-service",
            "description": "FastAPI service",
            "stars": 5,
            "forks": 1,
            "open_issues": 0,
            "default_branch": "main",
            "primary_language": "Python",
            "languages": {"Python": 100},
            "topics": [],
        },
    )

    resp = await async_client.post(
        "/api/v1/repos/analyze",
        json={"github_url": "https://github.com/sample/fastapi-service"},
    )
    assert resp.status_code == 200
    repo_id = resp.json()["id"]

    # Insert indexed RepositoryFile and CodeChunk records in DB without any disk clone
    db_session.add_all(
        [
            RepositoryFile(
                repository_id=repo_id,
                file_path="requirements.txt",
                language=None,
                size_bytes=64,
                total_lines=3,
            ),
            RepositoryFile(
                repository_id=repo_id,
                file_path="api/main.py",
                language="Python",
                size_bytes=120,
                total_lines=6,
            ),
            CodeChunk(
                repository_id=repo_id,
                file_path="requirements.txt",
                language="Text",
                start_line=1,
                end_line=3,
                content="fastapi==0.110.0\nsqlalchemy==2.0.0\nasyncpg==0.29.0\ngoogle-genai==1.0.0\n",
            ),
            CodeChunk(
                repository_id=repo_id,
                file_path="api/main.py",
                language="Python",
                start_line=1,
                end_line=4,
                content="from fastapi import FastAPI\nfrom sqlalchemy.ext.asyncio import AsyncSession\n",
            ),
        ]
    )
    await db_session.commit()

    # Ensure CloneService is NOT relied upon when PostgreSQL indexed files exist
    mocker.patch(
        "app.services.clone_service.CloneService.get_repo_dir",
        return_value=tmp_path / "nonexistent_dir",
    )
    clone_mock = mocker.patch(
        "app.services.clone_service.CloneService.clone_repository",
        side_effect=AssertionError("Should not clone when indexed files are present"),
    )

    arch_resp = await async_client.get(f"/api/v1/repos/{repo_id}/architecture")
    assert arch_resp.status_code == 200
    assert clone_mock.call_count == 0
    graph = arch_resp.json()
    node_ids = [n["id"] for n in graph["nodes"]]
    assert "node-backend" in node_ids
    assert "node-db" in node_ids
    assert "node-ai" in node_ids
    assert "node-frontend" not in node_ids
    assert "node-external" not in node_ids

    # POST /generate also succeeds and recomputes cleanly
    regen_resp = await async_client.post(f"/api/v1/repos/{repo_id}/architecture/generate")
    assert regen_resp.status_code == 200
    assert regen_resp.json()["total_nodes"] == graph["total_nodes"]


@pytest.mark.asyncio
async def test_architecture_empty_clone_returns_422(
    async_client: AsyncClient, mocker, tmp_path
):
    mocker.patch(
        "app.services.github_service.GitHubService.fetch_repository_metadata",
        return_value={
            "github_url": "https://github.com/sample/empty-arch",
            "owner": "sample",
            "name": "empty-arch",
            "description": "Empty clone",
            "stars": 0,
            "forks": 0,
            "open_issues": 0,
            "default_branch": "main",
            "primary_language": "Python",
            "languages": {"Python": 100},
            "topics": [],
        },
    )

    repo_id = (
        await async_client.post(
            "/api/v1/repos/analyze",
            json={"github_url": "https://github.com/sample/empty-arch"},
        )
    ).json()["id"]

    empty_dir = tmp_path / "empty_arch_dir"
    empty_dir.mkdir()
    mocker.patch("app.services.clone_service.CloneService.get_repo_dir", return_value=empty_dir)
    mocker.patch("app.services.clone_service.CloneService.clone_repository", return_value=empty_dir)

    resp = await async_client.get(f"/api/v1/repos/{repo_id}/architecture")
    assert resp.status_code == 422
    assert "empty" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_cross_repository_architecture_isolation(
    async_client: AsyncClient, db_session: AsyncSession, mocker
):
    mocker.patch(
        "app.services.github_service.GitHubService.fetch_repository_metadata",
        side_effect=[
            {
                "github_url": "https://github.com/sample/node-api",
                "owner": "sample",
                "name": "node-api",
                "description": "Node API",
                "stars": 1,
                "forks": 0,
                "open_issues": 0,
                "default_branch": "main",
                "primary_language": "JavaScript",
                "languages": {"JavaScript": 100},
                "topics": [],
            },
            {
                "github_url": "https://github.com/sample/flask-cache",
                "owner": "sample",
                "name": "flask-cache",
                "description": "Flask cache",
                "stars": 1,
                "forks": 0,
                "open_issues": 0,
                "default_branch": "main",
                "primary_language": "Python",
                "languages": {"Python": 100},
                "topics": [],
            },
        ],
    )

    repo_a = (
        await async_client.post(
            "/api/v1/repos/analyze",
            json={"github_url": "https://github.com/sample/node-api"},
        )
    ).json()["id"]
    repo_b = (
        await async_client.post(
            "/api/v1/repos/analyze",
            json={"github_url": "https://github.com/sample/flask-cache"},
        )
    ).json()["id"]

    db_session.add_all(
        [
            RepositoryFile(repository_id=repo_a, file_path="package.json", language="JSON"),
            CodeChunk(
                repository_id=repo_a,
                file_path="package.json",
                start_line=1,
                end_line=1,
                content='{"dependencies": {"express": "^4.18.0", "mongoose": "^8.0.0"}}',
            ),
            RepositoryFile(repository_id=repo_b, file_path="requirements.txt", language="Text"),
            CodeChunk(
                repository_id=repo_b,
                file_path="requirements.txt",
                start_line=1,
                end_line=2,
                content="flask==3.0.0\nredis==5.0.0\n",
            ),
        ]
    )
    await db_session.commit()

    graph_a = (await async_client.get(f"/api/v1/repos/{repo_a}/architecture")).json()
    graph_b = (await async_client.get(f"/api/v1/repos/{repo_b}/architecture")).json()
    # Second GET on repo_a should return cached repo_a graph without cross-contamination
    graph_a_cached = (await async_client.get(f"/api/v1/repos/{repo_a}/architecture")).json()

    text_a = json.dumps(graph_a)
    text_b = json.dumps(graph_b)
    assert "Express.js" in text_a and "MongoDB" in text_a
    assert "Flask" not in text_a and "Redis" not in text_a
    assert "Flask" in text_b and "Redis" in text_b
    assert "Express.js" not in text_b and "MongoDB" not in text_b
    assert graph_a_cached == graph_a


@pytest.mark.asyncio
async def test_cached_legacy_graph_without_metadata_remains_compatible(
    async_client: AsyncClient, db_session: AsyncSession, mocker
):
    mocker.patch(
        "app.services.github_service.GitHubService.fetch_repository_metadata",
        return_value={
            "github_url": "https://github.com/sample/legacy-cached",
            "owner": "sample",
            "name": "legacy-cached",
            "description": "Legacy cached graph test",
            "stars": 1,
            "forks": 0,
            "open_issues": 0,
            "default_branch": "main",
            "primary_language": "Python",
            "languages": {"Python": 100},
            "topics": [],
        },
    )

    repo_id = (
        await async_client.post(
            "/api/v1/repos/analyze",
            json={"github_url": "https://github.com/sample/legacy-cached"},
        )
    ).json()["id"]

    # Insert a version-2 cached graph missing technologies/files keys
    db_session.add(
        Analysis(
            repository_id=repo_id,
            analysis_type="architecture_graph",
            summary="Cached legacy graph",
            report_json={
                "version": 2,
                "repository_name": "legacy-cached",
                "total_nodes": 1,
                "total_edges": 0,
                "nodes": [
                    {
                        "id": "node-entry",
                        "type": "customNode",
                        "data": {
                            "label": "legacy-cached Core Application",
                            "category": "core",
                            "description": "Cached summary",
                            "icon": "Layers",
                        },
                        "position": {"x": 350, "y": 50},
                    }
                ],
                "edges": [],
            },
        )
    )
    await db_session.commit()

    resp = await async_client.get(f"/api/v1/repos/{repo_id}/architecture")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_nodes"] == 1
    assert data["nodes"][0]["data"]["technologies"] == []
    assert data["nodes"][0]["data"]["files"] == []
