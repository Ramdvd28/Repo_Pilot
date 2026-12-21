import ast
import io
import json
import posixpath
import re
import tokenize
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None

from app.services.file_scanner_service import FileScannerService

MAX_ANALYZED_FILE_BYTES = 256 * 1024
CODE_EXTENSIONS = (
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".go",
    ".rs",
    ".java",
)

PROGRAMMING_LANGUAGES = {
    "Python",
    "TypeScript",
    "JavaScript",
    "Go",
    "Rust",
    "Java",
    "C++",
    "C",
    "C#",
    "SQL",
    "Shell",
}

MANIFEST_FILENAMES = {
    "package.json",
    "pyproject.toml",
    "pipfile",
    "setup.py",
    "setup.cfg",
    "go.mod",
    "cargo.toml",
    "pom.xml",
    "dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
    "pnpm-workspace.yaml",
    "lerna.json",
    "nx.json",
    "turbo.json",
    "vercel.json",
    "netlify.toml",
    "procfile",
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

TEST_DIR_NAMES = {
    "test",
    "tests",
    "__tests__",
    "spec",
    "specs",
    "testing",
    "e2e",
    "unit_tests",
    "integration_tests",
    "testdata",
    "fixture",
    "fixtures",
    "mocks",
    "__mocks__",
}

DOC_DIR_NAMES = {
    "doc",
    "docs",
    "docs_src",
    "documentation",
    "example",
    "examples",
    "sample",
    "samples",
    "demo",
    "demos",
    "tutorial",
    "tutorials",
    "cookbook",
    "guide",
    "guides",
    "benchmark",
    "benchmarks",
}

TOOLING_DIR_NAMES = {
    "scripts",
    "script",
    "tools",
    "tooling",
    "hack",
    "ci",
}

NON_SOURCE_METADATA_FILENAMES = {
    "license",
    "license.txt",
    "license.md",
    "notice",
    "authors",
    "citation.cff",
    ".gitignore",
    ".gitattributes",
    ".dockerignore",
    ".editorconfig",
    ".pre-commit-config.yaml",
    ".python-version",
    ".nvmrc",
    ".node-version",
    ".flake8",
    ".pylintrc",
    ".coveragerc",
    ".npmignore",
    ".prettierignore",
    ".eslintignore",
    "changelog",
    "changelog.md",
    "contributing.md",
    "security.md",
    "code_of_conduct.md",
}

ARCHITECTURAL_CONFIG_FILENAMES = MANIFEST_FILENAMES | {
    "tsconfig.json",
    "makefile",
}

DEV_EXTRA_GROUP_KEYWORDS = (
    "dev",
    "test",
    "doc",
    "lint",
    "style",
    "type",
    "bench",
    "example",
    "cov",
)

ORIGIN_PRODUCTION_SOURCE = "production_source"
ORIGIN_PRODUCTION_DEPENDENCY = "production_dependency"
ORIGIN_OPTIONAL_DEPENDENCY = "optional_dependency"
ORIGIN_CONFIGURATION = "configuration"
ORIGIN_TESTS_FIXTURES = "tests_fixtures"
ORIGIN_DOCUMENTATION_EXAMPLES = "documentation_examples"
ORIGIN_TOOLING_SCRIPTS = "tooling_scripts"
ORIGIN_DEV_DEPENDENCY = "dev_dependency"
ORIGIN_METADATA_NON_SOURCE = "metadata_non_source"

PRIMARY_ORIGINS = {
    ORIGIN_PRODUCTION_SOURCE,
    ORIGIN_PRODUCTION_DEPENDENCY,
    ORIGIN_CONFIGURATION,
}

ORIGIN_PRIORITY = {
    ORIGIN_PRODUCTION_SOURCE: 0,
    ORIGIN_CONFIGURATION: 1,
    ORIGIN_PRODUCTION_DEPENDENCY: 2,
    ORIGIN_OPTIONAL_DEPENDENCY: 3,
    ORIGIN_TESTS_FIXTURES: 4,
    ORIGIN_TOOLING_SCRIPTS: 4,
    ORIGIN_DOCUMENTATION_EXAMPLES: 5,
    ORIGIN_DEV_DEPENDENCY: 6,
    ORIGIN_METADATA_NON_SOURCE: 7,
}


def _longest_workspace_root(
    rel_path: str,
    workspace_roots: Optional[Set[str]] = None,
) -> Optional[str]:
    if not workspace_roots:
        return None
    normalized = rel_path.replace("\\", "/").strip("/")
    best: Optional[str] = None
    for root in workspace_roots:
        clean_root = root.replace("\\", "/").strip("/")
        if not clean_root:
            continue
        if normalized == clean_root or normalized.startswith(f"{clean_root}/"):
            if best is None or len(clean_root) > len(best):
                best = clean_root
    return best


def classify_file_origin(
    rel_path: str,
    referenced_runtime_paths: Optional[Set[str]] = None,
    workspace_roots: Optional[Set[str]] = None,
) -> str:
    """
    Classifies a repository file into a general-purpose provenance origin:
    production_source, configuration, tooling_scripts, tests_fixtures,
    documentation_examples, dev_dependency, or metadata_non_source.
    """
    normalized = rel_path.replace("\\", "/").strip("/")
    parts = [p for p in normalized.split("/") if p]
    if not parts:
        return ORIGIN_METADATA_NON_SOURCE

    ws_root = _longest_workspace_root(normalized, workspace_roots)
    rel_within_ws = (
        normalized[len(ws_root) + 1 :]
        if ws_root and normalized.startswith(f"{ws_root}/")
        else normalized
    )
    ws_parts = [p for p in rel_within_ws.split("/") if p]

    dirs_lower = [p.lower() for p in parts[:-1]]
    ws_dirs_lower = [p.lower() for p in ws_parts[:-1]]
    filename_lower = parts[-1].lower()
    ext = Path(filename_lower).suffix.lower()

    # Explicitly referenced runtime scripts (e.g. from Procfile/Dockerfile/package.json) stay primary
    if referenced_runtime_paths and normalized in referenced_runtime_paths:
        return ORIGIN_PRODUCTION_SOURCE

    if filename_lower in NON_SOURCE_METADATA_FILENAMES:
        return ORIGIN_METADATA_NON_SOURCE

    if filename_lower.startswith("requirements") and ext == ".txt":
        if any(k in normalized.lower() for k in ("dev", "test", "doc", "lint")):
            return ORIGIN_DEV_DEPENDENCY
        return ORIGIN_CONFIGURATION

    if any(d in TEST_DIR_NAMES for d in (ws_dirs_lower if ws_root else dirs_lower)):
        return ORIGIN_TESTS_FIXTURES

    if (
        filename_lower.startswith("test_")
        or re.search(r"_test\.[a-z0-9]+$", filename_lower)
        or re.search(r"\.(?:test|spec)\.[a-z0-9]+$", filename_lower)
        or filename_lower == "conftest.py"
    ):
        return ORIGIN_TESTS_FIXTURES

    if any(d in DOC_DIR_NAMES for d in (ws_dirs_lower if ws_root else dirs_lower)):
        return ORIGIN_DOCUMENTATION_EXAMPLES

    # Tooling/scripts outside declared workspace roots are non-primary by default;
    # inside declared workspace packages (e.g. tooling/typescript), inspect the package itself.
    if ws_root is None and any(d in TOOLING_DIR_NAMES for d in dirs_lower):
        return ORIGIN_TOOLING_SCRIPTS

    if (
        filename_lower in MANIFEST_FILENAMES
        or any(d == ".github" for d in dirs_lower)
        or filename_lower.startswith(("next.config.", "vite.config.", "tsconfig"))
        or filename_lower == "makefile"
        or (ws_root is not None and ext == ".json" and not filename_lower.endswith(".test.json"))
    ):
        return ORIGIN_CONFIGURATION

    if filename_lower.startswith("."):
        return ORIGIN_METADATA_NON_SOURCE

    if ext in (".md", ".rst", ".adoc", ".txt"):
        return ORIGIN_DOCUMENTATION_EXAMPLES

    return ORIGIN_PRODUCTION_SOURCE


def _strip_version_spec(dep_line: str) -> Optional[str]:
    cleaned = dep_line.split("#", 1)[0].strip()
    if not cleaned or cleaned.startswith(("-", "--", "#")):
        return None
    match = re.match(r"^([A-Za-z0-9_.\-]+)", cleaned)
    return match.group(1).lower() if match else None


def _parse_package_json(
    content: str,
) -> Tuple[Set[str], Set[str], Dict[str, Any]]:
    prod_deps: Set[str] = set()
    dev_deps: Set[str] = set()
    meta: Dict[str, Any] = {}
    try:
        parsed = json.loads(content)
    except Exception:
        return prod_deps, dev_deps, meta

    if not isinstance(parsed, dict):
        return prod_deps, dev_deps, meta

    for section in ("dependencies", "peerDependencies"):
        block = parsed.get(section)
        if isinstance(block, dict):
            prod_deps.update(str(k).lower() for k in block.keys())

    for section in ("devDependencies", "optionalDependencies"):
        block = parsed.get(section)
        if isinstance(block, dict):
            dev_deps.update(str(k).lower() for k in block.keys())

    for key in ("name", "main", "module", "types", "typings", "exports", "bin", "scripts", "workspaces"):
        if key in parsed and parsed[key] is not None:
            meta[key] = parsed[key]
    return prod_deps, dev_deps, meta


def _extract_workspace_globs_from_package_json(
    meta: Dict[str, Any]
) -> Tuple[List[str], List[str]]:
    """Supports both array syntax (`[\"packages/*\"]`) and object syntax (`{\"packages\": [...]}`)."""
    includes: List[str] = []
    excludes: List[str] = []
    raw_ws = meta.get("workspaces")
    patterns: List[str] = []
    if isinstance(raw_ws, list):
        patterns = [str(p).strip() for p in raw_ws if isinstance(p, str)]
    elif isinstance(raw_ws, dict):
        pkgs = raw_ws.get("packages")
        if isinstance(pkgs, list):
            patterns = [str(p).strip() for p in pkgs if isinstance(p, str)]

    for pat in patterns:
        if not pat:
            continue
        if pat.startswith("!"):
            excludes.append(pat[1:].lstrip("./").rstrip("/"))
        else:
            includes.append(pat.lstrip("./").rstrip("/"))
    return includes, excludes


def _parse_pnpm_workspace_yaml(content: str) -> Tuple[List[str], List[str]]:
    includes: List[str] = []
    excludes: List[str] = []
    in_packages = False
    for raw_line in content.splitlines():
        line = re.sub(r"\s+#.*$", "", raw_line).rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if re.match(r"^packages\s*:\s*$", stripped):
            in_packages = True
            continue
        if in_packages:
            if not raw_line.startswith((" ", "\t", "-")) and ":" in stripped:
                in_packages = False
                continue
            m = re.match(r"^-\s*['\"]?([^'\"]+)['\"]?\s*$", stripped)
            if m:
                pat = m.group(1).strip()
                if pat.startswith("!"):
                    excludes.append(pat[1:].lstrip("./").rstrip("/"))
                elif pat:
                    includes.append(pat.lstrip("./").rstrip("/"))
    return includes, excludes


def _parse_lerna_json(content: str) -> Tuple[List[str], List[str], bool]:
    includes: List[str] = []
    excludes: List[str] = []
    uses_workspaces = False
    try:
        parsed = json.loads(content)
    except Exception:
        return includes, excludes, uses_workspaces
    if not isinstance(parsed, dict):
        return includes, excludes, uses_workspaces
    uses_workspaces = bool(parsed.get("useWorkspaces"))
    pkgs = parsed.get("packages")
    if isinstance(pkgs, list):
        for pat in pkgs:
            if isinstance(pat, str) and pat.strip():
                clean = pat.strip()
                if clean.startswith("!"):
                    excludes.append(clean[1:].lstrip("./").rstrip("/"))
                else:
                    includes.append(clean.lstrip("./").rstrip("/"))
    return includes, excludes, uses_workspaces


def _parse_cargo_workspace_members(content: str) -> Tuple[List[str], List[str]]:
    includes: List[str] = []
    excludes: List[str] = []
    if tomllib is not None:
        try:
            data = tomllib.loads(content)
            ws = data.get("workspace")
            if isinstance(ws, dict):
                for raw in ws.get("members") or []:
                    if isinstance(raw, str) and raw.strip():
                        includes.append(raw.strip().lstrip("./").rstrip("/"))
                for raw in ws.get("exclude") or []:
                    if isinstance(raw, str) and raw.strip():
                        excludes.append(raw.strip().lstrip("./").rstrip("/"))
                return includes, excludes
        except Exception:
            pass

    section = ""
    collecting: Optional[str] = None
    for raw_line in content.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("["):
            section = line.lower()
            collecting = None
            continue
        if section == "[workspace]":
            if line.startswith("members"):
                collecting = "members"
            elif line.startswith("exclude"):
                collecting = "exclude"
            if collecting:
                for tok in re.findall(r"['\"]([^'\"]+)['\"]", line):
                    target = includes if collecting == "members" else excludes
                    target.append(tok.strip().lstrip("./").rstrip("/"))
                if "]" in line:
                    collecting = None
    return includes, excludes


def _parse_go_work(content: str) -> List[str]:
    dirs: List[str] = []
    in_use_block = False
    for raw_line in content.splitlines():
        line = raw_line.split("//", 1)[0].strip()
        if not line:
            continue
        if line.startswith("use (") or line == "use(":
            in_use_block = True
            continue
        if in_use_block:
            if ")" in line:
                in_use_block = False
                before = line.split(")", 1)[0].strip()
                if before:
                    dirs.append(before.strip("\"'").lstrip("./").rstrip("/"))
                continue
            dirs.append(line.strip("\"'").lstrip("./").rstrip("/"))
        elif line.startswith("use "):
            rest = line[4:].strip().strip("\"'").lstrip("./").rstrip("/")
            if rest and rest != ".":
                dirs.append(rest)
    return [d for d in dirs if d and d != "."]


def _parse_python_workspace_members(content: str) -> Tuple[List[str], List[str]]:
    includes: List[str] = []
    excludes: List[str] = []
    if tomllib is None:
        return includes, excludes
    try:
        data = tomllib.loads(content)
    except Exception:
        return includes, excludes
    tool = data.get("tool")
    if not isinstance(tool, dict):
        return includes, excludes
    for key in ("uv", "rye"):
        cfg = tool.get(key)
        if isinstance(cfg, dict) and isinstance(cfg.get("workspace"), dict):
            ws = cfg["workspace"]
            for raw in ws.get("members") or []:
                if isinstance(raw, str) and raw.strip():
                    includes.append(raw.strip().lstrip("./").rstrip("/"))
            for raw in ws.get("exclude") or []:
                if isinstance(raw, str) and raw.strip():
                    excludes.append(raw.strip().lstrip("./").rstrip("/"))
    return includes, excludes


def _glob_matches_dir(dir_path: str, pattern: str) -> bool:
    clean_dir = dir_path.replace("\\", "/").strip("./").strip("/")
    clean_pat = pattern.replace("\\", "/").strip("./").strip("/")
    if not clean_dir or not clean_pat:
        return False

    # Translate workspace glob syntax safely (`**` crosses '/', `*` does not)
    regex_parts: List[str] = ["^"]
    i = 0
    n = len(clean_pat)
    while i < n:
        if clean_pat[i : i + 2] == "**":
            if i + 2 < n and clean_pat[i + 2] == "/":
                regex_parts.append("(?:.+/)?")
                i += 3
            else:
                regex_parts.append(".+")
                i += 2
        elif clean_pat[i] == "*":
            regex_parts.append("[^/]+")
            i += 1
        elif clean_pat[i] == "?":
            regex_parts.append("[^/]")
            i += 1
        else:
            regex_parts.append(re.escape(clean_pat[i]))
            i += 1
    regex_parts.append("$")
    return bool(re.match("".join(regex_parts), clean_dir))


def _discover_workspaces(
    files: List[Dict[str, Any]],
) -> Tuple[List[str], Dict[str, Any]]:
    """
    Discovers monorepo workspace package directories using root workspace manifests
    and resolves them against actual indexed repository files (never assuming a
    package exists from an unpopulated glob alone).
    """
    include_globs: List[str] = []
    exclude_globs: List[str] = []
    workspace_managers: List[str] = []
    use_lerna_workspaces = False

    manifest_basenames = {
        "package.json",
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "cargo.toml",
        "go.mod",
    }

    manifest_dirs: Set[str] = set()
    non_empty_dirs: Set[str] = set()
    all_paths: List[str] = []

    for f in files:
        rel_path = str(f.get("file_path", "")).replace("\\", "/").strip("/")
        if not rel_path:
            continue
        all_paths.append(rel_path)
        content = f.get("content") or ""
        lower_path = rel_path.lower()
        basename = Path(rel_path).name.lower()
        parts = [p for p in rel_path.split("/") if p]

        # Skip ignored / test / doc subtrees when scanning candidate workspace roots
        dir_parts_lower = [p.lower() for p in parts[:-1]]
        if any(d in IGNORED_TOP_DIRS for d in dir_parts_lower):
            continue
        in_test_or_doc = any(
            d in TEST_DIR_NAMES or d in DOC_DIR_NAMES for d in dir_parts_lower
        )

        # Root workspace manifests
        if rel_path == "package.json":
            _, _, meta = _parse_package_json(content)
            inc, exc = _extract_workspace_globs_from_package_json(meta)
            if inc:
                include_globs.extend(inc)
                exclude_globs.extend(exc)
                if "pnpm Workspaces" not in workspace_managers:
                    workspace_managers.append("npm Workspaces")
        elif rel_path == "pnpm-workspace.yaml":
            inc, exc = _parse_pnpm_workspace_yaml(content)
            if inc:
                include_globs.extend(inc)
                exclude_globs.extend(exc)
                # Prefer pnpm label over generic npm label when pnpm-workspace.yaml exists
                if "npm Workspaces" in workspace_managers:
                    workspace_managers.remove("npm Workspaces")
                if "pnpm Workspaces" not in workspace_managers:
                    workspace_managers.append("pnpm Workspaces")
        elif rel_path == "lerna.json":
            inc, exc, use_ws = _parse_lerna_json(content)
            use_lerna_workspaces = use_ws
            if inc:
                include_globs.extend(inc)
                exclude_globs.extend(exc)
            if inc or use_ws:
                if "Lerna" not in workspace_managers:
                    workspace_managers.append("Lerna")
        elif rel_path == "Cargo.toml":
            inc, exc = _parse_cargo_workspace_members(content)
            if inc:
                include_globs.extend(inc)
                exclude_globs.extend(exc)
                if "Cargo Workspaces" not in workspace_managers:
                    workspace_managers.append("Cargo Workspaces")
        elif rel_path == "go.work":
            go_dirs = _parse_go_work(content)
            if go_dirs:
                include_globs.extend(go_dirs)
                if "Go Workspaces" not in workspace_managers:
                    workspace_managers.append("Go Workspaces")
        elif rel_path == "pyproject.toml":
            inc, exc = _parse_python_workspace_members(content)
            if inc:
                include_globs.extend(inc)
                exclude_globs.extend(exc)
                if "Python Workspaces" not in workspace_managers:
                    workspace_managers.append("Python Workspaces")

        # Record real sub-directories backed by actual files
        if len(parts) >= 2 and not in_test_or_doc:
            parent_dir = "/".join(parts[:-1])
            non_empty_dirs.add(parent_dir)
            if basename in manifest_basenames or basename.startswith("requirements"):
                manifest_dirs.add(parent_dir)

    if use_lerna_workspaces and not include_globs and manifest_dirs:
        include_globs.append("**")

    matched_roots: Set[str] = set()
    if include_globs:
        # 1. Resolve manifest-bearing directories matching workspace globs (preserves nested manifests)
        for mdir in sorted(manifest_dirs):
            if any(_glob_matches_dir(mdir, p) for p in include_globs) and not any(
                _glob_matches_dir(mdir, ex) for ex in exclude_globs
            ):
                matched_roots.add(mdir)

        # 2. Resolve direct directory patterns without a manifest ONLY if they are
        # not a subdirectory of an already-matched workspace package
        for ndir in sorted(non_empty_dirs):
            if ndir in matched_roots:
                continue
            if any(_glob_matches_dir(ndir, p) for p in include_globs) and not any(
                _glob_matches_dir(ndir, ex) for ex in exclude_globs
            ):
                is_subdir_of_pkg = any(
                    ndir.startswith(f"{existing}/") for existing in matched_roots
                )
                contains_child_pkg = any(
                    existing.startswith(f"{ndir}/") for existing in manifest_dirs
                )
                if not is_subdir_of_pkg and not contains_child_pkg:
                    # Only include manifest-less dir if pattern explicitly targets that depth
                    # (prevents matching bare `packages/nested/sub/src` from `packages/**`)
                    exact_or_shallow = any(
                        "**" not in pat and _glob_matches_dir(ndir, pat)
                        for pat in include_globs
                    )
                    if exact_or_shallow:
                        matched_roots.add(ndir)
    elif len(manifest_dirs) >= 2:
        # Sub-manifest fallback for multi-package repositories without explicit root glob list
        non_tooling_manifests = {
            d
            for d in manifest_dirs
            if d.split("/", 1)[0].lower() not in TOOLING_DIR_NAMES
        }
        if len(non_tooling_manifests) >= 2:
            matched_roots = non_tooling_manifests

    ordered_roots = sorted(matched_roots, key=lambda p: (p.count("/"), p))
    return ordered_roots, {
        "include_globs": include_globs,
        "exclude_globs": exclude_globs,
        "workspace_managers": workspace_managers,
        "has_workspace_config": bool(include_globs),
    }


def _is_dev_extra_group(group_name: str) -> bool:
    lower = group_name.lower()
    return any(tok in lower for tok in DEV_EXTRA_GROUP_KEYWORDS)


def _parse_pyproject_toml(
    content: str,
) -> Tuple[Set[str], Set[str], Set[str], Dict[str, Any]]:
    """
    Returns (prod_deps, optional_deps, dev_deps, metadata).
    Uses Python's standard tomllib when available, with a line-based fallback.
    """
    prod_deps: Set[str] = set()
    optional_deps: Set[str] = set()
    dev_deps: Set[str] = set()
    meta: Dict[str, Any] = {"has_build_system": False, "scripts": {}}

    if tomllib is not None:
        try:
            data = tomllib.loads(content)
        except Exception:
            data = None
    else:
        data = None

    if isinstance(data, dict):
        meta["has_build_system"] = bool(data.get("build-system"))
        project = data.get("project")
        if isinstance(project, dict):
            for raw in project.get("dependencies") or []:
                if isinstance(raw, str):
                    pkg = _strip_version_spec(raw)
                    if pkg:
                        prod_deps.add(pkg)

            opt_groups = project.get("optional-dependencies")
            if isinstance(opt_groups, dict):
                for group_name, items in opt_groups.items():
                    target = (
                        dev_deps if _is_dev_extra_group(str(group_name)) else optional_deps
                    )
                    if isinstance(items, list):
                        for raw in items:
                            if isinstance(raw, str):
                                pkg = _strip_version_spec(raw)
                                if pkg:
                                    target.add(pkg)

            if isinstance(project.get("scripts"), dict):
                meta["scripts"].update(project["scripts"])

        dep_groups = data.get("dependency-groups")
        if isinstance(dep_groups, dict):
            for items in dep_groups.values():
                if isinstance(items, list):
                    for raw in items:
                        if isinstance(raw, str):
                            pkg = _strip_version_spec(raw)
                            if pkg:
                                dev_deps.add(pkg)

        poetry = (data.get("tool") or {}).get("poetry")
        if isinstance(poetry, dict):
            p_deps = poetry.get("dependencies")
            if isinstance(p_deps, dict):
                for k in p_deps.keys():
                    if str(k).lower() != "python":
                        prod_deps.add(str(k).lower())
            p_dev = poetry.get("dev-dependencies")
            if isinstance(p_dev, dict):
                dev_deps.update(str(k).lower() for k in p_dev.keys())
            p_groups = poetry.get("group")
            if isinstance(p_groups, dict):
                for g_name, g_body in p_groups.items():
                    if isinstance(g_body, dict) and isinstance(g_body.get("dependencies"), dict):
                        target = dev_deps if _is_dev_extra_group(str(g_name)) else optional_deps
                        target.update(str(k).lower() for k in g_body["dependencies"].keys())
            if isinstance(poetry.get("scripts"), dict):
                meta["scripts"].update(poetry["scripts"])

        return prod_deps, optional_deps, dev_deps, meta

    # Line-based fallback if TOML fails to parse
    section_name = ""
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            section_name = line.lower()
            if "build-system" in section_name:
                meta["has_build_system"] = True
            continue
        is_dev = any(k in section_name for k in ("dev", "test", "doc", "dependency-groups"))
        is_opt = "optional-dependencies" in section_name
        target = dev_deps if is_dev else (optional_deps if is_opt else prod_deps)
        if "=" in line:
            key = line.split("=", 1)[0].strip().strip("\"'").lower()
            if key and key != "python" and "dependencies" in section_name:
                target.add(key)
        elif line.startswith(('"', "'")):
            pkg = _strip_version_spec(line.strip("\"', "))
            if pkg:
                target.add(pkg)

    return prod_deps, optional_deps, dev_deps, meta


def _parse_cargo_toml(content: str) -> Tuple[Set[str], Set[str]]:
    prod_deps: Set[str] = set()
    dev_deps: Set[str] = set()
    section = ""
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            section = line.lower()
            continue
        if "=" in line and "dependencies" in section:
            key = line.split("=", 1)[0].strip().strip("\"'").lower()
            if key:
                target = dev_deps if "dev-dependencies" in section else prod_deps
                target.add(key)
    return prod_deps, dev_deps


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


def _strip_js_comments(content: str, keep_strings: bool = True) -> str:
    """
    Lexically removes single-line (//) and block (/* ... */) comments from JS/TS
    source while respecting string and template literals.
    """
    out: List[str] = []
    i = 0
    n = len(content)

    while i < n:
        ch = content[i]
        nxt = content[i + 1] if i + 1 < n else ""

        # Line comment
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and content[i] != "\n":
                i += 1
            continue

        # Block comment
        if ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (content[i] == "*" and content[i + 1] == "/"):
                if content[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
            continue

        # String or template literal
        if ch in ("'", '"', "`"):
            quote = ch
            if keep_strings:
                out.append(ch)
            i += 1
            while i < n:
                cur = content[i]
                if cur == "\\":
                    if keep_strings:
                        out.append(content[i : i + 2])
                    i += 2
                    continue
                if cur == quote:
                    if keep_strings:
                        out.append(cur)
                    i += 1
                    break
                if keep_strings:
                    out.append(cur)
                elif cur == "\n":
                    out.append("\n")
                i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def _strip_python_comments_and_strings(content: str) -> str:
    """
    Lexically removes Python comments and string literals (including triple-quoted
    docstrings and unterminated trailing strings in truncated files), preserving
    newlines for line-oriented regex fallbacks.
    """
    out: List[str] = []
    i = 0
    n = len(content)

    while i < n:
        ch = content[i]

        # Comment until end of line
        if ch == "#":
            while i < n and content[i] != "\n":
                i += 1
            continue

        # Triple-quoted or single/double-quoted string (optional short prefix)
        prefix_len = 0
        if ch in ("r", "R", "u", "U", "f", "F", "b", "B"):
            nxt = content[i + 1] if i + 1 < n else ""
            nxt2 = content[i + 2] if i + 2 < n else ""
            if nxt in ('"', "'"):
                prefix_len = 1
            elif nxt in ("r", "R", "f", "F", "b", "B") and nxt2 in ('"', "'"):
                prefix_len = 2

        if ch in ('"', "'") or prefix_len:
            q_start = i + prefix_len
            quote = content[q_start]
            if content[q_start : q_start + 3] == quote * 3:
                delim = quote * 3
                i = q_start + 3
                while i < n:
                    if content[i] == "\\":
                        if i + 1 < n and content[i + 1] == "\n":
                            out.append("\n")
                        i += 2
                        continue
                    if content[i : i + 3] == delim:
                        i += 3
                        break
                    if content[i] == "\n":
                        out.append("\n")
                    i += 1
                out.append(" ")
                continue
            else:
                i = q_start + 1
                while i < n:
                    if content[i] == "\\":
                        if i + 1 < n and content[i + 1] == "\n":
                            out.append("\n")
                        i += 2
                        continue
                    if content[i] == quote:
                        i += 1
                        break
                    if content[i] == "\n":
                        out.append("\n")
                        i += 1
                        break
                    i += 1
                out.append(" ")
                continue

        out.append(ch)
        i += 1

    return "".join(out)


def _has_executable_server_bootstrap(content: str, ext: str) -> bool:
    """
    Syntax-aware check for real executable server/application bootstrap patterns.
    Ignores Python docstrings/comments and JS/TS comments.
    """
    if not content:
        return False

    if ext == ".py":
        try:
            tree = ast.parse(content)
        except SyntaxError:
            stripped = _strip_python_comments_and_strings(content)
            return bool(
                re.search(
                    r"\buvicorn\s*\.\s*run\s*\(|=\s*(?:FastAPI|Flask)\s*\(",
                    stripped,
                )
            )

        for node in ast.walk(tree):
            if isinstance(node, ast.If):
                test = node.test
                if isinstance(test, ast.Compare) and len(test.comparators) == 1:
                    left, right = test.left, test.comparators[0]
                    names_and_vals = (left, right)
                    has_name = any(
                        isinstance(x, ast.Name) and x.id == "__name__"
                        for x in names_and_vals
                    )
                    has_main = any(
                        isinstance(x, ast.Constant) and x.value == "__main__"
                        for x in names_and_vals
                    )
                    if has_name and has_main:
                        return True
            elif isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name) and func.id in ("FastAPI", "Flask"):
                    return True
                if isinstance(func, ast.Attribute):
                    if func.attr in ("FastAPI", "Flask"):
                        return True
                    if (
                        isinstance(func.value, ast.Name)
                        and func.value.id in ("uvicorn", "hypercorn")
                        and func.attr in ("run", "serve")
                    ):
                        return True
        return False

    if ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"):
        cleaned = _strip_js_comments(content, keep_strings=False)
        return bool(
            re.search(
                r"\bapp\s*\.\s*listen\s*\(|\bserver\s*\.\s*listen\s*\(|(?:http\.)?createServer\s*\(|\bcreateHTTPServer\s*\(|\bcreateRoot\s*\(|\bexpress\s*\(\s*\)",
                cleaned,
            )
        )

    return False


def _extract_ts_js_imports_detailed(
    content: str,
) -> List[Tuple[str, bool]]:
    """
    Extracts structured JS/TS import/export/require specifiers as
    [(raw_specifier, is_type_only), ...] while ignoring comments.
    """
    code_only = _strip_js_comments(content, keep_strings=True)
    results: List[Tuple[str, bool]] = []

    # 1. `import ... from '...'` and `export ... from '...'`
    stmt_re = re.compile(
        r"\b(import|export)\s+(type\s+)?(\*\s+as\s+[A-Za-z_$][\w$]*|\{[^};]*\}|[A-Za-z_$][\w$]*(?:\s*,\s*(?:\{[^};]*\}|\*\s+as\s+[A-Za-z_$][\w$]*))?)\s+from\s*['\"]([^'\"]+)['\"]",
        re.MULTILINE,
    )
    for m in stmt_re.finditer(code_only):
        kw_type = bool(m.group(2))
        clause = (m.group(3) or "").strip()
        spec = m.group(4).strip()
        if not spec:
            continue

        is_type = kw_type
        if not is_type and clause.startswith("{") and clause.endswith("}"):
            inner = [part.strip() for part in clause[1:-1].split(",") if part.strip()]
            if inner and all(re.match(r"^type\s+", part) for part in inner):
                is_type = True
        results.append((spec, is_type))

    # 2. Side-effect `import '...'`, CommonJS `require('...')`, dynamic `import('...')`
    for pat in (
        r"(?:^|[;\n])\s*import\s*['\"]([^'\"]+)['\"]",
        r"\brequire\s*\(\s*['\"]([^'\"]+)['\"]\s*\)",
        r"\bimport\s*\(\s*['\"]([^'\"]+)['\"]\s*\)",
    ):
        for m in re.finditer(pat, code_only):
            spec = m.group(1).strip()
            if spec:
                results.append((spec, False))

    return results


def _extract_imports(content: str, ext: str) -> Tuple[Set[str], Set[str]]:
    """
    Returns (external_or_module_imports, relative_import_targets) found in executable
    source code (ignoring comments and Python docstrings).
    """
    modules: Set[str] = set()
    rel_targets: Set[str] = set()

    if ext == ".py":
        try:
            tree = ast.parse(content)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        parts = alias.name.split(".")
                        modules.add(parts[0].lower())
                        if len(parts) > 1:
                            rel_targets.add(parts[0].lower())
                            rel_targets.add(parts[1].lower())
                elif isinstance(node, ast.ImportFrom):
                    if node.level > 0:
                        if node.module:
                            rel_targets.add(node.module.split(".")[0].lower())
                        for alias in node.names:
                            rel_targets.add(alias.name.split(".")[0].lower())
                    elif node.module:
                        parts = node.module.split(".")
                        modules.add(parts[0].lower())
                        rel_targets.add(parts[0].lower())
                        if len(parts) > 1:
                            rel_targets.add(parts[1].lower())
            return modules, rel_targets
        except SyntaxError:
            content_for_regex = _strip_python_comments_and_strings(content)

        for m in re.finditer(
            r"^\s*(?:from|import)\s+([A-Za-z0-9_.]+)", content_for_regex, re.MULTILINE
        ):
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
        code_only = _strip_js_comments(content, keep_strings=True)
        patterns = [
            r"""require\s*\(\s*['"]([^'"]+)['"]\s*\)""",
            r"""import\s+(?:[\s\S]*?\s+from\s+)?['"]([^'"]+)['"]""",
        ]
        for pat in patterns:
            for m in re.finditer(pat, code_only):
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


def _extract_command_file_candidates(command: str) -> List[str]:
    """
    Extracts potential relative repository file/module paths referenced inside
    startup commands (e.g., `node scripts/server.js`, `uvicorn app.main:app`, `python scripts/run.py`).
    """
    candidates: List[str] = []
    if not command:
        return candidates

    # Direct file path tokens like scripts/serve.js, ./scripts/start.py, server.js
    for match in re.finditer(
        r"(?:\./)?([A-Za-z0-9_\-/]+?\.(?:py|js|ts|mjs|cjs|sh))",
        command,
    ):
        candidates.append(match.group(1).lstrip("./"))

    # Python dotted module targets like uvicorn scripts.server:app or python -m scripts.server
    for match in re.finditer(
        r"(?:uvicorn|gunicorn|hypercorn|-m)\s+([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)(?::[A-Za-z0-9_]+)?",
        command,
    ):
        mod_path = match.group(1).replace(".", "/")
        candidates.append(f"{mod_path}.py")
        candidates.append(f"{mod_path}/__init__.py")

    return candidates


def _collect_referenced_runtime_paths(files: List[Dict[str, Any]]) -> Set[str]:
    """
    First pass over configuration manifests to find explicit runtime scripts/entrypoints
    (so genuine runtime scripts under scripts/ or tools/ are preserved as production_source).
    """
    refs: Set[str] = set()
    all_paths = {
        str(f.get("file_path", "")).replace("\\", "/").strip("/")
        for f in files
        if f.get("file_path")
    }

    for f in files:
        rel_path = str(f.get("file_path", "")).replace("\\", "/").strip("/")
        if not rel_path:
            continue
        basename = Path(rel_path).name.lower()
        content = f.get("content") or ""
        if not content:
            continue

        raw_commands: List[str] = []
        if basename == "package.json":
            _, _, meta = _parse_package_json(content)
            for key in ("main",):
                if isinstance(meta.get(key), str):
                    refs.add(meta[key].lstrip("./"))
            if isinstance(meta.get("bin"), str):
                refs.add(meta["bin"].lstrip("./"))
            elif isinstance(meta.get("bin"), dict):
                for val in meta["bin"].values():
                    if isinstance(val, str):
                        refs.add(val.lstrip("./"))
            scripts = meta.get("scripts")
            if isinstance(scripts, dict):
                for skey in ("start", "serve"):
                    if isinstance(scripts.get(skey), str):
                        raw_commands.append(scripts[skey])
        elif basename == "pyproject.toml":
            _, _, _, meta = _parse_pyproject_toml(content)
            for target in (meta.get("scripts") or {}).values():
                if isinstance(target, str):
                    mod_part = target.split(":", 1)[0].strip().replace(".", "/")
                    for cand in (f"{mod_part}.py", f"src/{mod_part}.py", f"{mod_part}/__init__.py"):
                        if cand in all_paths:
                            refs.add(cand)
        elif basename in ("dockerfile", "procfile") or (
            "compose" in basename and basename.endswith((".yml", ".yaml"))
        ):
            raw_commands.append(content)

        for cmd in raw_commands:
            for cand in _extract_command_file_candidates(cmd):
                if cand in all_paths:
                    refs.add(cand)

    return refs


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


class _TechEvidenceTracker:
    """Tracks detected technologies keyed by human label with provenance and ranked files."""

    def __init__(self) -> None:
        self._items: Dict[str, Dict[str, Any]] = {}

    def record(self, tech_name: str, file_path: str, origin: str) -> None:
        if not tech_name or not file_path:
            return
        entry = self._items.setdefault(
            tech_name,
            {"origins": set(), "files": {}},
        )
        entry["origins"].add(origin)
        existing_rank = ORIGIN_PRIORITY.get(entry["files"].get(file_path, ""), 99)
        new_rank = ORIGIN_PRIORITY.get(origin, 99)
        if new_rank < existing_rank:
            entry["files"][file_path] = origin

    def has_primary_evidence(self) -> bool:
        return any(self.primary_technologies())

    def primary_technologies(self) -> List[str]:
        result = [
            name
            for name, info in self._items.items()
            if info["origins"] & PRIMARY_ORIGINS
        ]
        return sorted(result)

    def origins_for_primary(self) -> List[str]:
        origins: Set[str] = set()
        for name in self.primary_technologies():
            origins.update(self._items[name]["origins"] & PRIMARY_ORIGINS)
        return sorted(origins, key=lambda o: ORIGIN_PRIORITY.get(o, 99))

    def confidence_for_primary(self) -> str:
        origins = set(self.origins_for_primary())
        if ORIGIN_PRODUCTION_SOURCE in origins and (
            ORIGIN_PRODUCTION_DEPENDENCY in origins or ORIGIN_CONFIGURATION in origins
        ):
            return "high"
        primary_files = self.ranked_files(primary_only=True, limit=20)
        if ORIGIN_PRODUCTION_SOURCE in origins and len(primary_files) >= 1:
            return "high"
        if origins & PRIMARY_ORIGINS:
            return "medium"
        return "low"

    def provenance_label(self) -> str:
        origins = set(self.origins_for_primary())
        if ORIGIN_PRODUCTION_SOURCE in origins:
            return ORIGIN_PRODUCTION_SOURCE
        if ORIGIN_CONFIGURATION in origins:
            return ORIGIN_CONFIGURATION
        if ORIGIN_PRODUCTION_DEPENDENCY in origins:
            return ORIGIN_PRODUCTION_DEPENDENCY
        return "secondary"

    def ranked_files(self, primary_only: bool = True, limit: int = 8) -> List[str]:
        file_best_rank: Dict[str, int] = {}
        allowed_names = set(self.primary_technologies()) if primary_only else set(self._items.keys())
        for name in allowed_names:
            for fpath, origin in self._items[name]["files"].items():
                if primary_only and origin not in PRIMARY_ORIGINS:
                    continue
                rank = ORIGIN_PRIORITY.get(origin, 99)
                if fpath not in file_best_rank or rank < file_best_rank[fpath]:
                    file_best_rank[fpath] = rank

        ordered = sorted(
            file_best_rank.keys(),
            key=lambda p: (file_best_rank[p], p.count("/"), p),
        )
        return ordered[:limit]


class ArchitectureAnalyzer:
    """
    Deterministic, evidence-driven architecture extractor.
    Classifies repository provenance (production, config, tests, docs, dev),
    detects repository type and entrypoints accurately, and emits only
    evidence-backed components and verified relationships.
    """

    FRONTEND_PACKAGES = {
        "react": "React",
        "react-dom": "React",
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
        "@trpc/server": "tRPC Server",
        "@apollo/server": "Apollo GraphQL Server",
    }

    CLIENT_RPC_PACKAGES = {
        "@trpc/client": "tRPC Client",
        "@trpc/react-query": "tRPC React",
        "@trpc/next": "tRPC Next.js",
        "graphql-request": "GraphQL Client",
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

    CLI_PACKAGES = {
        "click",
        "typer",
        "commander",
        "yargs",
        "clap",
        "cobra",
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

    def _detect_repository_type(
        self,
        prod_files: List[str],
        manifest_meta: Dict[str, Any],
        backend_tracker: _TechEvidenceTracker,
        frontend_tracker: _TechEvidenceTracker,
        has_server_runtime_signal: bool,
        has_cli_signal: bool,
        sub_manifests: List[str],
    ) -> str:
        if manifest_meta.get("has_workspaces") or len(sub_manifests) >= 2:
            return "monorepo"

        has_backend_prod = backend_tracker.has_primary_evidence()
        has_frontend_prod = frontend_tracker.has_primary_evidence()
        has_build_pkg = bool(
            manifest_meta.get("has_build_system")
            or manifest_meta.get("has_exports")
            or manifest_meta.get("setup_py")
        )
        has_package_init = any(
            p.endswith("/__init__.py") and p.count("/") <= 2 for p in prod_files
        )

        # Library/framework packages (e.g. FastAPI, MarkupSafe) define build metadata/package
        # layout without instantiating an application server entrypoint in production source.
        if (has_build_pkg or has_package_init) and not has_server_runtime_signal and not has_frontend_prod:
            if has_cli_signal and not has_backend_prod:
                return "cli"
            return "library"

        if has_build_pkg and (has_server_runtime_signal or has_frontend_prod):
            return "mixed"

        if has_server_runtime_signal or has_backend_prod or has_frontend_prod:
            return "application"

        if has_cli_signal:
            return "cli"

        return "unknown"

    def _detect_entrypoint(
        self,
        repo_type: str,
        prod_files: List[str],
        prod_file_contents: Dict[str, str],
        manifest_meta: Dict[str, Any],
    ) -> Optional[str]:
        prod_set = set(prod_files)

        # 1. Explicit manifest main / bin / start script target
        for candidate in manifest_meta.get("explicit_targets", []):
            norm = candidate.lstrip("./")
            if norm in prod_set:
                return norm

        # 2. Console script target mapping (e.g. "pkg.cli:main" -> "pkg/cli.py")
        for script_target in manifest_meta.get("py_scripts", []):
            mod_part = script_target.split(":", 1)[0].strip().replace(".", "/")
            for ext_candidate in (f"{mod_part}.py", f"src/{mod_part}.py", f"{mod_part}/__init__.py"):
                if ext_candidate in prod_set:
                    return ext_candidate

        # 3. Runtime server / main entrypoint in shallow production files (depth <= 2)
        runtime_scored: List[Tuple[int, str]] = []
        for path in prod_files:
            depth = path.count("/")
            basename = Path(path).name.lower()
            ext = Path(path).suffix.lower()
            content = prod_file_contents.get(path, "")
            has_bootstrap = _has_executable_server_bootstrap(content, ext)
            if repo_type != "library" and basename in self.ENTRYPOINT_NAMES and depth <= 2:
                score = (0 if has_bootstrap else 2) + depth
                runtime_scored.append((score, path))
            elif has_bootstrap and depth <= 2 and basename != "__init__.py":
                runtime_scored.append((3 + depth, path))

        if runtime_scored:
            runtime_scored.sort(key=lambda item: (item[0], item[1]))
            return runtime_scored[0][1]

        # 4. Library package entrypoint (e.g. fastapi/__init__.py or src/pkg/__init__.py)
        if repo_type in ("library", "mixed"):
            init_candidates = sorted(
                (p for p in prod_files if p.endswith("/__init__.py") and p.count("/") <= 2),
                key=lambda p: (p.count("/"), len(p), p),
            )
            if init_candidates:
                return f"{init_candidates[0]} (package)"

            js_entries = sorted(
                (
                    p
                    for p in prod_files
                    if Path(p).name.lower() in ("index.ts", "index.js", "mod.rs", "lib.rs")
                    and p.count("/") <= 1
                ),
                key=lambda p: (p.count("/"), p),
            )
            if js_entries:
                return f"{js_entries[0]} (package)"

        return None

    def _build_workspace_architecture(
        self,
        files: List[Dict[str, Any]],
        repo_name: str,
        workspace_roots: List[str],
        workspace_meta: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Builds a granular workspace-aware monorepo graph preserving individual package
        boundaries, per-package technologies/entrypoints, and typed inter-package edges
        (runtime, type_only, configuration, development, inferred).
        """
        workspace_set = set(workspace_roots)
        referenced_runtime_paths = _collect_referenced_runtime_paths(files)

        root_prog_langs: Set[str] = set()
        root_config_files: List[str] = []
        root_prod_files: List[str] = []
        root_non_ws_modules: Dict[str, List[str]] = {}
        root_non_ws_langs: Dict[str, Set[str]] = {}
        pkg_buckets: Dict[str, List[Dict[str, Any]]] = {r: [] for r in workspace_roots}

        for f in files:
            rel_path = str(f.get("file_path", "")).replace("\\", "/").strip("/")
            if not rel_path:
                continue
            ws_owner = _longest_workspace_root(rel_path, workspace_set)
            if ws_owner is not None:
                pkg_buckets[ws_owner].append(f)
            else:
                file_origin = classify_file_origin(rel_path, referenced_runtime_paths, workspace_set)
                lang = f.get("language")
                if lang in PROGRAMMING_LANGUAGES and file_origin in (ORIGIN_PRODUCTION_SOURCE, ORIGIN_CONFIGURATION):
                    root_prog_langs.add(lang)
                if file_origin == ORIGIN_PRODUCTION_SOURCE:
                    root_prod_files.append(rel_path)
                    parts = [p for p in rel_path.split("/") if p]
                    top_dir = parts[0] if len(parts) > 1 else None
                    if (
                        top_dir
                        and top_dir not in IGNORED_TOP_DIRS
                        and top_dir.lower() not in TEST_DIR_NAMES
                        and top_dir.lower() not in DOC_DIR_NAMES
                        and (top_dir.lower() not in TOOLING_DIR_NAMES or rel_path in referenced_runtime_paths)
                    ):
                        root_non_ws_modules.setdefault(top_dir, []).append(rel_path)
                        if lang in PROGRAMMING_LANGUAGES:
                            root_non_ws_langs.setdefault(top_dir, set()).add(lang)
                elif file_origin == ORIGIN_CONFIGURATION:
                    root_config_files.append(rel_path)

        # Analyze each evidenced workspace package independently
        pkg_profiles: Dict[str, Dict[str, Any]] = {}
        pkg_by_name: Dict[str, str] = {}

        for ws_root in workspace_roots:
            bucket = pkg_buckets[ws_root]
            if not bucket:
                continue

            slug = re.sub(r"[^a-z0-9]+", "-", ws_root.lower()).strip("-") or "pkg"
            pkg_id = f"node-pkg-{slug}"

            pkg_name: Optional[str] = None
            pkg_langs: Set[str] = set()
            pkg_prod_files: List[str] = []
            pkg_config_files: List[str] = []
            pkg_prod_contents: Dict[str, str] = {}

            declared_prod_deps: List[str] = []
            declared_dev_deps: List[str] = []
            explicit_targets: List[str] = []
            py_scripts: List[str] = []
            tsconfig_extends: List[str] = []
            has_server_bootstrap = False
            has_ui_files = False

            fe_tracker = _TechEvidenceTracker()
            be_tracker = _TechEvidenceTracker()
            client_tracker = _TechEvidenceTracker()
            db_tracker = _TechEvidenceTracker()
            ai_tracker = _TechEvidenceTracker()
            ext_tracker = _TechEvidenceTracker()

            parsed_ts_js_imports: List[Tuple[str, str, bool]] = []  # (file_path, specifier, is_type_only)
            parsed_other_imports: List[Tuple[str, str]] = []  # (file_path, specifier)

            # Collect manifest + source records scoped exclusively to ws_root
            for f in bucket:
                rel_path = str(f.get("file_path", "")).replace("\\", "/").strip("/")
                content = f.get("content") or ""
                lang = f.get("language")
                file_origin = classify_file_origin(rel_path, referenced_runtime_paths, workspace_set)

                if lang in PROGRAMMING_LANGUAGES and file_origin in (ORIGIN_PRODUCTION_SOURCE, ORIGIN_CONFIGURATION):
                    pkg_langs.add(lang)
                    root_prog_langs.add(lang)

                basename = Path(rel_path).name.lower()
                ext = Path(rel_path).suffix.lower()

                if file_origin == ORIGIN_PRODUCTION_SOURCE:
                    pkg_prod_files.append(rel_path)
                    if content:
                        pkg_prod_contents[rel_path] = content
                elif file_origin == ORIGIN_CONFIGURATION:
                    pkg_config_files.append(rel_path)

                if basename == "package.json":
                    p_deps, d_deps, meta = _parse_package_json(content)
                    if isinstance(meta.get("name"), str) and meta["name"].strip():
                        pkg_name = meta["name"].strip()
                    declared_prod_deps.extend(sorted(p_deps))
                    declared_dev_deps.extend(sorted(d_deps))
                    for dep in p_deps:
                        if dep in self.FRONTEND_PACKAGES:
                            fe_tracker.record(self.FRONTEND_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                        if dep in self.BACKEND_PACKAGES:
                            be_tracker.record(self.BACKEND_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                        if dep in self.CLIENT_RPC_PACKAGES:
                            client_tracker.record(self.CLIENT_RPC_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                        if dep in self.DATABASE_PACKAGES:
                            db_tracker.record(self.DATABASE_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                        if dep in self.AI_PACKAGES:
                            ai_tracker.record(self.AI_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                        if dep in self.EXTERNAL_PACKAGES:
                            ext_tracker.record(self.EXTERNAL_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)

                    # Prioritize source entrypoints (`types` if .ts/.js, scripts, then `main` if not compiled dist/)
                    types_target = meta.get("types") or meta.get("typings")
                    if isinstance(types_target, str) and not types_target.endswith(".d.ts"):
                        explicit_targets.append(f"{ws_root}/{types_target.lstrip('./')}")
                    if isinstance(meta.get("main"), str):
                        explicit_targets.append(f"{ws_root}/{meta['main'].lstrip('./')}")
                    if isinstance(meta.get("scripts"), dict):
                        for sk in ("dev:tsx", "start", "dev"):
                            scmd = str(meta["scripts"].get(sk) or "")
                            m = re.search(r"(?:node|nodemon|ts-node|tsx)\s+(?:watch\s+)?([A-Za-z0-9_.\-/]+)", scmd)
                            if m:
                                explicit_targets.append(f"{ws_root}/{m.group(1).lstrip('./')}")
                elif basename == "pyproject.toml":
                    p_deps, o_deps, d_deps, meta = _parse_pyproject_toml(content)
                    if tomllib is not None:
                        try:
                            tdata = tomllib.loads(content)
                            tname = (tdata.get("project") or {}).get("name") or ((tdata.get("tool") or {}).get("poetry") or {}).get("name")
                            if isinstance(tname, str) and tname.strip():
                                pkg_name = tname.strip()
                        except Exception:
                            pass
                    declared_prod_deps.extend(sorted(p_deps | o_deps))
                    declared_dev_deps.extend(sorted(d_deps))
                    if meta.get("scripts"):
                        py_scripts.extend(str(v) for v in meta["scripts"].values() if isinstance(v, str))
                    for dep in (p_deps | o_deps):
                        if dep in self.FRONTEND_PACKAGES:
                            fe_tracker.record(self.FRONTEND_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                        if dep in self.BACKEND_PACKAGES:
                            be_tracker.record(self.BACKEND_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                        if dep in self.DATABASE_PACKAGES:
                            db_tracker.record(self.DATABASE_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                        if dep in self.AI_PACKAGES:
                            ai_tracker.record(self.AI_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                        if dep in self.EXTERNAL_PACKAGES:
                            ext_tracker.record(self.EXTERNAL_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                elif basename.startswith("requirements") and ext == ".txt":
                    req_origin = ORIGIN_DEV_DEPENDENCY if file_origin == ORIGIN_DEV_DEPENDENCY else ORIGIN_PRODUCTION_DEPENDENCY
                    for line in content.splitlines():
                        dep = _strip_version_spec(line)
                        if dep:
                            if req_origin == ORIGIN_PRODUCTION_DEPENDENCY:
                                declared_prod_deps.append(dep)
                                if dep in self.BACKEND_PACKAGES:
                                    be_tracker.record(self.BACKEND_PACKAGES[dep], rel_path, dep_origin := ORIGIN_PRODUCTION_DEPENDENCY)
                                if dep in self.DATABASE_PACKAGES:
                                    db_tracker.record(self.DATABASE_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                                if dep in self.AI_PACKAGES:
                                    ai_tracker.record(self.AI_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                                if dep in self.EXTERNAL_PACKAGES:
                                    ext_tracker.record(self.EXTERNAL_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                            else:
                                declared_dev_deps.append(dep)
                elif basename == "cargo.toml":
                    p_deps, d_deps = _parse_cargo_workspace_members(content)
                    # Parse regular [dependencies] / [package].name
                    c_prod, c_dev = _parse_cargo_toml(content)
                    declared_prod_deps.extend(sorted(c_prod))
                    declared_dev_deps.extend(sorted(c_dev))
                    m_name = re.search(r'^\s*name\s*=\s*["\']([^"\']+)["\']', content, re.MULTILINE)
                    if m_name:
                        pkg_name = m_name.group(1).strip()
                    for dep in c_prod:
                        if dep in self.BACKEND_PACKAGES:
                            be_tracker.record(self.BACKEND_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                        if dep in self.DATABASE_PACKAGES:
                            db_tracker.record(self.DATABASE_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                elif basename == "go.mod":
                    m_mod = re.search(r"^\s*module\s+([^\s]+)", content, re.MULTILINE)
                    if m_mod:
                        pkg_name = m_mod.group(1).strip()
                    for dep in _parse_go_mod(content):
                        declared_prod_deps.append(dep)
                        if dep in self.BACKEND_PACKAGES:
                            be_tracker.record(self.BACKEND_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                        if dep in self.DATABASE_PACKAGES:
                            db_tracker.record(self.DATABASE_PACKAGES[dep], rel_path, ORIGIN_PRODUCTION_DEPENDENCY)
                elif basename.startswith("tsconfig") and ext == ".json":
                    try:
                        tsc_data = json.loads(content)
                        ext_val = tsc_data.get("extends") if isinstance(tsc_data, dict) else None
                        if isinstance(ext_val, str) and ext_val.strip():
                            tsconfig_extends.append(ext_val.strip())
                        elif isinstance(ext_val, list):
                            tsconfig_extends.extend(str(v).strip() for v in ext_val if isinstance(v, str))
                    except Exception:
                        m_ext = re.search(r'"extends"\s*:\s*"([^"]+)"', content)
                        if m_ext:
                            tsconfig_extends.append(m_ext.group(1).strip())

                # Source file analysis within package boundaries
                if file_origin == ORIGIN_PRODUCTION_SOURCE:
                    if ext in (".tsx", ".jsx", ".vue", ".svelte", ".html", ".ejs", ".pug", ".hbs", ".swig"):
                        has_ui_files = True
                    if content and ext in CODE_EXTENSIONS:
                        if _has_executable_server_bootstrap(content, ext):
                            has_server_bootstrap = True
                        if ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"):
                            cleaned = _strip_js_comments(content, keep_strings=False)
                            if re.search(r"(?:http\.)?createServer\s*\(|\bcreateHTTPServer\s*\(", cleaned):
                                be_tracker.record("Node.js HTTP Server", rel_path, file_origin)
                            for spec, is_type in _extract_ts_js_imports_detailed(content):
                                parsed_ts_js_imports.append((rel_path, spec, is_type))
                                if not spec.startswith("."):
                                    pkg_key = "/".join(spec.split("/")[:2]).lower() if spec.startswith("@") and "/" in spec else spec.split("/")[0].lower()
                                    origin_use = ORIGIN_PRODUCTION_SOURCE if not is_type else ORIGIN_OPTIONAL_DEPENDENCY
                                    if pkg_key in self.FRONTEND_PACKAGES:
                                        fe_tracker.record(self.FRONTEND_PACKAGES[pkg_key], rel_path, origin_use)
                                    if pkg_key in self.BACKEND_PACKAGES:
                                        be_tracker.record(self.BACKEND_PACKAGES[pkg_key], rel_path, origin_use)
                                    if pkg_key in self.CLIENT_RPC_PACKAGES:
                                        client_tracker.record(self.CLIENT_RPC_PACKAGES[pkg_key], rel_path, origin_use)
                                    if pkg_key in self.DATABASE_PACKAGES:
                                        db_tracker.record(self.DATABASE_PACKAGES[pkg_key], rel_path, origin_use)
                                    if pkg_key in self.AI_PACKAGES:
                                        ai_tracker.record(self.AI_PACKAGES[pkg_key], rel_path, origin_use)
                                    if pkg_key in self.EXTERNAL_PACKAGES:
                                        ext_tracker.record(self.EXTERNAL_PACKAGES[pkg_key], rel_path, origin_use)
                        else:
                            mods, _rels = _extract_imports(content, ext)
                            for mod in mods:
                                parsed_other_imports.append((rel_path, mod))
                                if mod in self.FRONTEND_PACKAGES:
                                    fe_tracker.record(self.FRONTEND_PACKAGES[mod], rel_path, file_origin)
                                if mod in self.BACKEND_PACKAGES:
                                    be_tracker.record(self.BACKEND_PACKAGES[mod], rel_path, file_origin)
                                if mod in self.DATABASE_PACKAGES:
                                    db_tracker.record(self.DATABASE_PACKAGES[mod], rel_path, file_origin)
                                if mod in self.AI_PACKAGES:
                                    ai_tracker.record(self.AI_PACKAGES[mod], rel_path, file_origin)
                                if mod in self.EXTERNAL_PACKAGES:
                                    ext_tracker.record(self.EXTERNAL_PACKAGES[mod], rel_path, file_origin)

            # Determine if this workspace package is config-only (e.g. @acme/tsconfig)
            is_config_pkg = (
                len(pkg_prod_files) == 0
                and len(pkg_config_files) > 0
            )
            if is_config_pkg and any("tsconfig" in p.lower() for p in pkg_config_files) or (pkg_name and "tsconfig" in pkg_name.lower() and not pkg_prod_files):
                config_techs = ["TypeScript Config"]
            elif is_config_pkg:
                config_techs = ["Configuration"]
            else:
                config_techs = []

            pkg_frameworks = _dedupe_preserve_order(
                be_tracker.primary_technologies()
                + client_tracker.primary_technologies()
                + fe_tracker.primary_technologies()
                + db_tracker.primary_technologies()
                + ai_tracker.primary_technologies()
                + ext_tracker.primary_technologies()
                + config_techs,
                limit=8,
            )
            pkg_technologies = _dedupe_preserve_order(
                sorted(pkg_langs) + pkg_frameworks,
                limit=8,
            )

            # Pick package entrypoint from package source + config files
            pkg_prod_set = set(pkg_prod_files)
            pkg_all_set = set(pkg_prod_files + pkg_config_files)
            pkg_entrypoint: Optional[str] = None
            for cand in explicit_targets:
                norm_cand = posixpath.normpath(cand).lstrip("./")
                if norm_cand in pkg_prod_set:
                    pkg_entrypoint = norm_cand
                    break
            if not pkg_entrypoint:
                rel_ordered = sorted(
                    pkg_prod_files,
                    key=lambda p: (
                        0 if Path(p).name.lower() in self.ENTRYPOINT_NAMES else 1,
                        p.count("/"),
                        p,
                    ),
                )
                if rel_ordered:
                    pkg_entrypoint = rel_ordered[0]
                elif pkg_config_files:
                    pkg_entrypoint = sorted(pkg_config_files, key=lambda p: (p.count("/"), p))[0]

            # Honest role classification (do NOT infer browser UI on a client package or DB on server)
            if is_config_pkg:
                role = "Shared Config"
                icon = "Layers"
            elif be_tracker.has_primary_evidence() or has_server_bootstrap:
                role = "Server"
                icon = "Server"
            elif fe_tracker.has_primary_evidence() or has_ui_files:
                role = "Frontend App"
                icon = "Layout"
            elif client_tracker.has_primary_evidence():
                role = "Client"
                icon = "Package"
            else:
                role = "Package"
                icon = "Package"

            display_name = pkg_name or ws_root
            tech_note = f" Stack: {', '.join(pkg_technologies)}." if pkg_technologies else ""
            entry_note = f" Entrypoint: {pkg_entrypoint}." if pkg_entrypoint else ""
            role_desc = (
                f"{role} workspace package '{display_name}' at '{ws_root}/' "
                f"({len(pkg_prod_files)} source file(s), {len(pkg_config_files)} config file(s))."
                f"{tech_note}{entry_note}"
            )

            ranked_pkg_files = _dedupe_preserve_order(
                ([pkg_entrypoint] if pkg_entrypoint else [])
                + sorted(pkg_prod_files, key=lambda p: (p.count("/"), p))
                + sorted(pkg_config_files, key=lambda p: (p.count("/"), p)),
                limit=8,
            )

            origins_used = [
                o
                for o in (
                    ORIGIN_PRODUCTION_SOURCE if pkg_prod_files else None,
                    ORIGIN_CONFIGURATION if pkg_config_files else None,
                    ORIGIN_PRODUCTION_DEPENDENCY if declared_prod_deps else None,
                )
                if o
            ]

            pkg_profiles[ws_root] = {
                "id": pkg_id,
                "package_name": display_name,
                "package_path": ws_root,
                "role": role,
                "icon": icon,
                "is_config_pkg": is_config_pkg,
                "is_server": role == "Server",
                "technologies": pkg_technologies,
                "entrypoint": pkg_entrypoint,
                "files": ranked_pkg_files,
                "dependencies": _dedupe_preserve_order(declared_prod_deps, limit=25),
                "dev_dependencies": _dedupe_preserve_order(declared_dev_deps, limit=25),
                "tsconfig_extends": tsconfig_extends,
                "parsed_ts_js_imports": parsed_ts_js_imports,
                "parsed_other_imports": parsed_other_imports,
                "db_techs": db_tracker.primary_technologies(),
                "ai_techs": ai_tracker.primary_technologies(),
                "ext_techs": ext_tracker.primary_technologies(),
                "db_files": db_tracker.ranked_files(primary_only=True, limit=6),
                "ai_files": ai_tracker.ranked_files(primary_only=True, limit=6),
                "ext_files": ext_tracker.ranked_files(primary_only=True, limit=6),
                "description": role_desc,
                "confidence": "high" if (pkg_prod_files or pkg_config_files) else "medium",
                "provenance": ORIGIN_PRODUCTION_SOURCE if pkg_prod_files else ORIGIN_CONFIGURATION,
                "evidence_origins": origins_used,
            }

            if pkg_name:
                pkg_by_name[pkg_name.lower()] = ws_root
            pkg_by_name[ws_root.lower()] = ws_root

        # Pick monorepo-level representative entrypoint if a runtime/server workspace exists
        monorepo_entrypoint: Optional[str] = None
        for ws_root in workspace_roots:
            prof = pkg_profiles.get(ws_root)
            if prof and prof["is_server"] and prof["entrypoint"]:
                monorepo_entrypoint = prof["entrypoint"]
                break
        if not monorepo_entrypoint:
            for ws_root in workspace_roots:
                prof = pkg_profiles.get(ws_root)
                if prof and prof["role"] in ("Frontend App", "Client", "Package") and prof["entrypoint"]:
                    monorepo_entrypoint = prof["entrypoint"]
                    break

        ws_managers = workspace_meta.get("workspace_managers") or []
        core_techs = _dedupe_preserve_order(
            sorted(root_prog_langs) + ws_managers,
            limit=8,
        )
        meaningful_root_configs = [
            p
            for p in root_config_files
            if Path(p).name.lower() in ARCHITECTURAL_CONFIG_FILENAMES
            or p.lower().startswith("tsconfig")
        ]
        core_files = _dedupe_preserve_order(
            sorted(meaningful_root_configs, key=lambda p: (p.count("/"), p))
            + ([monorepo_entrypoint] if monorepo_entrypoint else []),
            limit=8,
        )

        nodes: List[Dict[str, Any]] = [
            {
                "id": "node-entry",
                "type": "customNode",
                "data": {
                    "label": f"{repo_name} (Monorepo)",
                    "category": "core",
                    "description": (
                        f"Monorepo containing {len(pkg_profiles)} evidenced workspace package(s)"
                        f"{' managed via ' + ', '.join(ws_managers) if ws_managers else ''}. "
                        f"Languages: {', '.join(sorted(root_prog_langs)) or 'source files'}."
                    ),
                    "icon": "Layers",
                    "technologies": core_techs,
                    "files": core_files,
                    "entrypoint": monorepo_entrypoint,
                    "confidence": "high",
                    "provenance": ORIGIN_CONFIGURATION if meaningful_root_configs else ORIGIN_PRODUCTION_SOURCE,
                    "evidence_origins": [o for o in (ORIGIN_CONFIGURATION if meaningful_root_configs else None, ORIGIN_PRODUCTION_SOURCE if root_prog_langs else None) if o],
                },
                "position": {"x": 350, "y": 50},
            }
        ]
        edges: List[Dict[str, Any]] = []

        # Emit one node per evidenced workspace package
        for idx, ws_root in enumerate(workspace_roots):
            prof = pkg_profiles.get(ws_root)
            if not prof:
                continue
            nodes.append({
                "id": prof["id"],
                "type": "customNode",
                "data": {
                    "label": prof["package_name"],
                    "category": "package",
                    "description": prof["description"],
                    "icon": prof["icon"],
                    "technologies": prof["technologies"],
                    "files": prof["files"],
                    "package_name": prof["package_name"],
                    "package_path": prof["package_path"],
                    "entrypoint": prof["entrypoint"],
                    "dependencies": prof["dependencies"],
                    "dev_dependencies": prof["dev_dependencies"],
                    "confidence": prof["confidence"],
                    "provenance": prof["provenance"],
                    "evidence_origins": prof["evidence_origins"],
                },
                "position": {"x": 100 + idx * 240, "y": 240},
            })
            edges.append({
                "id": f"edge-entry-{prof['id']}",
                "source": "node-entry",
                "target": prof["id"],
                "label": f"workspace: {prof['package_path']}",
                "relationship_type": "workspace",
            })

        def _match_internal_specifier(spec: str, current_file: str, src_ws: str) -> Optional[str]:
            if spec.startswith("."):
                resolved = posixpath.normpath(posixpath.join(posixpath.dirname(current_file), spec))
                target_ws = _longest_workspace_root(resolved, workspace_set)
                if target_ws and target_ws != src_ws:
                    return target_ws
                return None

            low = spec.lower()
            if low in pkg_by_name and pkg_by_name[low] != src_ws:
                return pkg_by_name[low]
            # Handle subpath imports like `@acme/tsconfig/node24.json` or `@acme/shared/utils`
            if low.startswith("@"):
                parts = low.split("/")
                if len(parts) >= 2:
                    scoped = "/".join(parts[:2])
                    if scoped in pkg_by_name and pkg_by_name[scoped] != src_ws:
                        return pkg_by_name[scoped]
            else:
                head = low.split("/", 1)[0]
                if head in pkg_by_name and pkg_by_name[head] != src_ws:
                    return pkg_by_name[head]
            return None

        # Resolve inter-package relationships (strictly typed)
        for src_ws in workspace_roots:
            src_prof = pkg_profiles.get(src_ws)
            if not src_prof:
                continue

            relations: Dict[str, Dict[str, Any]] = {}

            def _rel(dst_ws: str) -> Dict[str, Any]:
                return relations.setdefault(
                    dst_ws,
                    {
                        "has_runtime": False,
                        "has_type_only": False,
                        "config_labels": [],
                        "has_dev_dep": False,
                        "has_prod_dep": False,
                    },
                )

            for file_path, spec, is_type in src_prof["parsed_ts_js_imports"]:
                dst_ws = _match_internal_specifier(spec, file_path, src_ws)
                if dst_ws:
                    if is_type:
                        _rel(dst_ws)["has_type_only"] = True
                    else:
                        _rel(dst_ws)["has_runtime"] = True

            for file_path, mod in src_prof["parsed_other_imports"]:
                dst_ws = _match_internal_specifier(mod, file_path, src_ws)
                if dst_ws:
                    _rel(dst_ws)["has_runtime"] = True

            for ext_ref in src_prof["tsconfig_extends"]:
                dst_ws = _match_internal_specifier(ext_ref, f"{src_ws}/tsconfig.json", src_ws)
                if dst_ws:
                    _rel(dst_ws)["config_labels"].append("tsconfig extends")

            for dep in src_prof["dependencies"]:
                dst_ws = _match_internal_specifier(dep, f"{src_ws}/package.json", src_ws)
                if dst_ws:
                    _rel(dst_ws)["has_prod_dep"] = True

            for dep in src_prof["dev_dependencies"]:
                dst_ws = _match_internal_specifier(dep, f"{src_ws}/package.json", src_ws)
                if dst_ws:
                    _rel(dst_ws)["has_dev_dep"] = True

            for dst_ws in sorted(relations.keys()):
                dst_prof = pkg_profiles.get(dst_ws)
                if not dst_prof:
                    continue
                r = relations[dst_ws]
                if r["has_runtime"]:
                    rel_type = "runtime"
                    edge_label = "runtime import"
                elif r["has_type_only"]:
                    rel_type = "type_only"
                    edge_label = "type-only import"
                elif r["config_labels"]:
                    rel_type = "configuration"
                    edge_label = r["config_labels"][0]
                elif dst_prof["is_config_pkg"] and (r["has_prod_dep"] or r["has_dev_dep"]):
                    rel_type = "configuration"
                    edge_label = "shared config"
                elif r["has_dev_dep"]:
                    rel_type = "development"
                    edge_label = "devDependency"
                elif r["has_prod_dep"]:
                    rel_type = "inferred"
                    edge_label = "workspace dependency"
                else:
                    continue

                edges.append({
                    "id": f"edge-{src_prof['id']}-{dst_prof['id']}",
                    "source": src_prof["id"],
                    "target": dst_prof["id"],
                    "label": edge_label,
                    "relationship_type": rel_type,
                })

        # Cross-cutting infrastructure (DB / AI / External) ONLY when genuinely evidenced
        agg_db_techs = _dedupe_preserve_order(
            [t for p in pkg_profiles.values() for t in p["db_techs"]], limit=8
        )
        if agg_db_techs:
            db_files = _dedupe_preserve_order(
                [f for p in pkg_profiles.values() for f in p["db_files"]], limit=8
            )
            nodes.append({
                "id": "node-db",
                "type": "customNode",
                "data": {
                    "label": f"Data Store ({', '.join(agg_db_techs[:4])})",
                    "category": "database",
                    "description": f"Evidenced persistence layer using {', '.join(agg_db_techs)}.",
                    "icon": "Database",
                    "technologies": agg_db_techs,
                    "files": db_files,
                    "confidence": "high",
                    "provenance": ORIGIN_PRODUCTION_DEPENDENCY,
                    "evidence_origins": [ORIGIN_PRODUCTION_DEPENDENCY],
                },
                "position": {"x": 500, "y": 420},
            })
            for prof in pkg_profiles.values():
                if prof["db_techs"]:
                    edges.append({
                        "id": f"edge-{prof['id']}-db",
                        "source": prof["id"],
                        "target": "node-db",
                        "label": ", ".join(prof["db_techs"][:3]),
                        "relationship_type": "runtime",
                    })

        agg_ai_techs = _dedupe_preserve_order(
            [t for p in pkg_profiles.values() for t in p["ai_techs"]], limit=8
        )
        if agg_ai_techs:
            ai_files = _dedupe_preserve_order(
                [f for p in pkg_profiles.values() for f in p["ai_files"]], limit=8
            )
            nodes.append({
                "id": "node-ai",
                "type": "customNode",
                "data": {
                    "label": f"AI / ML Integration ({', '.join(agg_ai_techs[:4])})",
                    "category": "ai",
                    "description": f"Evidenced AI/LLM dependencies: {', '.join(agg_ai_techs)}.",
                    "icon": "Sparkles",
                    "technologies": agg_ai_techs,
                    "files": ai_files,
                    "confidence": "high",
                    "provenance": ORIGIN_PRODUCTION_DEPENDENCY,
                    "evidence_origins": [ORIGIN_PRODUCTION_DEPENDENCY],
                },
                "position": {"x": 260, "y": 420},
            })
            for prof in pkg_profiles.values():
                if prof["ai_techs"]:
                    edges.append({
                        "id": f"edge-{prof['id']}-ai",
                        "source": prof["id"],
                        "target": "node-ai",
                        "label": ", ".join(prof["ai_techs"][:3]),
                        "relationship_type": "runtime",
                    })

        agg_ext_techs = _dedupe_preserve_order(
            [t for p in pkg_profiles.values() for t in p["ext_techs"]], limit=8
        )
        if agg_ext_techs:
            ext_files = _dedupe_preserve_order(
                [f for p in pkg_profiles.values() for f in p["ext_files"]], limit=8
            )
            nodes.append({
                "id": "node-external",
                "type": "customNode",
                "data": {
                    "label": f"External Services ({', '.join(agg_ext_techs[:4])})",
                    "category": "external",
                    "description": f"Evidenced external APIs/SDKs: {', '.join(agg_ext_techs)}.",
                    "icon": "Layers",
                    "technologies": agg_ext_techs,
                    "files": ext_files,
                    "confidence": "high",
                    "provenance": ORIGIN_PRODUCTION_DEPENDENCY,
                    "evidence_origins": [ORIGIN_PRODUCTION_DEPENDENCY],
                },
                "position": {"x": 740, "y": 420},
            })
            for prof in pkg_profiles.values():
                if prof["ext_techs"]:
                    edges.append({
                        "id": f"edge-{prof['id']}-external",
                        "source": prof["id"],
                        "target": "node-external",
                        "label": ", ".join(prof["ext_techs"][:3]),
                        "relationship_type": "runtime",
                    })

        # Only include non-workspace modules if standalone production code dirs exist outside workspaces
        non_ws_selected = [
            (mod, paths)
            for mod, paths in sorted(root_non_ws_modules.items(), key=lambda kv: (-len(kv[1]), kv[0]))
            if any(p.lower().endswith(CODE_EXTENSIONS + (".html", ".ejs", ".swig", ".sql")) for p in paths)
        ][:4]
        for idx, (mod, paths) in enumerate(non_ws_selected):
            mod_id = f"node-mod-{mod}"
            ordered_paths = sorted(paths, key=lambda p: (p.count("/"), p))
            nodes.append({
                "id": mod_id,
                "type": "customNode",
                "data": {
                    "label": f"Module: {mod}/",
                    "category": "module",
                    "description": f"{len(paths)} standalone production file(s) under '{mod}/'.",
                    "icon": "Folder",
                    "technologies": sorted(root_non_ws_langs.get(mod, set())),
                    "files": _dedupe_preserve_order(ordered_paths, limit=8),
                    "confidence": "high",
                    "provenance": ORIGIN_PRODUCTION_SOURCE,
                    "evidence_origins": [ORIGIN_PRODUCTION_SOURCE],
                },
                "position": {"x": 100 + idx * 210, "y": 530},
            })
            edges.append({
                "id": f"edge-entry-{mod}",
                "source": "node-entry",
                "target": mod_id,
                "label": f"{len(paths)} file" if len(paths) == 1 else f"{len(paths)} files",
                "relationship_type": "verified",
            })

        return {
            "repository_name": repo_name,
            "repository_type": "monorepo",
            "entrypoint": monorepo_entrypoint or "Not confidently identified",
            "analysis_version": 4,
            "total_nodes": len(nodes),
            "total_edges": len(edges),
            "nodes": nodes,
            "edges": edges,
        }

    def analyze_indexed_files(
        self, files: List[Dict[str, Any]], repo_name: str
    ) -> Dict[str, Any]:
        workspace_roots, workspace_meta = _discover_workspaces(files)
        if workspace_roots:
            return self._build_workspace_architecture(
                files=files,
                repo_name=repo_name,
                workspace_roots=workspace_roots,
                workspace_meta=workspace_meta,
            )
        prog_languages: Set[str] = set()
        descriptor_languages: Set[str] = set()

        prod_files: List[str] = []
        prod_file_contents: Dict[str, str] = {}
        config_files: List[str] = []
        sub_manifests: List[str] = []
        manifest_meta: Dict[str, Any] = {
            "explicit_targets": [],
            "py_scripts": [],
            "has_build_system": False,
            "has_exports": False,
            "setup_py": False,
            "has_workspaces": False,
        }

        declared_dep_entries: List[Tuple[str, str, str]] = []  # (pkg, file_path, origin)

        frontend_tracker = _TechEvidenceTracker()
        backend_tracker = _TechEvidenceTracker()
        db_tracker = _TechEvidenceTracker()
        ai_tracker = _TechEvidenceTracker()
        external_tracker = _TechEvidenceTracker()

        module_files: Dict[str, List[str]] = {}
        module_languages: Dict[str, Set[str]] = {}
        module_rel_imports: Dict[str, Set[str]] = {}
        tsx_jsx_prod_files: List[str] = []
        template_prod_files: List[str] = []
        route_prod_files: List[str] = []
        sql_prod_files: List[str] = []

        has_server_runtime_signal = False
        has_cli_signal = False
        app_container_signal = False

        referenced_runtime_paths = _collect_referenced_runtime_paths(files)

        for f in files:
            rel_path = str(f.get("file_path", "")).replace("\\", "/").strip("/")
            if not rel_path:
                continue

            content = f.get("content") or ""
            lang = f.get("language")
            file_origin = classify_file_origin(rel_path, referenced_runtime_paths)

            if lang in PROGRAMMING_LANGUAGES:
                # Count programming languages from production/config files when available
                if file_origin in (ORIGIN_PRODUCTION_SOURCE, ORIGIN_CONFIGURATION):
                    prog_languages.add(lang)
            elif lang and lang != "Plain Text":
                descriptor_languages.add(lang)

            lower_path = rel_path.lower()
            basename = Path(rel_path).name.lower()
            ext = Path(rel_path).suffix.lower()
            parts = [p for p in rel_path.split("/") if p]
            top_dir = parts[0] if len(parts) > 1 else None

            if file_origin == ORIGIN_PRODUCTION_SOURCE:
                prod_files.append(rel_path)
                if content:
                    prod_file_contents[rel_path] = content
                if (
                    top_dir
                    and top_dir not in IGNORED_TOP_DIRS
                    and top_dir.lower() not in TEST_DIR_NAMES
                    and top_dir.lower() not in DOC_DIR_NAMES
                    and (top_dir.lower() not in TOOLING_DIR_NAMES or rel_path in referenced_runtime_paths)
                ):
                    module_files.setdefault(top_dir, []).append(rel_path)
                    if lang in PROGRAMMING_LANGUAGES:
                        module_languages.setdefault(top_dir, set()).add(lang)
            elif file_origin == ORIGIN_CONFIGURATION:
                config_files.append(rel_path)

            # Parse manifests with strict origin tracking
            if basename == "package.json":
                if rel_path.count("/") >= 1:
                    sub_manifests.append(rel_path)
                p_deps, d_deps, meta = _parse_package_json(content)
                for dep in p_deps:
                    declared_dep_entries.append((dep, rel_path, ORIGIN_PRODUCTION_DEPENDENCY))
                for dep in d_deps:
                    declared_dep_entries.append((dep, rel_path, ORIGIN_DEV_DEPENDENCY))
                if isinstance(meta.get("main"), str):
                    manifest_meta["explicit_targets"].append(meta["main"])
                if isinstance(meta.get("bin"), str):
                    manifest_meta["explicit_targets"].append(meta["bin"])
                    has_cli_signal = True
                elif isinstance(meta.get("bin"), dict) and meta["bin"]:
                    has_cli_signal = True
                    manifest_meta["explicit_targets"].extend(
                        str(v) for v in meta["bin"].values() if isinstance(v, str)
                    )
                if meta.get("exports") or meta.get("module"):
                    manifest_meta["has_exports"] = True
                if meta.get("workspaces"):
                    manifest_meta["has_workspaces"] = True
                scripts = meta.get("scripts")
                if isinstance(scripts, dict):
                    start_cmd = str(scripts.get("start") or "")
                    if start_cmd:
                        has_server_runtime_signal = True
                        m = re.search(r"(?:node|nodemon|ts-node|tsx)\s+([A-Za-z0-9_.\-/]+)", start_cmd)
                        if m:
                            manifest_meta["explicit_targets"].append(m.group(1))
            elif basename == "pyproject.toml":
                if rel_path.count("/") >= 1:
                    sub_manifests.append(rel_path)
                p_deps, o_deps, d_deps, meta = _parse_pyproject_toml(content)
                for dep in p_deps:
                    declared_dep_entries.append((dep, rel_path, ORIGIN_PRODUCTION_DEPENDENCY))
                for dep in o_deps:
                    declared_dep_entries.append((dep, rel_path, ORIGIN_OPTIONAL_DEPENDENCY))
                for dep in d_deps:
                    declared_dep_entries.append((dep, rel_path, ORIGIN_DEV_DEPENDENCY))
                if meta.get("has_build_system"):
                    manifest_meta["has_build_system"] = True
                if meta.get("scripts"):
                    has_cli_signal = True
                    manifest_meta["py_scripts"].extend(
                        str(v) for v in meta["scripts"].values() if isinstance(v, str)
                    )
            elif basename in ("setup.py", "setup.cfg"):
                manifest_meta["setup_py"] = True
            elif basename == "pipfile":
                p_deps, o_deps, d_deps, _ = _parse_pyproject_toml(content)
                for dep in p_deps | o_deps:
                    declared_dep_entries.append((dep, rel_path, ORIGIN_PRODUCTION_DEPENDENCY))
                for dep in d_deps:
                    declared_dep_entries.append((dep, rel_path, ORIGIN_DEV_DEPENDENCY))
            elif basename.startswith("requirements") and ext == ".txt":
                req_origin = (
                    ORIGIN_DEV_DEPENDENCY
                    if file_origin == ORIGIN_DEV_DEPENDENCY
                    else ORIGIN_PRODUCTION_DEPENDENCY
                )
                for line in content.splitlines():
                    pkg = _strip_version_spec(line)
                    if pkg:
                        declared_dep_entries.append((pkg, rel_path, req_origin))
            elif basename == "cargo.toml":
                if rel_path.count("/") >= 1:
                    sub_manifests.append(rel_path)
                p_deps, d_deps = _parse_cargo_toml(content)
                for dep in p_deps:
                    declared_dep_entries.append((dep, rel_path, ORIGIN_PRODUCTION_DEPENDENCY))
                for dep in d_deps:
                    declared_dep_entries.append((dep, rel_path, ORIGIN_DEV_DEPENDENCY))
            elif basename == "go.mod":
                if rel_path.count("/") >= 1:
                    sub_manifests.append(rel_path)
                for dep in _parse_go_mod(content):
                    declared_dep_entries.append((dep, rel_path, ORIGIN_PRODUCTION_DEPENDENCY))
            elif basename in ("pnpm-workspace.yaml", "lerna.json", "nx.json", "turbo.json"):
                manifest_meta["has_workspaces"] = True
            elif basename in ("dockerfile", "procfile", "vercel.json"):
                app_container_signal = True
            elif "compose" in basename and ext in (".yml", ".yaml"):
                app_container_signal = True
                for svc_match in re.finditer(
                    r"^\s{2}([A-Za-z0-9_\-]+)\s*:", content, re.MULTILINE
                ):
                    svc = svc_match.group(1).lower()
                    if "mongo" in svc:
                        db_tracker.record("MongoDB", rel_path, ORIGIN_CONFIGURATION)
                    elif "postgres" in svc:
                        db_tracker.record("PostgreSQL", rel_path, ORIGIN_CONFIGURATION)
                    elif "mysql" in svc:
                        db_tracker.record("MySQL", rel_path, ORIGIN_CONFIGURATION)
                    elif "redis" in svc:
                        db_tracker.record("Redis", rel_path, ORIGIN_CONFIGURATION)

            # UI / route / SQL signals ONLY from production files
            if file_origin == ORIGIN_PRODUCTION_SOURCE:
                if ext in (".tsx", ".jsx", ".vue", ".svelte"):
                    tsx_jsx_prod_files.append(rel_path)
                if (
                    ext in (".html", ".ejs", ".pug", ".hbs", ".swig")
                    or "/views/" in lower_path
                    or lower_path.startswith("views/")
                    or "/templates/" in lower_path
                    or lower_path.startswith("templates/")
                ):
                    template_prod_files.append(rel_path)
                if any(
                    seg in lower_path
                    for seg in ("/routes/", "/controllers/", "/endpoints/", "routes.js", "routes.py", "router.py")
                ):
                    route_prod_files.append(rel_path)
                if ext == ".sql":
                    sql_prod_files.append(rel_path)

            # Extract imports / requires with exact file_origin
            if content and ext in CODE_EXTENSIONS:
                pkgs, rels = _extract_imports(content, ext)
                if file_origin == ORIGIN_PRODUCTION_SOURCE and top_dir in module_files:
                    module_rel_imports.setdefault(top_dir, set()).update(rels)

                if file_origin == ORIGIN_PRODUCTION_SOURCE and _has_executable_server_bootstrap(content, ext):
                    has_server_runtime_signal = True

                for pkg in pkgs:
                    if pkg in self.CLI_PACKAGES and file_origin == ORIGIN_PRODUCTION_SOURCE:
                        has_cli_signal = True
                    if pkg in self.FRONTEND_PACKAGES:
                        frontend_tracker.record(self.FRONTEND_PACKAGES[pkg], rel_path, file_origin)
                    if pkg in self.BACKEND_PACKAGES:
                        backend_tracker.record(self.BACKEND_PACKAGES[pkg], rel_path, file_origin)
                    if pkg in self.DATABASE_PACKAGES:
                        db_tracker.record(self.DATABASE_PACKAGES[pkg], rel_path, file_origin)
                    if pkg in self.AI_PACKAGES:
                        ai_tracker.record(self.AI_PACKAGES[pkg], rel_path, file_origin)
                    if pkg in self.EXTERNAL_PACKAGES:
                        external_tracker.record(self.EXTERNAL_PACKAGES[pkg], rel_path, file_origin)

                stripped_for_literals = (
                    _strip_js_comments(content, keep_strings=True)
                    if ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
                    else content
                )
                if ext == ".py":
                    try:
                        py_tree = ast.parse(content)
                        has_github_url = any(
                            isinstance(n, ast.Constant)
                            and isinstance(n.value, str)
                            and "https://api.github.com" in n.value.lower()
                            for n in ast.walk(py_tree)
                        )
                    except SyntaxError:
                        has_github_url = False
                else:
                    has_github_url = bool(
                        re.search(r"https://api\.github\.com", stripped_for_literals, re.IGNORECASE)
                    )

                if has_github_url:
                    external_tracker.record("GitHub REST API", rel_path, file_origin)
                if ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs") and re.search(
                    r"(?:http\.)?createServer\s*\(", _strip_js_comments(content, keep_strings=False)
                ):
                    backend_tracker.record("Node.js HTTP Server", rel_path, file_origin)

        # Record declared dependencies from manifests with their classified origin
        for dep, dep_path, dep_origin in declared_dep_entries:
            if dep in self.CLI_PACKAGES and dep_origin == ORIGIN_PRODUCTION_DEPENDENCY:
                has_cli_signal = True
            if dep in self.FRONTEND_PACKAGES:
                frontend_tracker.record(self.FRONTEND_PACKAGES[dep], dep_path, dep_origin)
            if dep in self.BACKEND_PACKAGES:
                backend_tracker.record(self.BACKEND_PACKAGES[dep], dep_path, dep_origin)
            if dep in self.DATABASE_PACKAGES:
                db_tracker.record(self.DATABASE_PACKAGES[dep], dep_path, dep_origin)
            if dep in self.AI_PACKAGES:
                ai_tracker.record(self.AI_PACKAGES[dep], dep_path, dep_origin)
            if dep in self.EXTERNAL_PACKAGES:
                external_tracker.record(self.EXTERNAL_PACKAGES[dep], dep_path, dep_origin)

        # Production UI / route / SQL fallbacks (strictly production_source)
        if not frontend_tracker.has_primary_evidence() and tsx_jsx_prod_files:
            frontend_tracker.record("JSX / Component UI", tsx_jsx_prod_files[0], ORIGIN_PRODUCTION_SOURCE)
        elif not frontend_tracker.has_primary_evidence() and template_prod_files:
            frontend_tracker.record("HTML / Template Views", template_prod_files[0], ORIGIN_PRODUCTION_SOURCE)

        if not backend_tracker.has_primary_evidence() and route_prod_files and (prod_files or config_files):
            backend_tracker.record("Server Routes / Controllers", route_prod_files[0], ORIGIN_PRODUCTION_SOURCE)

        if not db_tracker.has_primary_evidence() and sql_prod_files:
            db_tracker.record("SQL Schema", sql_prod_files[0], ORIGIN_PRODUCTION_SOURCE)

        if app_container_signal and not manifest_meta.get("has_build_system"):
            has_server_runtime_signal = True

        # Fallback if repo contains only non-code config/markup files
        if not prog_languages:
            for f in files:
                if f.get("language") in PROGRAMMING_LANGUAGES:
                    prog_languages.add(f["language"])

        repo_type = self._detect_repository_type(
            prod_files=prod_files,
            manifest_meta=manifest_meta,
            backend_tracker=backend_tracker,
            frontend_tracker=frontend_tracker,
            has_server_runtime_signal=has_server_runtime_signal,
            has_cli_signal=has_cli_signal,
            sub_manifests=sub_manifests,
        )

        entrypoint = self._detect_entrypoint(
            repo_type=repo_type,
            prod_files=prod_files,
            prod_file_contents=prod_file_contents,
            manifest_meta=manifest_meta,
        )
        entrypoint_display = entrypoint or "Not confidently identified"

        nodes: List[Dict[str, Any]] = []
        edges: List[Dict[str, Any]] = []

        # 1. Core Application Node
        repo_type_labels = {
            "application": "Application",
            "library": "Library / Framework",
            "monorepo": "Monorepo",
            "cli": "CLI / Tool",
            "mixed": "Library & Application",
            "unknown": "Repository",
        }
        lang_summary = ", ".join(sorted(prog_languages)[:4]) or ", ".join(sorted(descriptor_languages)[:3]) or "source files"
        primary_stack = _dedupe_preserve_order(
            backend_tracker.primary_technologies()[:2] + frontend_tracker.primary_technologies()[:2],
            limit=4,
        )
        stack_note = f" Primary stack: {', '.join(primary_stack)}." if primary_stack else ""
        entry_note = f" Entrypoint: {entrypoint_display}."

        core_technologies = _dedupe_preserve_order(
            sorted(prog_languages) + primary_stack,
            limit=8,
        )
        prod_code_files = [
            p for p in prod_files if Path(p).suffix.lower() in CODE_EXTENSIONS
        ]
        meaningful_configs = [
            p
            for p in config_files
            if Path(p).name.lower() in ARCHITECTURAL_CONFIG_FILENAMES
            or (Path(p).name.lower().startswith("requirements") and p.lower().endswith(".txt"))
        ]
        core_evidence_candidates = (
            ([entrypoint.replace(" (package)", "")] if entrypoint else [])
            + sorted(meaningful_configs, key=lambda p: (p.count("/"), p))
            + sorted(prod_code_files, key=lambda p: (p.count("/"), p))
        )
        core_files = _dedupe_preserve_order(core_evidence_candidates, limit=8)

        nodes.append({
            "id": "node-entry",
            "type": "customNode",
            "data": {
                "label": f"{repo_name} ({repo_type_labels.get(repo_type, 'Repository')})",
                "category": "core",
                "description": (
                    f"{repo_type_labels.get(repo_type, 'Repository')} analyzed from "
                    f"{len(prod_files)} production file(s) and {len(files)} total file(s) "
                    f"({lang_summary}).{stack_note}{entry_note}"
                ),
                "icon": "Layers",
                "technologies": core_technologies,
                "files": core_files,
                "confidence": "high" if entrypoint else "medium",
                "provenance": ORIGIN_PRODUCTION_SOURCE if prod_files else ORIGIN_CONFIGURATION,
                "evidence_origins": [
                    o
                    for o in (
                        ORIGIN_PRODUCTION_SOURCE if prod_files else None,
                        ORIGIN_CONFIGURATION if config_files else None,
                    )
                    if o
                ],
            },
            "position": {"x": 350, "y": 50},
        })

        # 2. Frontend / UI Node (primary evidence required)
        if frontend_tracker.has_primary_evidence():
            tech_sorted = frontend_tracker.primary_technologies()
            tech_list = ", ".join(tech_sorted[:4])
            ui_source_note = (
                f" UI files: {', '.join((template_prod_files or tsx_jsx_prod_files)[:2])}."
                if (template_prod_files or tsx_jsx_prod_files)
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
                    "files": _dedupe_preserve_order(
                        frontend_tracker.ranked_files(primary_only=True, limit=6)
                        + tsx_jsx_prod_files[:3]
                        + template_prod_files[:3],
                        limit=8,
                    ),
                    "confidence": frontend_tracker.confidence_for_primary(),
                    "provenance": frontend_tracker.provenance_label(),
                    "evidence_origins": frontend_tracker.origins_for_primary(),
                },
                "position": {"x": 100, "y": 210},
            })
            edges.append({
                "id": "edge-entry-frontend",
                "source": "node-entry",
                "target": "node-frontend",
                "label": "renders UI" if template_prod_files and not tsx_jsx_prod_files else "serves frontend",
                "relationship_type": "verified",
            })

        # 3. Backend / API Framework Node (primary evidence required)
        if backend_tracker.has_primary_evidence():
            tech_sorted = backend_tracker.primary_technologies()
            tech_list = ", ".join(tech_sorted[:4])
            backend_heading = "Framework Core" if repo_type == "library" else "Backend / Server"
            route_note = f" Handlers in {route_prod_files[0]}." if route_prod_files else ""
            nodes.append({
                "id": "node-backend",
                "type": "customNode",
                "data": {
                    "label": f"{backend_heading} ({tech_list})",
                    "category": "backend",
                    "description": f"Evidenced server/framework architecture built with {tech_list}.{route_note}",
                    "icon": "Server",
                    "technologies": tech_sorted,
                    "files": _dedupe_preserve_order(
                        backend_tracker.ranked_files(primary_only=True, limit=6)
                        + route_prod_files[:3],
                        limit=8,
                    ),
                    "confidence": backend_tracker.confidence_for_primary(),
                    "provenance": backend_tracker.provenance_label(),
                    "evidence_origins": backend_tracker.origins_for_primary(),
                },
                "position": {"x": 600, "y": 210},
            })
            edges.append({
                "id": "edge-entry-backend",
                "source": "node-entry",
                "target": "node-backend",
                "label": "implements framework" if repo_type == "library" else "runs server",
                "relationship_type": "verified",
            })

            if frontend_tracker.has_primary_evidence():
                is_ssr = bool(template_prod_files and not tsx_jsx_prod_files)
                edges.append({
                    "id": "edge-backend-frontend",
                    "source": "node-backend" if is_ssr else "node-frontend",
                    "target": "node-frontend" if is_ssr else "node-backend",
                    "label": "server-rendered templates" if is_ssr else "HTTP / API calls",
                    "relationship_type": "inferred" if repo_type == "monorepo" else "verified",
                })

        server_anchor = "node-backend" if backend_tracker.has_primary_evidence() else "node-entry"

        # 4. Database / Data Store Node (primary evidence required)
        if db_tracker.has_primary_evidence():
            db_sorted = db_tracker.primary_technologies()
            db_list = ", ".join(db_sorted[:4])
            db_origins = set(db_tracker.origins_for_primary())
            nodes.append({
                "id": "node-db",
                "type": "customNode",
                "data": {
                    "label": f"Data Store ({db_list})",
                    "category": "database",
                    "description": f"Evidenced persistence layer using {db_list}.",
                    "icon": "Database",
                    "technologies": db_sorted,
                    "files": _dedupe_preserve_order(
                        db_tracker.ranked_files(primary_only=True, limit=6) + sql_prod_files[:3],
                        limit=8,
                    ),
                    "confidence": db_tracker.confidence_for_primary(),
                    "provenance": db_tracker.provenance_label(),
                    "evidence_origins": list(db_origins),
                },
                "position": {"x": 600, "y": 380},
            })
            edges.append({
                "id": f"edge-{server_anchor}-db",
                "source": server_anchor,
                "target": "node-db",
                "label": db_list,
                "relationship_type": "verified" if ORIGIN_PRODUCTION_SOURCE in db_origins else "inferred",
            })

        # 5. AI / ML Integration Node (primary evidence required)
        if ai_tracker.has_primary_evidence():
            ai_sorted = ai_tracker.primary_technologies()
            ai_list = ", ".join(ai_sorted[:4])
            ai_origins = set(ai_tracker.origins_for_primary())
            nodes.append({
                "id": "node-ai",
                "type": "customNode",
                "data": {
                    "label": f"AI / ML Integration ({ai_list})",
                    "category": "ai",
                    "description": f"Evidenced AI/LLM dependencies: {ai_list}.",
                    "icon": "Sparkles",
                    "technologies": ai_sorted,
                    "files": ai_tracker.ranked_files(primary_only=True, limit=8),
                    "confidence": ai_tracker.confidence_for_primary(),
                    "provenance": ai_tracker.provenance_label(),
                    "evidence_origins": list(ai_origins),
                },
                "position": {"x": 350, "y": 380},
            })
            edges.append({
                "id": f"edge-{server_anchor}-ai",
                "source": server_anchor,
                "target": "node-ai",
                "label": ai_list,
                "relationship_type": "verified" if ORIGIN_PRODUCTION_SOURCE in ai_origins else "inferred",
            })

        # 6. External Integration Node (primary evidence required)
        if external_tracker.has_primary_evidence():
            ext_sorted = external_tracker.primary_technologies()
            ext_list = ", ".join(ext_sorted[:4])
            ext_origins = set(external_tracker.origins_for_primary())
            nodes.append({
                "id": "node-external",
                "type": "customNode",
                "data": {
                    "label": f"External Services ({ext_list})",
                    "category": "external",
                    "description": f"Evidenced outbound clients/SDKs: {ext_list}.",
                    "icon": "Github" if any("GitHub" in t for t in ext_sorted) else "Layers",
                    "technologies": ext_sorted,
                    "files": external_tracker.ranked_files(primary_only=True, limit=8),
                    "confidence": external_tracker.confidence_for_primary(),
                    "provenance": external_tracker.provenance_label(),
                    "evidence_origins": list(ext_origins),
                },
                "position": {"x": 850, "y": 210},
            })
            edges.append({
                "id": f"edge-{server_anchor}-external",
                "source": server_anchor,
                "target": "node-external",
                "label": ext_list,
                "relationship_type": "verified" if ORIGIN_PRODUCTION_SOURCE in ext_origins else "inferred",
            })

        # 7. Production Directory Modules (strictly production code directories)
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
            ordered_paths = sorted(paths, key=lambda p: (p.count("/"), p))
            sample_files = ", ".join(ordered_paths[:3])
            nodes.append({
                "id": mod_id,
                "type": "customNode",
                "data": {
                    "label": f"Module: {mod}/",
                    "category": "module",
                    "description": f"{len(paths)} production file(s) under '{mod}/' (e.g. {sample_files}).",
                    "icon": "Folder",
                    "technologies": sorted(module_languages.get(mod, set())),
                    "files": _dedupe_preserve_order(ordered_paths, limit=8),
                    "confidence": "high",
                    "provenance": ORIGIN_PRODUCTION_SOURCE,
                    "evidence_origins": [ORIGIN_PRODUCTION_SOURCE],
                },
                "position": {"x": x_start + (idx * 210), "y": y_offset},
            })
            edges.append({
                "id": f"edge-entry-{mod}",
                "source": "node-entry",
                "target": mod_id,
                "label": f"{len(paths)} file" if len(paths) == 1 else f"{len(paths)} files",
                "relationship_type": "verified",
            })

        # Verified module-to-module edges strictly from production imports/requires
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
                        "relationship_type": "verified",
                    })

        return {
            "repository_name": repo_name,
            "repository_type": repo_type,
            "entrypoint": entrypoint_display,
            "analysis_version": 4,
            "total_nodes": len(nodes),
            "total_edges": len(edges),
            "nodes": nodes,
            "edges": edges,
        }
