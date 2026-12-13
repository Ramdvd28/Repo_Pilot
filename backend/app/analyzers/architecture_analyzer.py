import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from app.services.file_scanner_service import FileScannerService

MAX_ANALYZED_FILE_BYTES = 256 * 1024
CODE_EXTENSIONS = (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".java")
MANIFEST_FILES = {
    "package.json",
    "requirements.txt",
    "pyproject.toml",
    "pipfile",
    "go.mod",
    "cargo.toml",
    "pom.xml",
    "dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
}
IGNORED_TOP_DIRS = {
    ".git",
    ".github",
    "venv",
    ".venv",
    "env",
    "node_modules",
    "dist",
    "build",
    ".next",
    "__pycache__",
}


def _strip_version_spec(dep_line: str) -> Optional[str]:
    cleaned = dep_line.split("#", 1)[0].strip()
    if not cleaned or cleaned.startswith(("-", "--", "#")):
        return None
    match = re.match(r"^([A-Za-z0-9_.\-]+)", cleaned)
    return match.group(1).lower() if match else None


def _parse_package_json(content: str) -> Tuple[Set[str], Dict[str, Any]]:
    deps: Set[str] = set()
    meta: Dict[str, Any] = {}
    try:
        parsed = json.loads(content)
    except Exception:
        return deps, meta

    if not isinstance(parsed, dict):
        return deps, meta

    for section in ("dependencies", "devDependencies", "peerDependencies"):
        block = parsed.get(section)
        if isinstance(block, dict):
            deps.update(str(k).lower() for k in block.keys())

    if isinstance(parsed.get("main"), str):
        meta["main"] = parsed["main"]
    if isinstance(parsed.get("scripts"), dict):
        meta["scripts"] = parsed["scripts"]
    return deps, meta


def _parse_pyproject_or_toml_deps(content: str) -> Set[str]:
    deps: Set[str] = set()
    in_deps_section = False
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            section = line.lower()
            in_deps_section = any(
                key in section
                for key in ("dependencies", "[packages]", "[dev-packages]")
            )
            continue
        if in_deps_section:
            if "=" in line:
                key = line.split("=", 1)[0].strip().strip("\"'").lower()
                if key and key != "python":
                    deps.add(key)
            else:
                pkg = _strip_version_spec(line.strip("\"',[] "))
                if pkg:
                    deps.add(pkg)
        elif line.startswith('"') or line.startswith("'"):
            # Inside array like dependencies = [ "fastapi>=0.100", ... ]
            pkg = _strip_version_spec(line.strip("\"', "))
            if pkg:
                deps.add(pkg)
    return deps


def _parse_go_mod(content: str) -> Set[str]:
    deps: Set[str] = set()
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("//"):
            continue
        match = re.search(r"([A-Za-z0-9.\-_]+/[A-Za-z0-9.\-_/]+)\s+v\d+", stripped)
        if match:
            deps.add(match.group(1).lower())
    return deps


def _extract_imports(content: str, ext: str) -> Tuple[Set[str], Set[str]]:
    """
    Returns (external_or_module_imports, relative_import_targets) found in source content.
    """
    modules: Set[str] = set()
    rel_targets: Set[str] = set()

    if ext == ".py":
        for m in re.finditer(r"^\s*(?:from|import)\s+([A-Za-z0-9_.]+)", content, re.MULTILINE):
            mod = m.group(1)
            if mod.startswith("."):
                rel_targets.add(mod.lstrip(".").split(".")[0].lower())
            else:
                parts = mod.split(".")
                modules.add(parts[0].lower())
                if len(parts) > 1:
                    rel_targets.add(parts[0].lower())
                    rel_targets.add(parts[1].lower())
    elif ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"):
        patterns = [
            r"""require\s*\(\s*['"]([^'"]+)['"]\s*\)""",
            r"""import\s+(?:[\s\S]*?\s+from\s+)?['"]([^'"]+)['"]""",
        ]
        for pat in patterns:
            for m in re.finditer(pat, content):
                spec = m.group(1).strip()
                if spec.startswith("."):
                    for seg in spec.split("/"):
                        clean = re.sub(r"\.[A-Za-z0-9]+$", "", seg).lower()
                        if clean and clean not in (".", ".."):
                            rel_targets.add(clean)
                else:
                    pkg = spec.split("/")[0].lower()
                    if spec.startswith("@") and "/" in spec:
                        pkg = "/".join(spec.split("/")[:2]).lower()
                    modules.add(pkg)
    elif ext == ".go":
        for m in re.finditer(r'"([A-Za-z0-9.\-_/]+)"', content):
            modules.add(m.group(1).lower())
    elif ext == ".rs":
        for m in re.finditer(r"^\s*use\s+([A-Za-z0-9_]+)::", content, re.MULTILINE):
            modules.add(m.group(1).lower())

    return modules, rel_targets


def _dedupe_preserve_order(items: List[str], limit: int = 8) -> List[str]:
    seen: Set[str] = set()
    result: List[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
            if len(result) >= limit:
                break
    return result


def _record_tech_evidence(
    tech_map: Dict[str, Set[str]], tech_name: str, file_path: str
) -> None:
    if file_path:
        tech_map.setdefault(tech_name, set()).add(file_path)


def _collect_evidence_files(
    tech_map: Dict[str, Set[str]], extra_paths: Optional[List[str]] = None, limit: int = 8
) -> List[str]:
    collected: List[str] = list(extra_paths or [])
    for tech in sorted(tech_map.keys()):
        collected.extend(sorted(tech_map[tech]))
    return _dedupe_preserve_order(collected, limit=limit)


class ArchitectureAnalyzer:
    """
    Deterministic, evidence-driven architecture extractor.
    Inspects repository file paths, manifests, dependencies, and imports/requires
    to construct React Flow nodes and edges without inventing unsupported components.
    """

    FRONTEND_PACKAGES = {
        "react": "React",
        "next": "Next.js",
        "vue": "Vue.js",
        "nuxt": "Nuxt",
        "@angular/core": "Angular",
        "svelte": "Svelte",
        "solid-js": "SolidJS",
        "vite": "Vite",
        "swig": "Swig Templates",
        "ejs": "EJS Templates",
        "pug": "Pug Templates",
        "handlebars": "Handlebars",
        "hbs": "Handlebars",
        "bootstrap": "Bootstrap",
        "tailwindcss": "Tailwind CSS",
        "jinja2": "Jinja2 Templates",
    }

    BACKEND_PACKAGES = {
        "express": "Express.js",
        "fastify": "Fastify",
        "koa": "Koa",
        "@nestjs/core": "NestJS",
        "@hapi/hapi": "Hapi",
        "hapi": "Hapi",
        "fastapi": "FastAPI",
        "starlette": "Starlette",
        "flask": "Flask",
        "django": "Django",
        "tornado": "Tornado",
        "aiohttp": "aiohttp",
        "sanic": "Sanic",
        "github.com/gin-gonic/gin": "Gin",
        "github.com/labstack/echo": "Echo",
        "github.com/gofiber/fiber": "Fiber",
        "actix-web": "Actix Web",
        "axum": "Axum",
        "rocket": "Rocket",
    }

    DATABASE_PACKAGES = {
        "mongoose": "MongoDB (Mongoose)",
        "mongodb": "MongoDB",
        "pymongo": "MongoDB (PyMongo)",
        "motor": "MongoDB (Motor)",
        "pg": "PostgreSQL (node-postgres)",
        "asyncpg": "PostgreSQL (asyncpg)",
        "psycopg2": "PostgreSQL (psycopg2)",
        "psycopg2-binary": "PostgreSQL (psycopg2)",
        "psycopg": "PostgreSQL (psycopg)",
        "pgvector": "pgvector",
        "sqlalchemy": "SQLAlchemy ORM",
        "alembic": "Alembic Migrations",
        "prisma": "Prisma ORM",
        "@prisma/client": "Prisma Client",
        "typeorm": "TypeORM",
        "sequelize": "Sequelize ORM",
        "knex": "Knex.js Query Builder",
        "drizzle-orm": "Drizzle ORM",
        "mysql": "MySQL",
        "mysql2": "MySQL",
        "pymysql": "MySQL (PyMySQL)",
        "sqlite3": "SQLite",
        "aiosqlite": "SQLite (aiosqlite)",
        "better-sqlite3": "SQLite",
        "redis": "Redis",
        "ioredis": "Redis (ioredis)",
        "sqlx": "SQLx",
        "diesel": "Diesel ORM",
        "gorm.io/gorm": "GORM",
    }

    AI_PACKAGES = {
        "google-genai": "Google Gemini SDK",
        "google-generativeai": "Google Gemini SDK",
        "@google/genai": "Google Gemini SDK",
        "@google/generative-ai": "Google Gemini SDK",
        "openai": "OpenAI SDK",
        "anthropic": "Anthropic SDK",
        "groq": "Groq SDK",
        "groq-sdk": "Groq SDK",
        "langchain": "LangChain",
        "langchain-core": "LangChain",
        "@langchain/core": "LangChain",
        "llama-index": "LlamaIndex",
        "transformers": "Hugging Face Transformers",
        "torch": "PyTorch",
        "cohere": "Cohere SDK",
        "ollama": "Ollama",
    }

    EXTERNAL_PACKAGES = {
        "@octokit/rest": "GitHub REST API (Octokit)",
        "octokit": "GitHub REST API (Octokit)",
        "pygithub": "GitHub REST API (PyGithub)",
        "stripe": "Stripe API",
        "boto3": "AWS SDK (boto3)",
        "@aws-sdk/client-s3": "AWS SDK",
        "aws-sdk": "AWS SDK",
        "twilio": "Twilio API",
        "@sendgrid/mail": "SendGrid",
        "sendgrid": "SendGrid",
        "nodemailer": "SMTP / Nodemailer",
        "firebase-admin": "Firebase Admin SDK",
        "passport": "Passport Auth",
        "auth0": "Auth0",
        "axios": "HTTP Client (Axios)",
        "httpx": "HTTP Client (httpx)",
        "requests": "HTTP Client (Requests)",
        "node-fetch": "HTTP Client (node-fetch)",
    }

    ENTRYPOINT_NAMES = {
        "server.js",
        "server.ts",
        "app.js",
        "app.ts",
        "app.py",
        "main.py",
        "index.js",
        "index.ts",
        "manage.py",
        "main.go",
        "main.rs",
    }

    def analyze_repository(self, repo_dir: Path, repo_name: str) -> Dict[str, Any]:
        scanner = FileScannerService()
        scanned_files = scanner.scan_repository(repo_dir)

        records: List[Dict[str, Any]] = []
        for f in scanned_files:
            rel_path = f["file_path"]
            full_path: Path = f["full_path"]
            content = ""
            try:
                if full_path.exists() and full_path.stat().st_size <= MAX_ANALYZED_FILE_BYTES:
                    content = full_path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                content = ""
            records.append(
                {
                    "file_path": rel_path,
                    "language": f.get("language"),
                    "content": content,
                }
            )

        return self.analyze_indexed_files(records, repo_name=repo_name)

    def analyze_indexed_files(
        self, files: List[Dict[str, Any]], repo_name: str
    ) -> Dict[str, Any]:
        found_languages: Set[str] = set()
        declared_dep_files: Dict[str, Set[str]] = {}
        imported_pkgs: Set[str] = set()
        entrypoints: List[str] = []
        manifest_evidence: List[str] = []
        root_files: List[str] = []
        pkg_meta: Dict[str, Any] = {}

        frontend_techs: Dict[str, Set[str]] = {}
        backend_techs: Dict[str, Set[str]] = {}
        db_techs: Dict[str, Set[str]] = {}
        ai_techs: Dict[str, Set[str]] = {}
        external_techs: Dict[str, Set[str]] = {}

        module_files: Dict[str, List[str]] = {}
        module_languages: Dict[str, Set[str]] = {}
        module_rel_imports: Dict[str, Set[str]] = {}
        tsx_jsx_files: List[str] = []
        template_files: List[str] = []
        route_files: List[str] = []
        sql_files: List[str] = []
        docker_services: List[str] = []

        for f in files:
            rel_path = str(f.get("file_path", "")).replace("\\", "/")
            if not rel_path:
                continue
            content = f.get("content") or ""
            lang = f.get("language")
            if lang:
                found_languages.add(lang)

            lower_path = rel_path.lower()
            basename = Path(rel_path).name.lower()
            ext = Path(rel_path).suffix.lower()
            parts = [p for p in rel_path.split("/") if p]
            top_dir = parts[0] if len(parts) > 1 else None

            if len(parts) == 1:
                root_files.append(rel_path)

            if basename in self.ENTRYPOINT_NAMES or rel_path == pkg_meta.get("main"):
                entrypoints.append(rel_path)

            if top_dir and top_dir not in IGNORED_TOP_DIRS:
                module_files.setdefault(top_dir, []).append(rel_path)
                if lang:
                    module_languages.setdefault(top_dir, set()).add(lang)

            # Parse manifests
            if basename == "package.json":
                manifest_evidence.append(rel_path)
                deps, meta = _parse_package_json(content)
                for dep in deps:
                    declared_dep_files.setdefault(dep, set()).add(rel_path)
                pkg_meta.update(meta)
                if meta.get("main") and meta["main"] not in entrypoints:
                    entrypoints.append(meta["main"])
            elif basename == "requirements.txt" or (
                basename.startswith("requirements") and ext == ".txt"
            ):
                manifest_evidence.append(rel_path)
                for line in content.splitlines():
                    pkg = _strip_version_spec(line)
                    if pkg:
                        declared_dep_files.setdefault(pkg, set()).add(rel_path)
            elif basename in ("pyproject.toml", "pipfile", "cargo.toml"):
                manifest_evidence.append(rel_path)
                for dep in _parse_pyproject_or_toml_deps(content):
                    declared_dep_files.setdefault(dep, set()).add(rel_path)
            elif basename == "go.mod":
                manifest_evidence.append(rel_path)
                for dep in _parse_go_mod(content):
                    declared_dep_files.setdefault(dep, set()).add(rel_path)
            elif "compose" in basename and ext in (".yml", ".yaml"):
                manifest_evidence.append(rel_path)
                for svc_match in re.finditer(
                    r"^\s{2}([A-Za-z0-9_\-]+)\s*:", content, re.MULTILINE
                ):
                    svc = svc_match.group(1).lower()
                    docker_services.append(svc)
                    if "mongo" in svc:
                        _record_tech_evidence(db_techs, "MongoDB (Docker Compose)", rel_path)
                    elif "postgres" in svc:
                        _record_tech_evidence(db_techs, "PostgreSQL (Docker Compose)", rel_path)
                    elif "mysql" in svc:
                        _record_tech_evidence(db_techs, "MySQL (Docker Compose)", rel_path)
                    elif "redis" in svc:
                        _record_tech_evidence(db_techs, "Redis (Docker Compose)", rel_path)

            # Collect UI / route / DB file signals
            if ext in (".tsx", ".jsx", ".vue", ".svelte"):
                tsx_jsx_files.append(rel_path)
            if ext in (".html", ".ejs", ".pug", ".hbs", ".swig") or "/views/" in lower_path or lower_path.startswith("views/") or "/templates/" in lower_path or lower_path.startswith("templates/"):
                template_files.append(rel_path)
            if any(seg in lower_path for seg in ("/routes/", "/controllers/", "/endpoints/", "routes.js", "routes.py", "router.py")):
                route_files.append(rel_path)
            if ext == ".sql":
                sql_files.append(rel_path)

            # Extract imports / requires from code
            if content and ext in CODE_EXTENSIONS:
                pkgs, rels = _extract_imports(content, ext)
                imported_pkgs.update(pkgs)
                if top_dir:
                    module_rel_imports.setdefault(top_dir, set()).update(rels)

                # Direct framework & client hints inside source
                for pkg in pkgs:
                    if pkg in self.FRONTEND_PACKAGES:
                        _record_tech_evidence(frontend_techs, self.FRONTEND_PACKAGES[pkg], rel_path)
                    if pkg in self.BACKEND_PACKAGES:
                        _record_tech_evidence(backend_techs, self.BACKEND_PACKAGES[pkg], rel_path)
                    if pkg in self.DATABASE_PACKAGES:
                        _record_tech_evidence(db_techs, self.DATABASE_PACKAGES[pkg], rel_path)
                    if pkg in self.AI_PACKAGES:
                        _record_tech_evidence(ai_techs, self.AI_PACKAGES[pkg], rel_path)
                    if pkg in self.EXTERNAL_PACKAGES:
                        _record_tech_evidence(external_techs, self.EXTERNAL_PACKAGES[pkg], rel_path)

                if re.search(r"https://api\.github\.com", content, re.IGNORECASE):
                    _record_tech_evidence(external_techs, "GitHub REST API", rel_path)
                if re.search(r"http\.createServer\s*\(|createServer\s*\(", content):
                    _record_tech_evidence(backend_techs, "Node.js HTTP Server", rel_path)

        # Match declared manifest dependencies as evidence
        for dep, dep_paths in declared_dep_files.items():
            for dep_path in sorted(dep_paths):
                if dep in self.FRONTEND_PACKAGES:
                    _record_tech_evidence(frontend_techs, self.FRONTEND_PACKAGES[dep], dep_path)
                if dep in self.BACKEND_PACKAGES:
                    _record_tech_evidence(backend_techs, self.BACKEND_PACKAGES[dep], dep_path)
                if dep in self.DATABASE_PACKAGES:
                    _record_tech_evidence(db_techs, self.DATABASE_PACKAGES[dep], dep_path)
                if dep in self.AI_PACKAGES:
                    _record_tech_evidence(ai_techs, self.AI_PACKAGES[dep], dep_path)
                if dep in self.EXTERNAL_PACKAGES:
                    _record_tech_evidence(external_techs, self.EXTERNAL_PACKAGES[dep], dep_path)

        if not frontend_techs and tsx_jsx_files:
            _record_tech_evidence(frontend_techs, "JSX / Component UI", tsx_jsx_files[0])
        elif not frontend_techs and template_files:
            _record_tech_evidence(frontend_techs, "HTML / Template Views", template_files[0])

        if not backend_techs and route_files and (declared_dep_files or entrypoints):
            _record_tech_evidence(backend_techs, "Server Routes / Controllers", route_files[0])

        if not db_techs and sql_files:
            _record_tech_evidence(db_techs, "SQL Schema", sql_files[0])

        nodes: List[Dict[str, Any]] = []
        edges: List[Dict[str, Any]] = []

        # 1. Core Application Node (grounded strictly in observed files & stack)
        lang_summary = ", ".join(sorted(found_languages)[:4]) or "source files"
        runtime_summary_parts = list(dict.fromkeys(list(backend_techs.keys())[:2] + list(frontend_techs.keys())[:2]))
        runtime_note = (
            f" Detected stack: {', '.join(runtime_summary_parts)}."
            if runtime_summary_parts
            else ""
        )
        entry_note = f" Entrypoint: {entrypoints[0]}." if entrypoints else ""
        core_technologies = _dedupe_preserve_order(
            sorted(found_languages) + runtime_summary_parts,
            limit=8,
        )
        core_files = _dedupe_preserve_order(
            entrypoints + manifest_evidence + root_files,
            limit=8,
        )
        nodes.append({
            "id": "node-entry",
            "type": "customNode",
            "data": {
                "label": f"{repo_name} Core Application",
                "category": "core",
                "description": f"Repository architecture extracted from {len(files)} file(s) ({lang_summary}).{runtime_note}{entry_note}",
                "icon": "Layers",
                "technologies": core_technologies,
                "files": core_files,
            },
            "position": {"x": 350, "y": 50},
        })

        # 2. Frontend / UI Node (only when evidenced)
        if frontend_techs:
            tech_sorted = sorted(frontend_techs.keys())
            tech_list = ", ".join(tech_sorted[:4])
            ui_source_note = (
                f" Templates/UI files: {', '.join(template_files[:2] or tsx_jsx_files[:2])}."
                if (template_files or tsx_jsx_files)
                else ""
            )
            nodes.append({
                "id": "node-frontend",
                "type": "customNode",
                "data": {
                    "label": f"Frontend / UI ({tech_list})",
                    "category": "frontend",
                    "description": f"Evidenced UI layer powered by {tech_list}.{ui_source_note}",
                    "icon": "Layout",
                    "technologies": tech_sorted,
                    "files": _collect_evidence_files(
                        frontend_techs,
                        extra_paths=(tsx_jsx_files[:4] + template_files[:4]),
                    ),
                },
                "position": {"x": 100, "y": 210},
            })
            edges.append({
                "id": "edge-entry-frontend",
                "source": "node-entry",
                "target": "node-frontend",
                "label": "renders UI" if template_files and not tsx_jsx_files else "serves frontend",
            })

        # 3. Backend / Server Node (only when evidenced)
        if backend_techs:
            tech_sorted = sorted(backend_techs.keys())
            tech_list = ", ".join(tech_sorted[:4])
            route_note = f" Routes/handlers in {route_files[0]}." if route_files else ""
            nodes.append({
                "id": "node-backend",
                "type": "customNode",
                "data": {
                    "label": f"Backend / Server ({tech_list})",
                    "category": "backend",
                    "description": f"Evidenced server/API layer built with {tech_list}.{route_note}",
                    "icon": "Server",
                    "technologies": tech_sorted,
                    "files": _collect_evidence_files(
                        backend_techs,
                        extra_paths=(entrypoints[:2] + route_files[:4]),
                    ),
                },
                "position": {"x": 600, "y": 210},
            })
            edges.append({
                "id": "edge-entry-backend",
                "source": "node-entry",
                "target": "node-backend",
                "label": "runs server",
            })

            if frontend_techs:
                edges.append({
                    "id": "edge-backend-frontend",
                    "source": "node-backend" if template_files and not tsx_jsx_files else "node-frontend",
                    "target": "node-frontend" if template_files and not tsx_jsx_files else "node-backend",
                    "label": "server-rendered templates" if template_files and not tsx_jsx_files else "HTTP / API calls",
                })

        server_anchor = "node-backend" if backend_techs else "node-entry"

        # 4. Database / Data Store Node (only when evidenced)
        if db_techs:
            db_sorted = sorted(db_techs.keys())
            db_list = ", ".join(db_sorted[:4])
            nodes.append({
                "id": "node-db",
                "type": "customNode",
                "data": {
                    "label": f"Data Store ({db_list})",
                    "category": "database",
                    "description": f"Evidenced persistence layer using {db_list}.",
                    "icon": "Database",
                    "technologies": db_sorted,
                    "files": _collect_evidence_files(db_techs, extra_paths=sql_files[:4]),
                },
                "position": {"x": 600, "y": 380},
            })
            edges.append({
                "id": f"edge-{server_anchor}-db",
                "source": server_anchor,
                "target": "node-db",
                "label": db_list,
            })

        # 5. AI / ML Integration Node (only when evidenced)
        if ai_techs:
            ai_sorted = sorted(ai_techs.keys())
            ai_list = ", ".join(ai_sorted[:4])
            nodes.append({
                "id": "node-ai",
                "type": "customNode",
                "data": {
                    "label": f"AI / ML Integration ({ai_list})",
                    "category": "ai",
                    "description": f"Evidenced AI/LLM dependencies: {ai_list}.",
                    "icon": "Sparkles",
                    "technologies": ai_sorted,
                    "files": _collect_evidence_files(ai_techs),
                },
                "position": {"x": 350, "y": 380},
            })
            edges.append({
                "id": f"edge-{server_anchor}-ai",
                "source": server_anchor,
                "target": "node-ai",
                "label": ai_list,
            })

        # 6. External Integration Node (only when evidenced)
        if external_techs:
            ext_sorted = sorted(external_techs.keys())
            ext_list = ", ".join(ext_sorted[:4])
            nodes.append({
                "id": "node-external",
                "type": "customNode",
                "data": {
                    "label": f"External Services ({ext_list})",
                    "category": "external",
                    "description": f"Evidenced outbound clients/SDKs: {ext_list}.",
                    "icon": "Github" if any("GitHub" in t for t in external_techs) else "Layers",
                    "technologies": ext_sorted,
                    "files": _collect_evidence_files(external_techs),
                },
                "position": {"x": 850, "y": 210},
            })
            edges.append({
                "id": f"edge-{server_anchor}-external",
                "source": server_anchor,
                "target": "node-external",
                "label": ext_list,
            })

        # 7. Repository Directory Modules (prioritize code-containing top-level dirs)
        ranked_modules = sorted(
            module_files.items(),
            key=lambda kv: (-len(kv[1]), kv[0]),
        )
        selected_modules = [
            (mod, paths)
            for mod, paths in ranked_modules
            if any(p.lower().endswith(CODE_EXTENSIONS + (".html", ".ejs", ".swig", ".sql")) for p in paths)
        ][:6]

        x_start = 100
        y_offset = 530
        selected_mod_names = {mod.lower(): mod for mod, _ in selected_modules}
        for idx, (mod, paths) in enumerate(selected_modules):
            mod_id = f"node-mod-{mod}"
            sample_files = ", ".join(paths[:3])
            nodes.append({
                "id": mod_id,
                "type": "customNode",
                "data": {
                    "label": f"Module: {mod}/",
                    "category": "module",
                    "description": f"{len(paths)} file(s) under '{mod}/' (e.g. {sample_files}).",
                    "icon": "Folder",
                    "technologies": sorted(module_languages.get(mod, set())),
                    "files": _dedupe_preserve_order(paths, limit=8),
                },
                "position": {"x": x_start + (idx * 210), "y": y_offset},
            })
            edges.append({
                "id": f"edge-entry-{mod}",
                "source": "node-entry",
                "target": mod_id,
                "label": f"{len(paths)} files",
            })

        # Add verified module-to-module edges from relative imports/requires
        seen_mod_edges: Set[Tuple[str, str]] = set()
        for src_mod, _ in selected_modules:
            targets = module_rel_imports.get(src_mod, set())
            for target_key in sorted(targets):
                dst_mod = selected_mod_names.get(target_key)
                if dst_mod and dst_mod != src_mod and (src_mod, dst_mod) not in seen_mod_edges:
                    seen_mod_edges.add((src_mod, dst_mod))
                    edges.append({
                        "id": f"edge-mod-{src_mod}-{dst_mod}",
                        "source": f"node-mod-{src_mod}",
                        "target": f"node-mod-{dst_mod}",
                        "label": "imports / requires",
                    })

        return {
            "repository_name": repo_name,
            "total_nodes": len(nodes),
            "total_edges": len(edges),
            "nodes": nodes,
            "edges": edges,
        }
