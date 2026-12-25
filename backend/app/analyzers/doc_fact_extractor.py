import ast
import configparser
import hashlib
import io
import json
import posixpath
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None

from app.analyzers.architecture_analyzer import (
    ArchitectureAnalyzer,
    DOC_DIR_NAMES,
    IGNORED_TOP_DIRS,
    ORIGIN_DOCUMENTATION_EXAMPLES,
    ORIGIN_METADATA_NON_SOURCE,
    ORIGIN_PRODUCTION_SOURCE,
    ORIGIN_TESTS_FIXTURES,
    ORIGIN_TOOLING_SCRIPTS,
    TEST_DIR_NAMES,
    TOOLING_DIR_NAMES,
    classify_file_origin,
)

MAX_EVIDENCE_CHARS = 24000
MAX_FILE_EXCERPT_CHARS = 3500
MAX_SOURCES_RETURNED = 40

SENSITIVE_BASENAMES = {
    ".env",
    ".env.local",
    ".env.development",
    ".env.production",
    ".env.test",
    ".npmrc",
    ".pypirc",
    ".netrc",
    ".htpasswd",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "credentials.json",
    "service-account.json",
    "serviceaccount.json",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
}

SENSITIVE_EXTENSIONS = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".crt",
    ".cer",
    ".der",
)

LOCKFILE_BASENAMES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "uv.lock",
    "poetry.lock",
    "cargo.lock",
    "go.sum",
    "composer.lock",
    "gemfile.lock",
}

ENV_EXAMPLE_BASENAMES = {
    ".env.example",
    ".env.sample",
    ".env.template",
}

INSTALL_CMD_RE = re.compile(
    r"(?im)^(?:[$>]\s*)?(pip(?:3)?\s+install\b[^\n`]{1,120}|uv\s+(?:add|sync|pip\s+install)\b[^\n`]{1,120}|poetry\s+(?:add|install)\b[^\n`]{1,120}|npm\s+(?:install|ci|i)\b[^\n`]{1,120}|pnpm\s+(?:install|add)\b[^\n`]{1,120}|yarn\s+(?:add|install)\b[^\n`]{1,120}|cargo\s+(?:install|add)\b[^\n`]{1,120}|go\s+(?:install|get)\b[^\n`]{1,120})"
)

SECRET_VALUE_RE = re.compile(
    r"(?i)((?:api[_-]?key|secret|token|password|passwd|private[_-]?key|database_url|connection_string)\s*[:=]\s*['\"]?)([^\s'\",;]{8,})(['\"]?)"
)


def is_sensitive_or_excluded_path(raw_path: str) -> bool:
    """Returns True for secrets, keys, env files, lockfiles, and noisy generated artifacts."""
    norm = (raw_path or "").replace("\\", "/").strip().lstrip("./")
    if not norm:
        return True

    lower = norm.lower()
    parts = [p for p in lower.split("/") if p]
    base = posixpath.basename(lower)

    if any(part in IGNORED_TOP_DIRS for part in parts):
        return True
    if base in LOCKFILE_BASENAMES or base in SENSITIVE_BASENAMES:
        return True
    if base.startswith(".env.") and base not in ENV_EXAMPLE_BASENAMES:
        return True
    if lower.endswith(SENSITIVE_EXTENSIONS):
        return True
    if ("secret" in base or "credential" in base or "private_key" in base) and not any(
        d in TEST_DIR_NAMES for d in parts
    ):
        return True
    if lower.endswith((".min.js", ".min.css", ".map", ".pyc", ".pyo", ".so", ".dll", ".exe", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".pdf")):
        return True
    return False


def redact_sensitive_text(text: str) -> str:
    """Masks accidental credential literals in code/config excerpts."""
    if not text:
        return ""
    masked = re.sub(r"\bAKIA[0-9A-Z]{16}\b", "[REDACTED_AWS_KEY]", text)
    masked = re.sub(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b", "[REDACTED_GITHUB_TOKEN]", masked)
    masked = re.sub(r"\bsk-[A-Za-z0-9_-]{20,}\b", "[REDACTED_API_KEY]", masked)
    masked = re.sub(r"(?i)-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----", "[REDACTED_PRIVATE_KEY]", masked)
    masked = re.sub(
        r"(?i)\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^\s'\")]+",
        "[REDACTED_CONNECTION_URI]",
        masked,
    )
    return masked


def _md5_hex(text: str) -> str:
    return hashlib.md5((text or "").encode("utf-8", errors="ignore")).hexdigest()


def _find_text_line_span(content: str, pattern: str, max_span: int = 25) -> Optional[Tuple[int, int]]:
    """Finds the 1-indexed line span of a regex/section pattern in a manifest or doc file."""
    if not content:
        return None
    lines = content.splitlines()
    rx = re.compile(pattern)
    for idx, line in enumerate(lines, start=1):
        if rx.search(line):
            end = idx
            # Extend across TOML table or indented block cleanly
            if line.strip().startswith("["):
                for j in range(idx + 1, min(len(lines), idx + max_span) + 1):
                    nxt = lines[j - 1].strip()
                    if nxt.startswith("[") and not nxt.startswith("[["):
                        break
                    if nxt:
                        end = j
            elif '"' in line and ("{" in line or "[" in line):
                for j in range(idx + 1, min(len(lines), idx + max_span) + 1):
                    nxt = lines[j - 1].strip()
                    end = j
                    if nxt in {"}", "},", "]", "],"}:
                        break
            return idx, end
    return None


def compute_indexed_revision(file_records: List[Dict[str, Any]]) -> str:
    """
    Computes a deterministic content-aware fingerprint over indexed repository files and chunks
    so any content edit invalidates cached documentation even if file_path, size_bytes,
    total_lines, and chunk_count remain unchanged.
    """
    hasher = hashlib.sha256()
    for item in sorted(file_records, key=lambda r: r.get("file_path", "")):
        fp = item.get("file_path", "")
        size = item.get("size_bytes")
        total_lines = item.get("total_lines")
        content = item.get("content", "")
        chunk_hashes = item.get("chunk_hashes")

        if chunk_hashes is None and item.get("chunks"):
            chunk_hashes = [
                (
                    int(ch.get("start_line") or 0),
                    int(ch.get("end_line") or 0),
                    ch.get("content_hash") or _md5_hex(ch.get("content") or ""),
                )
                for ch in item["chunks"]
            ]

        if size is None:
            size = len(content.encode("utf-8", errors="ignore"))
        if total_lines is None:
            total_lines = len(content.splitlines()) if content else 0

        if chunk_hashes:
            chunk_sig = ",".join(f"{s}:{e}:{h}" for s, e, h in sorted(chunk_hashes))
        else:
            chunk_sig = _md5_hex(content)

        line_sig = f"{fp}|{size}|{total_lines}|{len(chunk_hashes or [])}|{chunk_sig}\n"
        hasher.update(line_sig.encode("utf-8", errors="ignore"))
    return hasher.hexdigest()[:24]


def _dedupe_str_list(items: List[str], limit: Optional[int] = None) -> List[str]:
    seen: Set[str] = set()
    out: List[str] = []
    for item in items:
        clean = (item or "").strip()
        if not clean or clean in seen:
            continue
        seen.add(clean)
        out.append(clean)
        if limit and len(out) >= limit:
            break
    return out


def _unparse_node(node: Optional[ast.AST]) -> str:
    if node is None:
        return ""
    try:
        # Collapse Annotated[T, Doc("...")] noise so framework signatures stay concise
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == "Annotated"
            and isinstance(node.slice, ast.Tuple)
            and node.slice.elts
        ):
            base_expr = re.sub(r"\s+", " ", ast.unparse(node.slice.elts[0])).strip()
            return base_expr[:72] + ("..." if len(base_expr) > 72 else "")
        text = re.sub(r"\s+", " ", ast.unparse(node)).strip()
        return text[:72] + ("..." if len(text) > 72 else "")
    except Exception:
        return ""


def _format_ast_signature(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> Tuple[str, Optional[str]]:
    """Builds concise parameter list signature and return annotation from Python AST."""
    args = fn.args
    parts: List[str] = []

    def _fmt_arg(arg: ast.arg, default: Optional[ast.AST] = None) -> str:
        text = arg.arg
        if arg.annotation is not None:
            text += f": {_unparse_node(arg.annotation)}"
        if default is not None:
            default_txt = _unparse_node(default)
            text += f" = {default_txt}"
        return text

    all_pos = list(args.posonlyargs) + list(args.args)
    pos_defaults_offset = len(all_pos) - len(args.defaults)

    for idx, arg in enumerate(all_pos):
        default = args.defaults[idx - pos_defaults_offset] if idx >= pos_defaults_offset else None
        parts.append(_fmt_arg(arg, default))
        if args.posonlyargs and idx == len(args.posonlyargs) - 1:
            parts.append("/")

    if args.vararg is not None:
        var_text = f"*{args.vararg.arg}"
        if args.vararg.annotation is not None:
            var_text += f": {_unparse_node(args.vararg.annotation)}"
        parts.append(var_text)
    elif args.kwonlyargs:
        parts.append("*")

    for kw_arg, kw_default in zip(args.kwonlyargs, args.kw_defaults):
        parts.append(_fmt_arg(kw_arg, kw_default))

    if args.kwarg is not None:
        kw_text = f"**{args.kwarg.arg}"
        if args.kwarg.annotation is not None:
            kw_text += f": {_unparse_node(args.kwarg.annotation)}"
        parts.append(kw_text)

    if len(parts) > 10:
        sig = f"({', '.join(parts[:8])}, ..., {parts[-1]})"
    else:
        sig = f"({', '.join(parts)})"
    if len(sig) > 220:
        sig = sig[:217] + "...)"
    ret = _unparse_node(fn.returns) or None
    return sig, ret


def _first_doc_line(node: ast.AST) -> Optional[str]:
    doc = ast.get_docstring(node, clean=True)
    if not doc:
        return None
    lines = [ln.strip() for ln in doc.splitlines() if ln.strip() and not ln.strip().startswith(">>>")]
    if not lines:
        return None
    summary = " ".join(lines[:2]).strip()
    return summary[:220]


@dataclass
class DocEvidenceBundle:
    repo_name: str
    repository_type: str
    entrypoint: str
    indexed_revision: str
    total_indexed_files: int
    analyzed_file_count: int
    incomplete_indexing: bool
    excluded_sensitive_files: List[str] = field(default_factory=list)
    facts: Dict[str, Any] = field(default_factory=dict)
    sections: List[Dict[str, str]] = field(default_factory=list)
    evidence_excerpts: List[Dict[str, Any]] = field(default_factory=list)
    sources: List[Dict[str, Any]] = field(default_factory=list)


class DocFactExtractor:
    """
    Deterministic evidence collector and fact extractor for RepoPilot Documentation Generator v2.
    Operates strictly on indexed RepositoryFile/CodeChunk data (or non-secret local clone fallback)
    without executing repository code.
    """

    def __init__(self) -> None:
        self.arch_analyzer = ArchitectureAnalyzer()

    def build_evidence_bundle(
        self,
        repo_name: str,
        files: List[Dict[str, Any]],
        indexed_revision: Optional[str] = None,
        total_indexed_files: Optional[int] = None,
        incomplete_indexing: bool = False,
    ) -> DocEvidenceBundle:
        safe_files: List[Dict[str, Any]] = []
        excluded_sensitive: List[str] = []

        for f in sorted(files, key=lambda item: (item["file_path"].count("/"), item["file_path"])):
            fp = (f.get("file_path") or "").replace("\\", "/").strip()
            if not fp:
                continue
            if is_sensitive_or_excluded_path(fp):
                excluded_sensitive.append(fp)
                continue
            raw_content = f.get("content") or ""
            clean_content = redact_sensitive_text(raw_content)
            safe_files.append({
                "file_path": fp,
                "language": f.get("language") or "Unknown",
                "content": clean_content,
                "total_lines": f.get("total_lines") or (len(clean_content.splitlines()) if clean_content else 1),
                "chunks": f.get("chunks") or [],
            })

        revision = indexed_revision or compute_indexed_revision(safe_files)

        # Reuse Architecture Explorer v4 deterministically for workspace/type/entrypoint/components
        arch_graph = self.arch_analyzer.analyze_indexed_files(
            files=[
                {
                    "file_path": item["file_path"],
                    "language": item["language"],
                    "content": item["content"],
                }
                for item in safe_files
            ],
            repo_name=repo_name,
        )

        repo_type = arch_graph.get("repository_type", "unknown") or "unknown"
        entrypoint = arch_graph.get("entrypoint") or "Not confidently identified"

        facts = self._extract_facts(
            repo_name=repo_name,
            files=safe_files,
            arch_graph=arch_graph,
            repo_type=repo_type,
            entrypoint=entrypoint,
        )
        facts["incomplete_indexing"] = incomplete_indexing
        facts["analyzed_file_count"] = len(safe_files)
        facts["total_indexed_files"] = total_indexed_files if total_indexed_files is not None else len(files)

        sections = self.build_section_plan(repo_type=repo_type, facts=facts)
        excerpts, sources = self._select_evidence_excerpts_and_sources(
            files=safe_files,
            facts=facts,
            arch_graph=arch_graph,
        )

        return DocEvidenceBundle(
            repo_name=repo_name,
            repository_type=repo_type,
            entrypoint=entrypoint,
            indexed_revision=revision,
            total_indexed_files=facts["total_indexed_files"],
            analyzed_file_count=len(safe_files),
            incomplete_indexing=incomplete_indexing,
            excluded_sensitive_files=sorted(excluded_sensitive)[:25],
            facts=facts,
            sections=sections,
            evidence_excerpts=excerpts,
            sources=sources,
        )

    def _extract_facts(
        self,
        repo_name: str,
        files: List[Dict[str, Any]],
        arch_graph: Dict[str, Any],
        repo_type: str,
        entrypoint: str,
    ) -> Dict[str, Any]:
        files_by_path: Dict[str, Dict[str, Any]] = {f["file_path"]: f for f in files}

        package_info: Dict[str, Any] = {}
        runtime_requirements: List[str] = []
        build_system: Dict[str, Any] = {}
        runtime_dependencies: List[str] = []
        optional_extras: Dict[str, List[str]] = {}
        dependency_groups: Dict[str, List[str]] = {}
        dev_dependencies: List[str] = []
        entry_scripts: Dict[str, str] = {}
        install_commands: List[str] = []
        test_commands: List[str] = []
        test_config: Dict[str, Any] = {}
        env_variables: List[str] = []
        deployment_files: List[str] = []
        contribution_files: List[str] = []
        doc_files: List[str] = []
        test_files: List[str] = []

        public_classes: List[Dict[str, Any]] = []
        public_functions: List[Dict[str, Any]] = []
        js_exports: List[Dict[str, Any]] = []
        api_routes: List[Dict[str, Any]] = []
        database_models: List[Dict[str, Any]] = []
        c_extensions: List[Dict[str, Any]] = []
        native_fallbacks: List[Dict[str, Any]] = []
        manifest_files: List[str] = []
        manifest_spans: List[Dict[str, Any]] = []

        for f in sorted(files, key=lambda item: (item["file_path"].count("/"), item["file_path"])):
            fp = f["file_path"]
            lower = fp.lower()
            base = posixpath.basename(lower)
            content = f["content"]
            origin = classify_file_origin(fp)
            parts = [p.lower() for p in fp.split("/") if p]

            if base in ENV_EXAMPLE_BASENAMES:
                for line in content.splitlines():
                    stripped = line.strip()
                    if stripped and not stripped.startswith("#") and "=" in stripped:
                        var_name = stripped.split("=", 1)[0].strip()
                        if re.match(r"^[A-Z][A-Z0-9_]+$", var_name):
                            env_variables.append(var_name)

            if base in {"dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml", "vercel.json", "netlify.toml", "procfile"}:
                deployment_files.append(fp)

            if base in {"contributing.md", "contributing.rst", ".pre-commit-config.yaml", ".editorconfig"}:
                contribution_files.append(fp)

            if base.startswith("readme") or any(p in DOC_DIR_NAMES for p in parts[:-1]) or lower.endswith((".md", ".rst")):
                doc_files.append(fp)
                if content:
                    for match in INSTALL_CMD_RE.findall(content):
                        cmd = " ".join(match.split()).strip()
                        if cmd and not any(tok in cmd for tok in ("<", "...")):
                            install_commands.append(cmd)

            if origin == ORIGIN_TESTS_FIXTURES:
                test_files.append(fp)

            # Parse pyproject.toml
            if base == "pyproject.toml" and content and tomllib is not None:
                manifest_files.append(fp)
                try:
                    py_data = tomllib.loads(content)
                except Exception:
                    py_data = {}
                project = py_data.get("project") if isinstance(py_data, dict) else {}
                if isinstance(project, dict):
                    if project.get("name"):
                        package_info.setdefault("name", str(project["name"]))
                    if project.get("version"):
                        package_info.setdefault("version", str(project["version"]))
                    if project.get("description"):
                        package_info.setdefault("description", str(project["description"]))
                    if project.get("license"):
                        lic = project["license"]
                        package_info["license"] = lic.get("text") if isinstance(lic, dict) else str(lic)
                    if project.get("requires-python"):
                        runtime_requirements.append(f"Python {project['requires-python']} ({fp})")
                        span = _find_text_line_span(content, r"^\s*requires-python\s*=")
                        if span:
                            manifest_spans.append({
                                "file_path": fp,
                                "start_line": span[0],
                                "end_line": span[1],
                                "symbol_name": "requires-python",
                                "snippet": f"requires-python = {project['requires-python']!r}",
                            })
                    for dep in project.get("dependencies") or []:
                        if isinstance(dep, str):
                            runtime_dependencies.append(dep)
                    opt_deps = project.get("optional-dependencies") or {}
                    if isinstance(opt_deps, dict):
                        for grp, items in opt_deps.items():
                            if isinstance(items, list):
                                optional_extras[str(grp)] = [str(x) for x in items if isinstance(x, str)]
                    scripts = project.get("scripts") or {}
                    if isinstance(scripts, dict):
                        for k, v in scripts.items():
                            entry_scripts[f"{k} (console_script)"] = str(v)

                # PEP 735 [dependency-groups]
                dep_groups = py_data.get("dependency-groups") if isinstance(py_data, dict) else None
                if isinstance(dep_groups, dict):
                    for grp, items in dep_groups.items():
                        if isinstance(items, list):
                            parsed_items: List[str] = []
                            for item in items:
                                if isinstance(item, str):
                                    parsed_items.append(item)
                                elif isinstance(item, dict) and "include-group" in item:
                                    parsed_items.append(f"[include-group: {item['include-group']}]")
                            dependency_groups[str(grp)] = parsed_items
                    span = _find_text_line_span(content, r"^\s*\[dependency-groups\]")
                    if span:
                        manifest_spans.append({
                            "file_path": fp,
                            "start_line": span[0],
                            "end_line": span[1],
                            "symbol_name": "[dependency-groups]",
                            "snippet": ", ".join(list(dependency_groups.keys())[:6]),
                        })

                bs = py_data.get("build-system") if isinstance(py_data, dict) else None
                if isinstance(bs, dict):
                    build_system = {
                        "requires": [str(x) for x in bs.get("requires", []) if isinstance(x, str)],
                        "build_backend": bs.get("build-backend"),
                        "file": fp,
                    }

                tool = py_data.get("tool") if isinstance(py_data, dict) else {}
                if isinstance(tool, dict):
                    pytest_ini = tool.get("pytest", {}).get("ini_options") if isinstance(tool.get("pytest"), dict) else None
                    if isinstance(pytest_ini, dict):
                        test_config["pytest_ini_options"] = {
                            "file": fp,
                            "testpaths": pytest_ini.get("testpaths"),
                        }
                    tox_cfg = tool.get("tox")
                    if isinstance(tox_cfg, dict):
                        env_run_base = tox_cfg.get("env_run_base")
                        if isinstance(env_run_base, dict) and isinstance(env_run_base.get("commands"), list):
                            for cmd_row in env_run_base["commands"]:
                                if isinstance(cmd_row, list):
                                    str_parts = [str(p) for p in cmd_row if isinstance(p, str)]
                                    if str_parts:
                                        test_commands.append(f"{' '.join(str_parts)} ({fp} [tool.tox])")
                    if "ruff" in tool:
                        contribution_files.append(f"{fp} [tool.ruff]")
                    if "mypy" in tool:
                        contribution_files.append(f"{fp} [tool.mypy]")
                    poetry = tool.get("poetry")
                    if isinstance(poetry, dict):
                        deps = poetry.get("dependencies") or {}
                        if isinstance(deps, dict):
                            for dep_name, ver in deps.items():
                                if dep_name.lower() == "python":
                                    runtime_requirements.append(f"Python {ver} ({fp})")
                                else:
                                    runtime_dependencies.append(f"{dep_name} ({ver})" if isinstance(ver, str) else dep_name)
                        poetry_groups = poetry.get("group") or {}
                        if isinstance(poetry_groups, dict):
                            for gname, gdata in poetry_groups.items():
                                if isinstance(gdata, dict) and isinstance(gdata.get("dependencies"), dict):
                                    dependency_groups[str(gname)] = list(gdata["dependencies"].keys())

            # Parse root / package package.json
            elif base == "package.json" and content:
                manifest_files.append(fp)
                try:
                    pkg = json.loads(content)
                except Exception:
                    pkg = {}
                if isinstance(pkg, dict):
                    is_root = "/" not in fp
                    if is_root:
                        if pkg.get("name"):
                            package_info.setdefault("name", str(pkg["name"]))
                        if pkg.get("version"):
                            package_info.setdefault("version", str(pkg["version"]))
                        if pkg.get("description"):
                            package_info.setdefault("description", str(pkg["description"]))
                        if pkg.get("license"):
                            package_info.setdefault("license", str(pkg["license"]))
                        if pkg.get("packageManager"):
                            runtime_requirements.append(f"Package manager: {pkg['packageManager']} ({fp})")
                        engines = pkg.get("engines") or {}
                        if isinstance(engines, dict):
                            for eng_name, eng_ver in engines.items():
                                runtime_requirements.append(f"{eng_name} {eng_ver} ({fp})")
                    scope_prefix = "" if is_root else f"[{posixpath.dirname(fp)}] "
                    for dep_name, dep_ver in (pkg.get("dependencies") or {}).items():
                        runtime_dependencies.append(f"{scope_prefix}{dep_name} ({dep_ver})")
                    if pkg.get("dependencies"):
                        span = _find_text_line_span(content, r'"dependencies"\s*:')
                        if span:
                            manifest_spans.append({
                                "file_path": fp,
                                "start_line": span[0],
                                "end_line": span[1],
                                "symbol_name": "dependencies",
                                "snippet": ", ".join(list(pkg["dependencies"].keys())[:5]),
                            })
                    for dep_name, dep_ver in (pkg.get("devDependencies") or {}).items():
                        dev_dependencies.append(f"{scope_prefix}{dep_name} ({dep_ver})")
                    opt_js = pkg.get("optionalDependencies") or pkg.get("peerDependencies") or {}
                    if opt_js:
                        optional_extras.setdefault(
                            f"{posixpath.dirname(fp) or 'root'}:peer/optional", []
                        ).extend([f"{k} ({v})" for k, v in opt_js.items()])
                    scripts = pkg.get("scripts") or {}
                    if isinstance(scripts, dict):
                        for script_name, script_cmd in scripts.items():
                            entry_scripts[f"{scope_prefix}{script_name}"] = str(script_cmd)
                            if "test" in script_name.lower() or "pytest" in str(script_cmd).lower() or "vitest" in str(script_cmd).lower() or "jest" in str(script_cmd).lower():
                                test_commands.append(f"npm run {script_name} -> `{script_cmd}` ({fp})")

            # Parse requirements*.txt
            elif base.startswith("requirements") and lower.endswith(".txt") and content:
                manifest_files.append(fp)
                target_list = dev_dependencies if any(tok in base for tok in ("dev", "test", "lint", "doc")) else runtime_dependencies
                for line in content.splitlines():
                    clean = line.strip()
                    if clean and not clean.startswith(("#", "-r", "--")):
                        target_list.append(clean)

            # Parse setup.cfg safely via configparser
            elif base == "setup.cfg" and content:
                manifest_files.append(fp)
                parser = configparser.ConfigParser()
                try:
                    parser.read_string(content)
                    if parser.has_option("options", "python_requires"):
                        runtime_requirements.append(f"Python {parser.get('options', 'python_requires')} ({fp})")
                    if parser.has_option("options", "install_requires"):
                        for ln in parser.get("options", "install_requires").splitlines():
                            if ln.strip():
                                runtime_dependencies.append(ln.strip())
                except Exception:
                    pass

            # Parse setup.py safely via AST (never execute!)
            elif base == "setup.py" and content:
                manifest_files.append(fp)
                self._extract_setup_py_ast(
                    fp=fp,
                    content=content,
                    runtime_requirements=runtime_requirements,
                    runtime_dependencies=runtime_dependencies,
                    c_extensions=c_extensions,
                )

            # Parse go.mod
            elif base == "go.mod" and content:
                manifest_files.append(fp)
                for line in content.splitlines():
                    stripped = line.strip()
                    if stripped.startswith("module "):
                        package_info.setdefault("name", stripped.split(None, 1)[1].strip())
                    elif re.match(r"^go\s+\d+\.\d+", stripped):
                        runtime_requirements.append(f"Go {stripped.split()[1]} ({fp})")

            # Parse Cargo.toml
            elif base == "cargo.toml" and content and tomllib is not None:
                manifest_files.append(fp)
                try:
                    cargo = tomllib.loads(content)
                    pkg = cargo.get("package") or {}
                    if pkg.get("name"):
                        package_info.setdefault("name", str(pkg["name"]))
                    if pkg.get("edition"):
                        runtime_requirements.append(f"Rust edition {pkg['edition']} ({fp})")
                    if pkg.get("rust-version"):
                        runtime_requirements.append(f"Rust {pkg['rust-version']} ({fp})")
                    for dep in (cargo.get("dependencies") or {}).keys():
                        runtime_dependencies.append(str(dep))
                except Exception:
                    pass

            # Parse .readthedocs.yaml / Dockerfile / env usage
            elif base == ".readthedocs.yaml" and content:
                m = re.search(r"python:\s*['\"]?([0-9.]+)['\"]?", content)
                if m:
                    runtime_requirements.append(f"Docs build Python {m.group(1)} ({fp})")
            elif base == "dockerfile" and content:
                for line in content.splitlines():
                    if line.strip().upper().startswith("FROM "):
                        runtime_requirements.append(f"Docker base: `{line.strip()[5:].strip()}` ({fp})")

            # Parse C source files referenced by extensions or present in production source
            elif lower.endswith((".c", ".h")) and origin == "production_source" and content:
                self._extract_c_source_facts(fp=fp, content=content, c_extensions=c_extensions)

            # Extract API / routes / DB models / env vars ONLY from production code (never tests or docs_src)
            if origin == "production_source" and content:
                if lower.endswith(".py"):
                    self._extract_python_ast_facts(
                        fp=fp,
                        content=content,
                        public_classes=public_classes,
                        public_functions=public_functions,
                        api_routes=api_routes,
                        database_models=database_models,
                        native_fallbacks=native_fallbacks,
                    )
                elif lower.endswith((".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")):
                    self._extract_js_ts_facts(
                        fp=fp,
                        content=content,
                        js_exports=js_exports,
                        api_routes=api_routes,
                        database_models=database_models,
                    )
                for env_match in re.findall(r"(?:process\.env\.|os\.environ(?:\.get)?\[?['\"]|os\.getenv\(\s*['\"])([A-Z][A-Z0-9_]{2,})", content):
                    env_variables.append(env_match)

        # Infer technologies from Architecture Explorer v4 nodes
        arch_nodes = arch_graph.get("nodes") or []
        arch_edges = arch_graph.get("edges") or []
        technologies: List[str] = []
        workspace_packages: List[Dict[str, Any]] = []
        components_summary: List[Dict[str, Any]] = []

        for node in arch_nodes:
            data = node.get("data") or {}
            techs = [str(t) for t in (data.get("technologies") or []) if t]
            technologies.extend(techs)
            comp = {
                "id": node.get("id"),
                "label": data.get("label"),
                "category": data.get("category"),
                "description": data.get("description"),
                "technologies": techs,
                "files": (data.get("files") or [])[:8],
                "confidence": data.get("confidence"),
                "provenance": data.get("provenance"),
            }
            components_summary.append(comp)
            if data.get("category") == "workspace" or data.get("package_path"):
                workspace_packages.append({
                    "name": data.get("package_name") or data.get("label"),
                    "path": data.get("package_path"),
                    "technologies": techs,
                    "entrypoint": data.get("entrypoint"),
                    "dependencies": data.get("dependencies") or [],
                    "dev_dependencies": data.get("dev_dependencies") or [],
                    "files": (data.get("files") or [])[:8],
                })

        inter_package_edges = [
            {
                "source": e.get("source"),
                "target": e.get("target"),
                "label": e.get("label"),
                "relationship_type": e.get("relationship_type"),
            }
            for e in arch_edges
        ]

        # Extract documented pytest config even if no pyproject pytest section
        if not test_commands and test_files and any(f["file_path"].lower().endswith(".py") for f in files):
            if "pytest" in " ".join(runtime_dependencies + dev_dependencies + [x for grp in dependency_groups.values() for x in grp]).lower():
                test_commands.append("pytest configured in repository dependencies/test suite (exact invocation from tox/CI may vary)")

        return {
            "repository_name": repo_name,
            "repository_type": repo_type,
            "entrypoint": entrypoint,
            "package": package_info,
            "runtime_requirements": _dedupe_str_list(runtime_requirements, limit=15),
            "build_system": build_system,
            "runtime_dependencies": _dedupe_str_list(runtime_dependencies, limit=40),
            "optional_extras": {k: _dedupe_str_list(v, limit=20) for k, v in optional_extras.items()},
            "dependency_groups": {k: _dedupe_str_list(v, limit=20) for k, v in dependency_groups.items()},
            "dev_dependencies": _dedupe_str_list(dev_dependencies, limit=40),
            "entry_scripts": dict(list(entry_scripts.items())[:25]),
            "install_commands": _dedupe_str_list(install_commands, limit=12),
            "install_commands_documented": bool(install_commands),
            "test_commands": _dedupe_str_list(test_commands, limit=12),
            "test_config": test_config,
            "test_file_count": len(test_files),
            "test_files_sample": sorted(test_files)[:12],
            "technologies": _dedupe_str_list(technologies, limit=30),
            "manifest_files": _dedupe_str_list(manifest_files, limit=20),
            "deployment_files": _dedupe_str_list(deployment_files, limit=12),
            "contribution_files": _dedupe_str_list(contribution_files, limit=12),
            "doc_files": _dedupe_str_list(doc_files, limit=15),
            "env_variables": _dedupe_str_list(env_variables, limit=25),
            "public_classes": public_classes[:25],
            "public_functions": public_functions[:35],
            "js_exports": js_exports[:35],
            "api_routes": api_routes[:40],
            "database_models": database_models[:25],
            "c_extensions": c_extensions[:10],
            "native_fallbacks": native_fallbacks[:10],
            "workspace_packages": workspace_packages[:20],
            "inter_package_edges": inter_package_edges[:40],
            "architecture_components": components_summary[:20],
            "manifest_spans": manifest_spans[:15],
        }

    def _extract_setup_py_ast(
        self,
        fp: str,
        content: str,
        runtime_requirements: List[str],
        runtime_dependencies: List[str],
        c_extensions: List[Dict[str, Any]],
    ) -> None:
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return

        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "Extension" and len(node.args) >= 2:
                    ext_name = ast.literal_eval(node.args[0]) if isinstance(node.args[0], ast.Constant) else None
                    sources: List[str] = []
                    if isinstance(node.args[1], (ast.List, ast.Tuple)):
                        sources = [
                            elt.value
                            for elt in node.args[1].elts
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                        ]
                    if ext_name or sources:
                        c_extensions.append({
                            "kind": "setuptools_extension",
                            "extension_name": ext_name,
                            "sources": sources,
                            "defined_in": fp,
                            "start_line": node.lineno,
                            "end_line": getattr(node, "end_lineno", node.lineno),
                        })
                elif node.func.id == "setup":
                    for kw in node.keywords:
                        if kw.arg == "python_requires" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                            runtime_requirements.append(f"Python {kw.value.value} ({fp})")
                        elif kw.arg == "install_requires" and isinstance(kw.value, (ast.List, ast.Tuple)):
                            for elt in kw.value.elts:
                                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                    runtime_dependencies.append(elt.value)

    def _extract_c_source_facts(
        self,
        fp: str,
        content: str,
        c_extensions: List[Dict[str, Any]],
    ) -> None:
        lines = content.splitlines()
        macros = re.findall(r"^\s*#define\s+([A-Z_][A-Z0-9_]*)", content, re.MULTILINE)
        funcs = re.findall(r"^(?:static\s+)?(?:PyObject\s*\*|PyMODINIT_FUNC|int|Py_ssize_t)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", content, re.MULTILINE)
        c_extensions.append({
            "kind": "c_source",
            "file_path": fp,
            "total_lines": len(lines),
            "macros": _dedupe_str_list(macros, limit=12),
            "functions": _dedupe_str_list(funcs, limit=15),
        })

    def _extract_python_ast_facts(
        self,
        fp: str,
        content: str,
        public_classes: List[Dict[str, Any]],
        public_functions: List[Dict[str, Any]],
        api_routes: List[Dict[str, Any]],
        database_models: List[Dict[str, Any]],
        native_fallbacks: List[Dict[str, Any]],
    ) -> None:
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return

        exported_all: Optional[Set[str]] = None
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id == "__all__" and isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
                        exported_all = {
                            elt.value
                            for elt in node.value.elts
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                        }

            # Detect native vs C-speedup ImportError fallback blocks
            elif isinstance(node, ast.Try):
                try_imports: List[str] = []
                except_imports: List[str] = []
                for stmt in node.body:
                    if isinstance(stmt, ast.ImportFrom) and stmt.module:
                        try_imports.append(f".{stmt.module}" if stmt.level else stmt.module)
                for handler in node.handlers:
                    for stmt in handler.body:
                        if isinstance(stmt, ast.ImportFrom) and stmt.module:
                            except_imports.append(f".{stmt.module}" if stmt.level else stmt.module)
                if try_imports and except_imports:
                    native_fallbacks.append({
                        "file_path": fp,
                        "primary_import": try_imports,
                        "fallback_import": except_imports,
                        "start_line": node.lineno,
                        "end_line": getattr(node, "end_lineno", node.lineno),
                    })

            elif isinstance(node, ast.ClassDef):
                bases = [_unparse_node(b) for b in node.bases if _unparse_node(b)]
                is_sqlalchemy = any(b in {"Base", "DeclarativeBase", "SQLModel", "Model"} or "Base" in b for b in bases)
                has_tablename = any(
                    isinstance(stmt, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == "__tablename__" for t in stmt.targets)
                    for stmt in node.body
                )
                if is_sqlalchemy or has_tablename:
                    cols: List[str] = []
                    for stmt in node.body:
                        if isinstance(stmt, ast.Assign):
                            for t in stmt.targets:
                                if isinstance(t, ast.Name) and t.id != "__tablename__":
                                    cols.append(t.id)
                        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                            cols.append(stmt.target.id)
                    database_models.append({
                        "name": node.name,
                        "framework": "SQLAlchemy / SQLModel",
                        "fields": cols[:15],
                        "file_path": fp,
                        "start_line": node.lineno,
                        "end_line": getattr(node, "end_lineno", node.lineno),
                    })

                if node.name.startswith("_"):
                    continue
                if exported_all is not None and node.name not in exported_all:
                    continue

                methods: List[Dict[str, Any]] = []
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        is_special = item.name in {"__init__", "__html__", "__html_format__"}
                        if item.name.startswith("_") and not is_special:
                            continue
                        decs = [_unparse_node(d) for d in item.decorator_list]
                        if any(d == "classmethod" or d.endswith(".classmethod") for d in decs):
                            mtype = "classmethod"
                        elif any(d == "staticmethod" or d.endswith(".staticmethod") for d in decs):
                            mtype = "staticmethod"
                        elif any(d == "property" or d.endswith(".property") for d in decs):
                            mtype = "property"
                        else:
                            mtype = "instance_method"
                        sig, ret = _format_ast_signature(item)
                        methods.append({
                            "name": item.name,
                            "kind": "method",
                            "method_type": mtype,
                            "signature": f"{item.name}{sig}",
                            "return_type": ret,
                            "docstring": _first_doc_line(item),
                            "file_path": fp,
                            "start_line": item.lineno,
                            "end_line": getattr(item, "end_lineno", item.lineno),
                        })

                public_classes.append({
                    "name": node.name,
                    "bases": bases,
                    "docstring": _first_doc_line(node),
                    "methods": methods[:30],
                    "file_path": fp,
                    "start_line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno),
                })

            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # Route decorators
                for dec in node.decorator_list:
                    dec_str = _unparse_node(dec)
                    m_route = re.search(
                        r"^(?:app|router|[a-zA-Z_]+_router|bp|blueprint)\.(get|post|put|patch|delete|options|head|route|api_route)\(\s*['\"]([^'\"]+)['\"]",
                        dec_str,
                        re.IGNORECASE,
                    )
                    if m_route:
                        api_routes.append({
                            "method": m_route.group(1).upper(),
                            "path": m_route.group(2),
                            "handler": node.name,
                            "file_path": fp,
                            "start_line": node.lineno,
                            "end_line": getattr(node, "end_lineno", node.lineno),
                        })

                if node.name.startswith("_"):
                    continue
                if exported_all is not None and node.name not in exported_all:
                    continue
                sig, ret = _format_ast_signature(node)
                public_functions.append({
                    "name": node.name,
                    "kind": "function",
                    "is_async": isinstance(node, ast.AsyncFunctionDef),
                    "signature": f"{node.name}{sig}",
                    "return_type": ret,
                    "docstring": _first_doc_line(node),
                    "file_path": fp,
                    "start_line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno),
                })

    def _extract_js_ts_facts(
        self,
        fp: str,
        content: str,
        js_exports: List[Dict[str, Any]],
        api_routes: List[Dict[str, Any]],
        database_models: List[Dict[str, Any]],
    ) -> None:
        lines = content.splitlines()
        in_block_comment = False

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if in_block_comment:
                if "*/" in stripped:
                    in_block_comment = False
                continue
            if stripped.startswith("/*"):
                if "*/" not in stripped:
                    in_block_comment = True
                continue
            if not stripped or stripped.startswith("//"):
                continue

            # Express / Fastify / Hono style routes
            m_route = re.search(
                r"\b(?:app|router|server)\.(get|post|put|patch|delete|use)\(\s*['\"`]([^'\"`]+)['\"`]",
                stripped,
                re.IGNORECASE,
            )
            if m_route:
                method = m_route.group(1).upper()
                route_path = m_route.group(2)
                if method != "USE" or route_path.startswith("/"):
                    api_routes.append({
                        "method": method,
                        "path": route_path,
                        "file_path": fp,
                        "start_line": idx,
                        "end_line": idx,
                    })

            # Mongoose / Sequelize / Prisma patterns
            m_mongoose = re.search(r"mongoose\.model\s*\(\s*['\"]([^'\"]+)['\"]", stripped)
            if m_mongoose:
                database_models.append({
                    "name": m_mongoose.group(1),
                    "framework": "Mongoose",
                    "file_path": fp,
                    "start_line": idx,
                    "end_line": idx,
                })
            elif re.search(r"\bnew\s+(?:mongoose\.)?Schema\s*\(", stripped):
                database_models.append({
                    "name": posixpath.basename(fp).rsplit(".", 1)[0],
                    "framework": "Mongoose Schema",
                    "file_path": fp,
                    "start_line": idx,
                    "end_line": idx,
                })

            # tRPC procedures
            m_trpc = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*:\s*[^,\n]*\.(query|mutation)\s*\(", stripped)
            if m_trpc:
                api_routes.append({
                    "method": f"tRPC {m_trpc.group(2)}",
                    "path": m_trpc.group(1),
                    "file_path": fp,
                    "start_line": idx,
                    "end_line": idx,
                })

            # Exports
            m_exp_fn = re.match(r"export\s+(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)", stripped)
            if m_exp_fn:
                js_exports.append({
                    "name": m_exp_fn.group(1),
                    "kind": "function",
                    "signature": f"{m_exp_fn.group(1)}({m_exp_fn.group(2).strip()})",
                    "file_path": fp,
                    "start_line": idx,
                    "end_line": idx,
                })
                continue

            m_exp_cls = re.match(r"export\s+(?:default\s+)?class\s+([A-Za-z_][A-Za-z0-9_]*)", stripped)
            if m_exp_cls:
                js_exports.append({
                    "name": m_exp_cls.group(1),
                    "kind": "class",
                    "signature": m_exp_cls.group(1),
                    "file_path": fp,
                    "start_line": idx,
                    "end_line": idx,
                })
                continue

            m_exp_const = re.match(r"export\s+const\s+([A-Za-z_][A-Za-z0-9_]*)\b", stripped)
            if m_exp_const:
                js_exports.append({
                    "name": m_exp_const.group(1),
                    "kind": "export",
                    "signature": m_exp_const.group(1),
                    "file_path": fp,
                    "start_line": idx,
                    "end_line": idx,
                })

        # Next.js App Router API routes
        if fp.replace("\\", "/").endswith("/route.ts") or fp.replace("\\", "/").endswith("/route.js"):
            for m_verb in re.finditer(r"export\s+(?:async\s+)?function\s+(GET|POST|PUT|PATCH|DELETE)\b", content):
                api_routes.append({
                    "method": m_verb.group(1),
                    "path": "/" + posixpath.dirname(fp),
                    "file_path": fp,
                    "start_line": 1,
                    "end_line": min(len(lines), 40),
                })

    def build_section_plan(self, repo_type: str, facts: Dict[str, Any]) -> List[Dict[str, str]]:
        """Builds an adaptive section blueprint omitting sections without supporting repository evidence."""
        has_python_api = bool(facts.get("public_classes") or facts.get("public_functions"))
        has_js_exports = bool(facts.get("js_exports"))
        has_routes = bool(facts.get("api_routes"))
        has_db = bool(facts.get("database_models")) or any(
            t for t in facts.get("technologies", [])
            if any(k in t.lower() for k in ("mongo", "postgres", "sqlite", "mysql", "redis", "prisma", "sqlalchemy", "mongoose"))
        )
        has_tests = bool(facts.get("test_commands") or facts.get("test_file_count", 0) > 0)
        has_deploy = bool(facts.get("deployment_files"))
        has_contrib = bool(facts.get("contribution_files"))
        has_docs = bool(facts.get("doc_files"))
        has_groups_or_extras = bool(facts.get("optional_extras") or facts.get("dependency_groups") or facts.get("dev_dependencies"))
        components = facts.get("architecture_components") or []

        if repo_type == "monorepo":
            sections = [
                {"id": "overview", "title": "Overview"},
                {"id": "workspace-structure", "title": "Workspace Structure"},
                {"id": "workspace-packages", "title": "Workspace Packages"},
            ]
            if facts.get("inter_package_edges"):
                sections.append({"id": "inter-package-dependencies", "title": "Inter-Package Dependencies"})
            sections.append({"id": "setup-and-testing", "title": "Package Setup & Testing"})
            if has_deploy or has_contrib:
                sections.append({"id": "configuration-and-tooling", "title": "Configuration & Tooling"})
            return sections

        if repo_type in {"library", "cli"}:
            sections = [
                {"id": "overview", "title": "Overview"},
                {"id": "installation", "title": "Installation & Requirements"},
            ]
            if has_python_api or has_js_exports:
                sections.append({"id": "public-api-reference", "title": "Public API Reference"})
            if has_docs or has_python_api or has_js_exports:
                sections.append({"id": "usage-examples", "title": "Usage Examples"})
            if components or facts.get("c_extensions") or facts.get("native_fallbacks") or facts.get("entrypoint") != "Not confidently identified":
                sections.append({"id": "internal-architecture", "title": "Internal Architecture"})
            if has_groups_or_extras or facts.get("runtime_dependencies"):
                sections.append({"id": "dependencies-and-groups", "title": "Dependencies & Optional Groups"})
            if has_tests:
                sections.append({"id": "testing", "title": "Testing"})
            if has_contrib:
                sections.append({"id": "contribution-guide", "title": "Contribution Guide"})
            return sections

        if repo_type == "application":
            sections = [
                {"id": "overview", "title": "Overview"},
                {"id": "architecture", "title": "Architecture"},
                {"id": "setup-and-configuration", "title": "Setup & Configuration"},
            ]
            if has_routes:
                sections.append({"id": "api-routes", "title": "API Routes"})
            if has_db:
                sections.append({"id": "database-models", "title": "Database Models"})
            if len(components) >= 2 or has_routes or has_js_exports:
                sections.append({"id": "request-and-data-flow", "title": "Request & Data Flow"})
            if has_tests:
                sections.append({"id": "testing", "title": "Testing"})
            if has_deploy:
                sections.append({"id": "deployment", "title": "Deployment"})
            return sections

        # Fallback for minimal / unknown repositories
        sections = [{"id": "overview", "title": "Overview"}]
        if facts.get("manifest_files") or facts.get("runtime_requirements") or facts.get("entry_scripts"):
            sections.append({"id": "setup-and-configuration", "title": "Setup & Dependencies"})
        if has_python_api or has_js_exports or has_routes:
            sections.append({"id": "code-reference", "title": "Code Reference"})
        if components:
            sections.append({"id": "project-structure", "title": "Project Structure"})
        if has_tests:
            sections.append({"id": "testing", "title": "Testing"})
        return sections

    def _file_priority_score(self, file_obj: Dict[str, Any], facts: Dict[str, Any]) -> Tuple[int, int, str]:
        fp = file_obj["file_path"]
        lower = fp.lower()
        base = posixpath.basename(lower)
        origin = classify_file_origin(fp)

        score = 10
        if base in {"readme.md", "readme.rst", "readme.txt"}:
            score = 100
        elif base in {"pyproject.toml", "package.json", "go.mod", "cargo.toml", "pnpm-workspace.yaml"}:
            score = 96
        elif facts.get("entrypoint") and fp == facts["entrypoint"]:
            score = 94
        elif base in {"setup.py", "setup.cfg", "contributing.md"}:
            score = 88
        elif base.startswith("bench"):
            score = 25
        elif origin == ORIGIN_PRODUCTION_SOURCE:
            score = 82
            if base in {"__init__.py", "main.py", "app.py", "index.ts", "index.js", "server.js", "server.ts"}:
                score += 8
            if lower.endswith((".c", ".h", ".pyi")):
                score += 4
            if any(k in lower for k in ("route", "api", "model", "schema", "router")):
                score += 5
        elif base in {"dockerfile", "docker-compose.yml", "docker-compose.yaml", ".pre-commit-config.yaml", ".readthedocs.yaml"}:
            score = 70
        elif origin == ORIGIN_TESTS_FIXTURES:
            score = 45 if "test_" in base or ".test." in base or "conftest" in base else 35
        elif origin in {ORIGIN_DOCUMENTATION_EXAMPLES, ORIGIN_TOOLING_SCRIPTS}:
            score = 30
        elif origin == ORIGIN_METADATA_NON_SOURCE:
            score = 5

        return (-score, fp.count("/"), fp)

    def _select_evidence_excerpts_and_sources(
        self,
        files: List[Dict[str, Any]],
        facts: Dict[str, Any],
        arch_graph: Dict[str, Any],
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        ordered = sorted(files, key=lambda f: self._file_priority_score(f, facts))
        lang_by_path = {f["file_path"]: f.get("language") or "Unknown" for f in files}
        excerpts: List[Dict[str, Any]] = []
        sources: List[Dict[str, Any]] = []
        seen_source_keys: Set[Tuple[str, int, int]] = set()
        files_with_specific_sources: Set[str] = set()
        used_chars = 0

        def _add_source(
            fp: str,
            s_line: int,
            e_line: int,
            symbol_name: Optional[str],
            snippet: str,
        ) -> None:
            key = (fp, int(s_line), int(e_line))
            if key in seen_source_keys or len(sources) >= MAX_SOURCES_RETURNED:
                return
            seen_source_keys.add(key)
            files_with_specific_sources.add(fp)
            sources.append({
                "file_path": fp,
                "start_line": int(s_line),
                "end_line": int(e_line),
                "language": lang_by_path.get(fp),
                "symbol_name": symbol_name,
                "snippet": (snippet or "")[:250].strip(),
            })

        # 1. Prioritize exact verified symbol, route, model, extension, and manifest spans
        for mspan in facts.get("manifest_spans", []):
            _add_source(
                mspan["file_path"],
                mspan.get("start_line") or 1,
                mspan.get("end_line") or 1,
                mspan.get("symbol_name"),
                mspan.get("snippet") or "",
            )

        for route in facts.get("api_routes", []):
            if route.get("file_path"):
                _add_source(
                    route["file_path"],
                    route.get("start_line") or 1,
                    route.get("end_line") or 1,
                    f"{route.get('method', '')} {route.get('path', '')}".strip(),
                    route.get("handler") or "",
                )

        for model in facts.get("database_models", []):
            if model.get("file_path"):
                _add_source(
                    model["file_path"],
                    model.get("start_line") or 1,
                    model.get("end_line") or 1,
                    model.get("name"),
                    model.get("framework") or "",
                )

        for cls in facts.get("public_classes", []):
            if cls.get("file_path"):
                _add_source(
                    cls["file_path"],
                    cls.get("start_line") or 1,
                    cls.get("end_line") or 1,
                    cls.get("name"),
                    cls.get("docstring") or f"class {cls.get('name')}",
                )
                for m in cls.get("methods", [])[:6]:
                    _add_source(
                        m["file_path"],
                        m.get("start_line") or 1,
                        m.get("end_line") or 1,
                        f"{cls['name']}.{m['name']}",
                        m.get("signature") or "",
                    )

        for fn in facts.get("public_functions", []) + facts.get("js_exports", []):
            if fn.get("file_path"):
                _add_source(
                    fn["file_path"],
                    fn.get("start_line") or 1,
                    fn.get("end_line") or 1,
                    fn.get("name"),
                    fn.get("signature") or "",
                )

        for ext in facts.get("c_extensions", []):
            fp_ext = ext.get("defined_in") or ext.get("file_path")
            if fp_ext:
                _add_source(
                    fp_ext,
                    ext.get("start_line") or 1,
                    ext.get("end_line") or ext.get("total_lines") or 1,
                    ext.get("extension_name") or posixpath.basename(fp_ext),
                    ", ".join(ext.get("macros") or ext.get("sources") or []),
                )

        for fb in facts.get("native_fallbacks", []):
            _add_source(
                fb["file_path"],
                fb.get("start_line") or 1,
                fb.get("end_line") or 1,
                "native_fallback",
                f"{fb.get('primary_import')} -> {fb.get('fallback_import')}",
            )

        # 2. Build token-budgeted excerpts and add relevant chunk citations only when needed
        for f in ordered:
            fp = f["file_path"]
            lang = f.get("language") or "Unknown"
            content = f.get("content") or ""
            chunks = f.get("chunks") or []
            total_lines = f.get("total_lines") or (len(content.splitlines()) if content else 1)

            if used_chars >= MAX_EVIDENCE_CHARS:
                break

            if fp not in files_with_specific_sources:
                if chunks:
                    # Pick the most informative chunk (preferring named symbol/definition over generic chunk 1)
                    ranked_chunks = sorted(
                        chunks,
                        key=lambda ch: (
                            0 if ch.get("symbol_name") else 1,
                            0 if re.search(r"\b(def|class|export|app\.|router\.|CREATE|model)\b", ch.get("content") or "") else 1,
                            int(ch.get("start_line") or 1),
                        ),
                    )
                    chosen = ranked_chunks[0]
                    _add_source(
                        fp,
                        int(chosen.get("start_line") or 1),
                        int(chosen.get("end_line") or max(1, total_lines)),
                        chosen.get("symbol_name"),
                        chosen.get("content") or content,
                    )
                elif len(sources) < MAX_SOURCES_RETURNED:
                    _add_source(fp, 1, max(1, total_lines), None, content)

            if not content.strip():
                continue

            snippet = content[:MAX_FILE_EXCERPT_CHARS]
            if len(content) > MAX_FILE_EXCERPT_CHARS:
                snippet += "\n... [excerpt truncated for token budget]"

            line_end = min(total_lines, len(snippet.splitlines()) or total_lines)
            if chunks:
                s0 = int(chunks[0].get("start_line") or 1)
                e0 = int(chunks[-1].get("end_line") or line_end)
            else:
                s0, e0 = 1, max(1, total_lines)

            excerpts.append({
                "file_path": fp,
                "language": lang,
                "start_line": s0,
                "end_line": e0,
                "origin": classify_file_origin(fp),
                "excerpt": snippet,
            })
            used_chars += len(snippet)

        return excerpts, sources
