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


def test_python_library_provenance_ignores_docs_tests_and_dev_deps(tmp_path):
    """
    Reproduces a FastAPI-like Python framework repository:
    - production deps: starlette, pydantic
    - optional/dev deps: jinja2, flask, sqlalchemy, httpx, pytest
    - docs_src/app_testing/app_a/main.py & tests/ importing Flask/SQLAlchemy/httpx
    - non-code files: README.md, docs/style.css, notes.txt
    """
    repo_dir = tmp_path / "fastapi-like"
    (repo_dir / "fastapi").mkdir(parents=True)
    (repo_dir / "docs_src" / "app_testing" / "app_a").mkdir(parents=True)
    (repo_dir / "tests").mkdir(parents=True)
    (repo_dir / "docs").mkdir(parents=True)

    (repo_dir / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["pdm-backend"]\n\n'
        '[project]\nname = "sample-framework"\n'
        'dependencies = [\n  "starlette>=0.37.0",\n  "pydantic>=2.0.0",\n]\n\n'
        '[project.optional-dependencies]\n'
        'standard = ["jinja2>=3.1", "httpx>=0.27"]\n'
        'dev = ["pytest>=8.0", "flask>=3.0", "sqlalchemy>=2.0"]\n'
    )
    (repo_dir / "fastapi" / "__init__.py").write_text(
        "from .applications import FastAPI as FastAPI\n"
    )
    (repo_dir / "fastapi" / "applications.py").write_text(
        "from starlette.applications import Starlette\n"
        "class FastAPI(Starlette):\n    pass\n"
    )
    (repo_dir / "docs_src" / "app_testing" / "app_a" / "main.py").write_text(
        "from flask import Flask\napp = Flask(__name__)\n"
    )
    (repo_dir / "tests" / "test_app.py").write_text(
        "import httpx\nimport sqlalchemy\ndef test_ok(): pass\n"
    )
    (repo_dir / "README.md").write_text("# Sample Framework\n")
    (repo_dir / "docs" / "custom.css").write_text("body { color: white; }\n")
    (repo_dir / "notes.txt").write_text("release notes\n")

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "fastapi")

    assert res["repository_type"] == "library"
    assert res["entrypoint"] == "fastapi/__init__.py (package)"

    serialized = json.dumps(res).lower()
    for false_tech in ("flask", "jinja2", "sqlalchemy", "httpx", "github rest api", "docs_src"):
        assert false_tech not in serialized, f"Secondary evidence '{false_tech}' leaked into graph"

    node_by_id = {n["id"]: n for n in res["nodes"]}
    core_techs = node_by_id["node-entry"]["data"]["technologies"]
    assert "Python" in core_techs
    for non_lang in ("Markdown", "CSS", "Plain Text"):
        assert non_lang not in core_techs

    assert "node-backend" in node_by_id
    assert "Starlette" in node_by_id["node-backend"]["data"]["technologies"]
    assert "node-frontend" not in node_by_id
    assert "node-db" not in node_by_id
    assert "node-external" not in node_by_id
    assert "node-mod-docs_src" not in node_by_id
    assert "node-mod-tests" not in node_by_id
    assert "node-mod-fastapi" in node_by_id


def test_python_application_entrypoint_and_runtime_edges(tmp_path):
    repo_dir = tmp_path / "py-app"
    (repo_dir / "app").mkdir(parents=True)
    (repo_dir / "requirements.txt").write_text("fastapi==0.111.0\nsqlalchemy==2.0.0\nasyncpg==0.29.0\n")
    (repo_dir / "Dockerfile").write_text("FROM python:3.11\nCMD [\"uvicorn\", \"app.main:app\"]\n")
    (repo_dir / "app" / "main.py").write_text(
        "from fastapi import FastAPI\n"
        "from sqlalchemy.ext.asyncio import AsyncSession\n"
        "app = FastAPI()\n"
    )

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "py-app")

    assert res["repository_type"] == "application"
    assert res["entrypoint"] == "app/main.py"
    node_ids = {n["id"] for n in res["nodes"]}
    assert {"node-entry", "node-backend", "node-db", "node-mod-app"}.issubset(node_ids)
    db_edge = next(e for e in res["edges"] if e["target"] == "node-db")
    assert db_edge["relationship_type"] == "verified"


def test_frontend_only_project_architecture(tmp_path):
    repo_dir = tmp_path / "ui-only"
    (repo_dir / "src").mkdir(parents=True)
    (repo_dir / "package.json").write_text(
        json.dumps(
            {
                "name": "ui-only",
                "dependencies": {"react": "^18.2.0", "react-dom": "^18.2.0"},
                "devDependencies": {"vite": "^5.0.0", "vitest": "^1.0.0"},
            }
        )
    )
    (repo_dir / "src" / "App.tsx").write_text("import React from 'react'; export function App() { return null; }\n")

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "ui-only")

    assert res["repository_type"] == "application"
    node_ids = {n["id"] for n in res["nodes"]}
    assert "node-frontend" in node_ids
    assert "node-backend" not in node_ids
    assert "node-db" not in node_ids
    assert "node-ai" not in node_ids
    assert "node-external" not in node_ids


def test_monorepo_structure_detection(tmp_path):
    repo_dir = tmp_path / "mono"
    (repo_dir / "apps" / "web" / "src").mkdir(parents=True)
    (repo_dir / "apps" / "api").mkdir(parents=True)

    (repo_dir / "package.json").write_text(
        json.dumps({"name": "mono", "workspaces": ["apps/*", "packages/*"]})
    )
    (repo_dir / "apps" / "web" / "package.json").write_text(
        json.dumps({"name": "web", "dependencies": {"next": "^14.0.0", "react": "^18.2.0"}})
    )
    (repo_dir / "apps" / "web" / "src" / "page.tsx").write_text("export default function Page() { return null; }\n")
    (repo_dir / "apps" / "api" / "requirements.txt").write_text("fastapi==0.111.0\n")
    (repo_dir / "apps" / "api" / "server.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n")

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "mono")

    assert res["repository_type"] == "monorepo"
    assert res["analysis_version"] == 4
    node_by_id = {n["id"]: n for n in res["nodes"]}
    assert {"node-entry", "node-pkg-apps-web", "node-pkg-apps-api"}.issubset(node_by_id.keys())
    assert "node-mod-apps" not in node_by_id  # Preserves individual workspace boundaries
    assert "Next.js" in node_by_id["node-pkg-apps-web"]["data"]["technologies"]
    assert "FastAPI" in node_by_id["node-pkg-apps-api"]["data"]["technologies"]


def test_no_recognizable_architecture_returns_honest_unknown(tmp_path):
    repo_dir = tmp_path / "docs-only"
    repo_dir.mkdir()
    (repo_dir / "README.md").write_text("# Just Notes\n")
    (repo_dir / "notes.txt").write_text("Plain text only\n")

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "docs-only")

    assert res["repository_type"] == "unknown"
    assert res["entrypoint"] == "Not confidently identified"
    assert res["total_nodes"] == 1
    assert res["total_edges"] == 0
    assert res["nodes"][0]["data"]["technologies"] == []


def test_library_docstrings_maintenance_scripts_and_metadata_excluded(tmp_path):
    repo_dir = tmp_path / "framework-with-scripts"
    (repo_dir / "myfw").mkdir(parents=True)
    (repo_dir / "scripts").mkdir(parents=True)
    (repo_dir / "tools").mkdir(parents=True)

    (repo_dir / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["hatchling"]\n\n'
        '[project]\nname = "myfw"\n'
        'dependencies = ["starlette>=0.37.0"]\n'
    )
    # Metadata clutter that must never pollute Core evidence files
    (repo_dir / "LICENSE").write_text("MIT License\n")
    (repo_dir / "CITATION.cff").write_text("cff-version: 1.2.0\n")
    (repo_dir / ".gitignore").write_text("__pycache__/\n")
    (repo_dir / ".pre-commit-config.yaml").write_text("repos: []\n")
    (repo_dir / ".python-version").write_text("3.11\n")

    (repo_dir / "myfw" / "__init__.py").write_text("from .app import MyFW\n")
    # Library file whose docstring shows `app = FastAPI()` and `from flask import Flask`
    (repo_dir / "myfw" / "app.py").write_text(
        'from starlette.applications import Starlette\n'
        'class MyFW(Starlette):\n'
        '    """\n'
        '    Example:\n'
        '        from flask import Flask\n'
        '        app = FastAPI()\n'
        '    """\n'
        '    pass\n'
    )
    # Maintenance / docs / release scripts under scripts/ and tools/
    (repo_dir / "scripts" / "docs.py").write_text(
        "import jinja2\nimport httpx\nGITHUB = 'https://api.github.com/repos/x/y'\n"
    )
    (repo_dir / "tools" / "release.py").write_text(
        "import requests\nURL = 'https://api.github.com/releases'\n"
    )

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "myfw")

    assert res["repository_type"] == "library"
    assert res["entrypoint"] == "myfw/__init__.py (package)"

    serialized = json.dumps(res).lower()
    for unwanted in ("jinja2", "httpx", "requests", "github rest api", "flask"):
        assert unwanted not in serialized, f"Maintenance/docstring leak: {unwanted}"

    node_by_id = {n["id"]: n for n in res["nodes"]}
    assert "node-frontend" not in node_by_id
    assert "node-external" not in node_by_id
    assert "node-mod-scripts" not in node_by_id
    assert "node-mod-tools" not in node_by_id
    assert "node-mod-myfw" in node_by_id

    core_files = node_by_id["node-entry"]["data"]["files"]
    for meta_file in ("LICENSE", "CITATION.cff", ".gitignore", ".pre-commit-config.yaml", ".python-version"):
        assert meta_file not in core_files
    assert "pyproject.toml" in core_files
    assert "myfw/__init__.py" in core_files


def test_js_commented_bootstrap_does_not_misclassify_library(tmp_path):
    repo_dir = tmp_path / "js-sdk"
    (repo_dir / "src").mkdir(parents=True)
    (repo_dir / "package.json").write_text(
        json.dumps(
            {
                "name": "js-sdk",
                "main": "src/index.ts",
                "exports": {".": "./src/index.ts"},
            }
        )
    )
    (repo_dir / "src" / "index.ts").write_text(
        "// Example server usage:\n"
        "// const express = require('express');\n"
        "/* const app = express();\n"
        "   app.listen(3000);\n"
        "   const mongoose = require('mongoose'); */\n"
        "export function helper(x: string): string { return x.trim(); }\n"
    )

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "js-sdk")

    assert res["repository_type"] == "library"
    assert res["entrypoint"] == "src/index.ts"
    node_ids = {n["id"] for n in res["nodes"]}
    assert "node-backend" not in node_ids
    assert "node-db" not in node_ids


def test_genuine_runtime_script_under_scripts_dir_preserved(tmp_path):
    repo_dir = tmp_path / "script-runtime-app"
    (repo_dir / "scripts").mkdir(parents=True)
    (repo_dir / "package.json").write_text(
        json.dumps(
            {
                "name": "script-runtime-app",
                "scripts": {"start": "node scripts/server.js"},
                "dependencies": {"express": "^4.19.0"},
            }
        )
    )
    (repo_dir / "scripts" / "server.js").write_text(
        "const express = require('express');\n"
        "const app = express();\n"
        "app.listen(8080);\n"
    )
    # Non-runtime maintenance script in same repo remains ignored as non-primary
    (repo_dir / "scripts" / "generate-docs.js").write_text(
        "const jinja = require('swig');\n"
    )

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "script-runtime-app")

    assert res["repository_type"] == "application"
    assert res["entrypoint"] == "scripts/server.js"
    node_by_id = {n["id"]: n for n in res["nodes"]}
    assert "node-backend" in node_by_id
    assert "Express.js" in node_by_id["node-backend"]["data"]["technologies"]
    assert "scripts/server.js" in node_by_id["node-backend"]["data"]["files"]
    assert "node-frontend" not in node_by_id
    assert "node-mod-scripts" in node_by_id


def test_truncated_docstring_syntax_error_does_not_trigger_runtime_bootstrap(tmp_path):
    repo_dir = tmp_path / "truncated-lib"
    (repo_dir / "libpkg").mkdir(parents=True)
    (repo_dir / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["hatchling"]\n\n'
        '[project]\nname = "libpkg"\n'
        'dependencies = ["starlette>=0.37.0"]\n'
    )
    (repo_dir / "libpkg" / "__init__.py").write_text("from .core import Core\n")
    # Simulate truncated chunk content ending inside an unclosed triple-quoted docstring
    (repo_dir / "libpkg" / "core.py").write_text(
        "class Core:\n"
        '    """Example documentation cut off before closing delimiter:\n'
        "    from flask import Flask\n"
        "    app = FastAPI()\n"
    )

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "libpkg")

    assert res["repository_type"] == "library"
    assert res["entrypoint"] == "libpkg/__init__.py (package)"
    assert "flask" not in json.dumps(res).lower()


@pytest.mark.asyncio
async def test_indexed_overlapping_chunks_reconstruct_clean_docstrings(
    async_client: AsyncClient, db_session: AsyncSession, mocker, tmp_path
):
    mocker.patch(
        "app.services.github_service.GitHubService.fetch_repository_metadata",
        return_value={
            "github_url": "https://github.com/sample/chunked-lib",
            "owner": "sample",
            "name": "chunked-lib",
            "description": "Chunked library repo",
            "stars": 10,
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
        json={"github_url": "https://github.com/sample/chunked-lib"},
    )
    assert resp.status_code == 200
    repo_id = resp.json()["id"]

    # Chunk 1 ends right after opening """ docstring; Chunk 2 overlaps lines 3-5
    chunk1 = (
        "from starlette.applications import Starlette\n"
        "class LibApp(Starlette):\n"
        '    """\n'
        "    Usage example:\n"
        "        from flask import Flask\n"
    )
    chunk2 = (
        '    """\n'
        "    Usage example:\n"
        "        from flask import Flask\n"
        "        app = FastAPI()\n"
        '    """\n'
        "    pass\n"
    )

    db_session.add_all(
        [
            RepositoryFile(
                repository_id=repo_id,
                file_path="pyproject.toml",
                language="TOML",
                size_bytes=90,
                total_lines=4,
            ),
            RepositoryFile(
                repository_id=repo_id,
                file_path="mylib/__init__.py",
                language="Python",
                size_bytes=30,
                total_lines=1,
            ),
            RepositoryFile(
                repository_id=repo_id,
                file_path="mylib/applications.py",
                language="Python",
                size_bytes=200,
                total_lines=9,
            ),
            CodeChunk(
                repository_id=repo_id,
                file_path="pyproject.toml",
                language="TOML",
                start_line=1,
                end_line=4,
                content=(
                    '[build-system]\nrequires = ["hatchling"]\n'
                    '[project]\nname = "mylib"\n'
                    'dependencies = ["starlette>=0.37.0"]\n'
                ),
            ),
            CodeChunk(
                repository_id=repo_id,
                file_path="mylib/__init__.py",
                language="Python",
                start_line=1,
                end_line=1,
                content="from .applications import LibApp\n",
            ),
            CodeChunk(
                repository_id=repo_id,
                file_path="mylib/applications.py",
                language="Python",
                start_line=1,
                end_line=5,
                content=chunk1,
            ),
            CodeChunk(
                repository_id=repo_id,
                file_path="mylib/applications.py",
                language="Python",
                start_line=3,
                end_line=8,
                content=chunk2,
            ),
        ]
    )
    await db_session.commit()

    arch_resp = await async_client.post(f"/api/v1/repos/{repo_id}/architecture/generate")
    assert arch_resp.status_code == 200
    graph = arch_resp.json()

    assert graph["repository_type"] == "library"
    assert graph["entrypoint"] == "mylib/__init__.py (package)"
    assert "flask" not in json.dumps(graph).lower()


def test_module_edge_label_uses_singular_for_one_file(tmp_path):
    repo_dir = tmp_path / "singular-mod"
    (repo_dir / "config").mkdir(parents=True)
    (repo_dir / "app").mkdir(parents=True)
    (repo_dir / "package.json").write_text(json.dumps({"name": "singular-mod"}))
    (repo_dir / "config" / "settings.js").write_text("module.exports = {};\n")
    (repo_dir / "app" / "a.js").write_text("const x = 1;\n")
    (repo_dir / "app" / "b.js").write_text("const y = 2;\n")

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "singular-mod")
    edge_labels = {e["target"]: e["label"] for e in res["edges"]}
    assert edge_labels["node-mod-config"] == "1 file"
    assert edge_labels["node-mod-app"] == "2 files"


def test_docker_compose_merges_equivalent_database_technology_and_preserves_origins(tmp_path):
    repo_dir = tmp_path / "compose-mongo-app"
    (repo_dir / "app").mkdir(parents=True)
    (repo_dir / "package.json").write_text(
        json.dumps(
            {
                "name": "compose-mongo-app",
                "dependencies": {"express": "^4.19.0", "mongodb": "^6.0.0"},
            }
        )
    )
    (repo_dir / "docker-compose.yml").write_text(
        "version: '3'\nservices:\n  mongodb:\n    image: mongo:6\n  redis:\n    image: redis:7\n"
    )
    (repo_dir / "server.js").write_text(
        "const express = require('express');\n"
        "const { MongoClient } = require('mongodb');\n"
        "const app = express();\n"
        "app.listen(3000);\n"
    )

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "compose-mongo-app")
    node_db = next(n for n in res["nodes"] if n["id"] == "node-db")
    db_techs = node_db["data"]["technologies"]

    assert "MongoDB" in db_techs
    assert "MongoDB (Docker Compose)" not in db_techs
    assert "Redis" in db_techs  # Distinct technology remains separate
    assert "Redis (Docker Compose)" not in db_techs
    assert db_techs.count("MongoDB") == 1
    assert "configuration" in node_db["data"]["evidence_origins"]
    assert "production_source" in node_db["data"]["evidence_origins"]
    assert "production_dependency" in node_db["data"]["evidence_origins"]
    assert "docker-compose.yml" in node_db["data"]["files"]
    assert "server.js" in node_db["data"]["files"]


def test_npm_workspace_trpc_monorepo_preserves_packages_and_type_only_edges(tmp_path):
    repo_dir = tmp_path / "trpc-mono"
    (repo_dir / "packages" / "client" / "src").mkdir(parents=True)
    (repo_dir / "packages" / "server" / "src").mkdir(parents=True)
    (repo_dir / "tooling" / "typescript").mkdir(parents=True)

    # Object workspace syntax + empty apps/* glob (must NOT invent fake apps node)
    (repo_dir / "package.json").write_text(
        json.dumps({"name": "acme", "workspaces": {"packages": ["packages/*", "tooling/*", "apps/*"]}})
    )
    (repo_dir / "tsconfig.base.json").write_text('{"compilerOptions": {"strict": true}}')

    (repo_dir / "packages" / "client" / "package.json").write_text(
        json.dumps(
            {
                "name": "@acme/client",
                "main": "./dist/index.js",
                "dependencies": {
                    "@acme/server": "*",
                    "@acme/tsconfig": "*",
                    "@trpc/client": "^11.4.3",
                },
            }
        )
    )
    (repo_dir / "packages" / "client" / "tsconfig.json").write_text(
        json.dumps({"extends": "@acme/tsconfig/node24.json"})
    )
    (repo_dir / "packages" / "client" / "src" / "index.ts").write_text(
        'import { createTRPCClient } from "@trpc/client";\n'
        'import type { AppRouter } from "@acme/server";\n'
        "export const client = createTRPCClient<AppRouter>({ links: [] });\n"
    )

    (repo_dir / "packages" / "server" / "package.json").write_text(
        json.dumps(
            {
                "name": "@acme/server",
                "types": "./src/index.ts",
                "dependencies": {
                    "@acme/tsconfig": "*",
                    "@trpc/server": "^11.4.3",
                },
            }
        )
    )
    (repo_dir / "packages" / "server" / "tsconfig.json").write_text(
        json.dumps({"extends": "@acme/tsconfig/node24.json"})
    )
    (repo_dir / "packages" / "server" / "src" / "index.ts").write_text(
        'import { createHTTPServer } from "@trpc/server/adapters/standalone";\n'
        "const server = createHTTPServer({ router: {} as any });\n"
        "server.listen(3000);\n"
        "export type AppRouter = typeof server;\n"
    )

    (repo_dir / "tooling" / "typescript" / "package.json").write_text(
        json.dumps({"name": "@acme/tsconfig", "private": True, "files": ["*.json"]})
    )
    (repo_dir / "tooling" / "typescript" / "base.json").write_text('{"compilerOptions": {}}')
    (repo_dir / "tooling" / "typescript" / "node24.json").write_text('{"extends": "./base.json"}')

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "examples-npm-monorepo")

    assert res["repository_type"] == "monorepo"
    assert res["analysis_version"] == 4
    node_by_id = {n["id"]: n for n in res["nodes"]}

    # Separate package nodes; never collapsed into node-mod-packages; no fabricated UI or DB
    assert "node-mod-packages" not in node_by_id
    assert "node-mod-tooling" not in node_by_id
    assert "node-frontend" not in node_by_id
    assert "node-db" not in node_by_id
    assert {
        "node-entry",
        "node-pkg-packages-client",
        "node-pkg-packages-server",
        "node-pkg-tooling-typescript",
    } == set(node_by_id.keys())

    client_data = node_by_id["node-pkg-packages-client"]["data"]
    assert client_data["package_name"] == "@acme/client"
    assert client_data["package_path"] == "packages/client"
    assert client_data["entrypoint"] == "packages/client/src/index.ts"
    assert "tRPC Client" in client_data["technologies"]

    server_data = node_by_id["node-pkg-packages-server"]["data"]
    assert server_data["package_name"] == "@acme/server"
    assert server_data["package_path"] == "packages/server"
    assert server_data["entrypoint"] == "packages/server/src/index.ts"
    assert "tRPC Server" in server_data["technologies"]

    cfg_data = node_by_id["node-pkg-tooling-typescript"]["data"]
    assert cfg_data["package_name"] == "@acme/tsconfig"
    assert "TypeScript Config" in cfg_data["technologies"]

    edges_by_pair = {(e["source"], e["target"]): e for e in res["edges"]}
    client_to_server = edges_by_pair[("node-pkg-packages-client", "node-pkg-packages-server")]
    assert client_to_server["relationship_type"] == "type_only"

    assert (
        edges_by_pair[("node-pkg-packages-client", "node-pkg-tooling-typescript")][
            "relationship_type"
        ]
        == "configuration"
    )
    assert (
        edges_by_pair[("node-pkg-packages-server", "node-pkg-tooling-typescript")][
            "relationship_type"
        ]
        == "configuration"
    )


def test_pnpm_nested_workspaces_relative_cross_imports_and_cycles(tmp_path):
    repo_dir = tmp_path / "pnpm-nested"
    (repo_dir / "packages" / "core" / "src").mkdir(parents=True)
    (repo_dir / "packages" / "core" / "plugins" / "auth" / "src").mkdir(parents=True)
    (repo_dir / "apps" / "api" / "src").mkdir(parents=True)

    (repo_dir / "pnpm-workspace.yaml").write_text(
        "packages:\n  - 'apps/*'\n  - 'packages/**'\n  - '!**/fixtures/**'\n"
    )
    (repo_dir / "packages" / "core" / "package.json").write_text(
        json.dumps({"name": "@mono/core"})
    )
    # Circular dependency between core <-> auth plugin + relative cross-package import
    (repo_dir / "packages" / "core" / "src" / "index.ts").write_text(
        'import { authGuard } from "./../plugins/auth/src/index";\nexport const core = 1;\n'
    )
    (repo_dir / "packages" / "core" / "plugins" / "auth" / "package.json").write_text(
        json.dumps({"name": "@mono/auth", "dependencies": {"@mono/core": "workspace:*"}})
    )
    (repo_dir / "packages" / "core" / "plugins" / "auth" / "src" / "index.ts").write_text(
        'import { core } from "@mono/core";\nexport const authGuard = () => core;\n'
    )
    (repo_dir / "apps" / "api" / "package.json").write_text(
        json.dumps(
            {
                "name": "@mono/api",
                "dependencies": {"express": "^4.19.0", "@mono/core": "workspace:*"},
                "devDependencies": {"@mono/auth": "workspace:*"},
            }
        )
    )
    (repo_dir / "apps" / "api" / "src" / "server.ts").write_text(
        'import express from "express";\n'
        'import { core } from "@mono/core";\n'
        "const app = express();\napp.listen(4000);\n"
    )

    analyzer = ArchitectureAnalyzer()
    res = analyzer.analyze_repository(repo_dir, "pnpm-nested")
    node_by_id = {n["id"]: n for n in res["nodes"]}

    assert "node-pkg-packages-core" in node_by_id
    assert "node-pkg-packages-core-plugins-auth" in node_by_id
    assert "node-pkg-apps-api" in node_by_id
    assert "pnpm Workspaces" in node_by_id["node-entry"]["data"]["technologies"]

    # Nested boundary: auth files do NOT leak into core files
    assert (
        "packages/core/plugins/auth/src/index.ts"
        not in node_by_id["node-pkg-packages-core"]["data"]["files"]
    )
    assert (
        "packages/core/plugins/auth/src/index.ts"
        in node_by_id["node-pkg-packages-core-plugins-auth"]["data"]["files"]
    )

    edges_by_pair = {(e["source"], e["target"]): e for e in res["edges"]}
    assert edges_by_pair[("node-pkg-packages-core", "node-pkg-packages-core-plugins-auth")]["relationship_type"] == "runtime"
    assert edges_by_pair[("node-pkg-packages-core-plugins-auth", "node-pkg-packages-core")]["relationship_type"] == "runtime"
    assert edges_by_pair[("node-pkg-apps-api", "node-pkg-packages-core")]["relationship_type"] == "runtime"
    assert edges_by_pair[("node-pkg-apps-api", "node-pkg-packages-core-plugins-auth")]["relationship_type"] == "development"


def test_go_work_and_python_uv_workspaces_discovered(tmp_path):
    go_dir = tmp_path / "go-mono"
    (go_dir / "cmd" / "api").mkdir(parents=True)
    (go_dir / "pkg" / "store").mkdir(parents=True)
    (go_dir / "go.work").write_text("go 1.22\nuse (\n  ./cmd/api\n  ./pkg/store\n)\n")
    (go_dir / "cmd" / "api" / "go.mod").write_text("module example.com/api\n")
    (go_dir / "cmd" / "api" / "main.go").write_text('package main\nimport "example.com/store"\nfunc main() {}\n')
    (go_dir / "pkg" / "store" / "go.mod").write_text("module example.com/store\n")
    (go_dir / "pkg" / "store" / "db.go").write_text("package store\n")

    analyzer = ArchitectureAnalyzer()
    go_res = analyzer.analyze_repository(go_dir, "go-mono")
    go_ids = {n["id"] for n in go_res["nodes"]}
    assert {"node-entry", "node-pkg-cmd-api", "node-pkg-pkg-store"}.issubset(go_ids)
    go_edges = {(e["source"], e["target"]): e for e in go_res["edges"]}
    assert go_edges[("node-pkg-cmd-api", "node-pkg-pkg-store")]["relationship_type"] == "runtime"

    py_dir = tmp_path / "uv-mono"
    (py_dir / "libs" / "shared").mkdir(parents=True)
    (py_dir / "services" / "worker").mkdir(parents=True)
    (py_dir / "pyproject.toml").write_text('[tool.uv.workspace]\nmembers = ["libs/*", "services/*"]\n')
    (py_dir / "libs" / "shared" / "pyproject.toml").write_text('[project]\nname = "shared_lib"\n')
    (py_dir / "libs" / "shared" / "util.py").write_text("def ok(): return True\n")
    (py_dir / "services" / "worker" / "pyproject.toml").write_text('[project]\nname = "worker_svc"\ndependencies = ["shared_lib"]\n')
    (py_dir / "services" / "worker" / "main.py").write_text("import shared_lib\n")

    py_res = analyzer.analyze_repository(py_dir, "uv-mono")
    py_ids = {n["id"] for n in py_res["nodes"]}
    assert {"node-entry", "node-pkg-libs-shared", "node-pkg-services-worker"}.issubset(py_ids)
    py_edges = {(e["source"], e["target"]): e for e in py_res["edges"]}
    assert py_edges[("node-pkg-services-worker", "node-pkg-libs-shared")]["relationship_type"] == "runtime"
