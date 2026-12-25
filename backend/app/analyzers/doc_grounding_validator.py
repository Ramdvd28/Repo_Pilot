from dataclasses import dataclass, field
import posixpath
import re
from typing import Any, Dict, List, Optional, Set, Tuple

INSTALL_LINE_RE = re.compile(
    r"(?i)(?:^|\s|`)(pip(?:3)?\s+install|uv\s+(?:add|sync|pip\s+install)|poetry\s+(?:add|install)|npm\s+(?:install|ci|i)|pnpm\s+(?:install|add)|yarn\s+(?:add|install)|cargo\s+(?:install|add)|go\s+(?:install|get))\b([^`\n]*)"
)

HTTP_ROUTE_RE = re.compile(
    r"`?\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(/[A-Za-z0-9_./{}:*-]*)`?"
)

RUNTIME_REQ_LINE_RE = re.compile(
    r"(?i)\b(?:requires[- ]python|python(?:\s+version)?|node(?:\.js)?(?:\s+version)?|go(?:\s+version)?|rust(?:\s+version)?|minimum)\b"
)

VERSION_CLAIM_RE = re.compile(
    r"(?i)\b(python|node(?:\.js)?|golang|go|rust)\s*(?:>=|<=|==|~=|>|<|v)?\s*(\d+\.\d+(?:\.\d+)?|\d{2})"
)

CANDIDATE_PATH_RE = re.compile(
    r"(`?)([A-Za-z0-9_.\-/]+?\.(?:py|pyi|js|jsx|ts|tsx|mjs|cjs|c|h|toml|json|ya?ml|md|rst|sql|html|go|rs|sh|txt|cfg|ini))\1(?![A-Za-z0-9_(])(?:\s*\(\s*lines?\s+\d+[^)]*\)|\s*,?\s*lines?\s+\d+(?:\s*[-–—]\s*\d+)?|(?::L?|#L)\d+(?:[-–—]L?\d+)?)?"
)

FUNC_CALL_SIG_RE = re.compile(
    r"`(?:def\s+)?([A-Za-z_][A-Za-z0-9_.]*)\s*\([^`\n]*\)`"
)


@dataclass
class GroundingValidationResult:
    markdown: str
    warnings: List[str] = field(default_factory=list)
    removed_claims_count: int = 0


def _normalize_cmd(cmd: str) -> str:
    return " ".join((cmd or "").strip().strip("`'\"").split()).lower()


def _normalize_pkg_token(raw: str) -> str:
    clean = (raw or "").strip().strip("`'\"").lower()
    # Extract base package name before version specifiers or extras: pkg[extra]>=1.0 -> pkg
    m = re.match(r"^(?:\[[^\]]+\]\s*)?([a-z0-9_.-]+)", clean)
    return m.group(1) if m else clean


def _path_exists_in_repo(candidate: str, safe_paths: Set[str]) -> bool:
    norm = (candidate or "").replace("\\", "/").strip().lstrip("./")
    if not norm:
        return False
    if norm in safe_paths:
        return True
    # Allow unique filename/suffix match only if unambiguous
    suffix = f"/{norm}"
    matches = [p for p in safe_paths if p.endswith(suffix)]
    return len(matches) == 1


class DocGroundingValidator:
    """
    Validates generated technical documentation against extracted repository facts
    and verified indexed file paths. Strips or neutralizes unsupported claims rather
    than trusting prompt instructions alone.
    """

    @staticmethod
    def _collect_allowed_tokens(facts: Dict[str, Any]) -> Dict[str, Any]:
        # 1. Runtime version tokens
        runtime_versions: Dict[str, Set[str]] = {
            "python": set(),
            "node": set(),
            "go": set(),
            "rust": set(),
        }
        for req in facts.get("runtime_requirements") or []:
            low = req.lower()
            nums = re.findall(r"\d+\.\d+(?:\.\d+)?|\b\d{2}\b", req)
            if "python" in low:
                runtime_versions["python"].update(nums)
            if "node" in low:
                runtime_versions["node"].update(nums)
            if re.search(r"\bgo\b", low):
                runtime_versions["go"].update(nums)
            if "rust" in low:
                runtime_versions["rust"].update(nums)

        # 2. Install commands
        allowed_install_cmds = [_normalize_cmd(c) for c in (facts.get("install_commands") or []) if c]

        # 3. Packages & Dependency separation
        runtime_pkgs: Set[str] = set()
        for dep in facts.get("runtime_dependencies") or []:
            runtime_pkgs.add(_normalize_pkg_token(dep))

        all_pkgs: Set[str] = set(runtime_pkgs)
        for dep in facts.get("dev_dependencies") or []:
            all_pkgs.add(_normalize_pkg_token(dep))
        for items in (facts.get("optional_extras") or {}).values():
            for dep in items:
                all_pkgs.add(_normalize_pkg_token(dep))
        for items in (facts.get("dependency_groups") or {}).values():
            for dep in items:
                all_pkgs.add(_normalize_pkg_token(dep))

        pkg_name = (facts.get("package") or {}).get("name")
        if pkg_name:
            all_pkgs.add(pkg_name.lower())
        for wp in facts.get("workspace_packages") or []:
            if wp.get("name"):
                all_pkgs.add(str(wp["name"]).lower())
            for dep in (wp.get("dependencies") or []) + (wp.get("dev_dependencies") or []):
                all_pkgs.add(_normalize_pkg_token(str(dep)))

        # 4. API Symbols
        class_names: Set[str] = set()
        method_names: Set[str] = set()  # both "Class.method" and bare "method"
        qual_method_names: Set[str] = set()
        fn_names: Set[str] = set()
        js_names: Set[str] = set()

        for cls in facts.get("public_classes") or []:
            cname = cls.get("name")
            if cname:
                class_names.add(cname)
            for m in cls.get("methods") or []:
                mname = m.get("name")
                if mname:
                    method_names.add(mname)
                    if cname:
                        qual_method_names.add(f"{cname}.{mname}")
        for fn in facts.get("public_functions") or []:
            if fn.get("name"):
                fn_names.add(fn["name"])
        for exp in facts.get("js_exports") or []:
            if exp.get("name"):
                js_names.add(exp["name"])

        # 5. Routes & DB Models
        routes: Set[Tuple[str, str]] = set()
        for r in facts.get("api_routes") or []:
            routes.add((str(r.get("method") or "").upper(), str(r.get("path") or "")))

        db_models: Set[str] = set()
        for m in facts.get("database_models") or []:
            if m.get("name"):
                db_models.add(str(m["name"]).lower())

        has_db_tech = bool(db_models) or any(
            any(k in str(t).lower() for k in ("mongo", "postgres", "sqlite", "mysql", "redis", "prisma", "sqlalchemy", "mongoose"))
            for t in (facts.get("technologies") or [])
        )

        return {
            "runtime_versions": runtime_versions,
            "install_cmds": allowed_install_cmds,
            "install_documented": bool(facts.get("install_commands_documented")),
            "runtime_pkgs": runtime_pkgs,
            "all_pkgs": all_pkgs,
            "class_names": class_names,
            "method_names": method_names,
            "qual_method_names": qual_method_names,
            "fn_names": fn_names,
            "js_names": js_names,
            "routes": routes,
            "db_models": db_models,
            "has_db_tech": has_db_tech,
        }

    def validate_and_ground(
        self,
        markdown: str,
        facts: Dict[str, Any],
        valid_file_paths: Set[str],
    ) -> GroundingValidationResult:
        if not markdown or not markdown.strip():
            return GroundingValidationResult(markdown=markdown or "")

        allowed = self._collect_allowed_tokens(facts)
        safe_paths = {(p or "").replace("\\", "/").strip().lstrip("./") for p in valid_file_paths if p}
        warnings: List[str] = []
        removed = 0

        lines = markdown.splitlines()
        out_lines: List[str] = []
        in_fence = False
        fence_lang = ""
        current_h2 = ""
        current_h3 = ""
        skip_ungrounded_db_section = False
        dropped_empty_fence_check = False

        for line in lines:
            stripped = line.strip()

            # Track fenced code blocks carefully
            if stripped.startswith("```") or stripped.startswith("~~~"):
                if not in_fence:
                    in_fence = True
                    fence_lang = stripped[3:].strip().lower()
                    if not skip_ungrounded_db_section:
                        out_lines.append(line)
                else:
                    in_fence = False
                    fence_lang = ""
                    if not skip_ungrounded_db_section:
                        # Avoid leaving completely empty bash blocks if all lines were stripped
                        if dropped_empty_fence_check and out_lines and out_lines[-1].strip().startswith(("```", "~~~")):
                            out_lines.pop()
                        else:
                            out_lines.append(line)
                    dropped_empty_fence_check = False
                continue

            if not in_fence:
                m_h2 = re.match(r"^##\s+(.+)$", stripped)
                if m_h2:
                    current_h2 = m_h2.group(1).strip().lower()
                    current_h3 = ""
                    if "database" in current_h2 and not allowed["has_db_tech"]:
                        skip_ungrounded_db_section = True
                        warnings.append("Removed unsupported Database Models section (no DB models or DB tech evidenced).")
                        removed += 1
                        continue
                    skip_ungrounded_db_section = False
                m_h3 = re.match(r"^###\s+(.+)$", stripped)
                if m_h3:
                    current_h3 = m_h3.group(1).strip().lower()

            if skip_ungrounded_db_section:
                continue

            # 1. Validate Installation commands inside prose, lists, OR shell code blocks
            is_shell_fence = in_fence and fence_lang in {"", "bash", "sh", "shell", "zsh", "console"}
            if (not in_fence or is_shell_fence) and INSTALL_LINE_RE.search(line):
                m_inst = INSTALL_LINE_RE.search(line)
                full_cmd = _normalize_cmd((m_inst.group(1) + " " + m_inst.group(2)).strip()) if m_inst else ""
                is_verified = (
                    allowed["install_documented"]
                    and any(
                        full_cmd == v or full_cmd.startswith(v) or v.startswith(full_cmd)
                        for v in allowed["install_cmds"]
                    )
                )
                if not is_verified:
                    warnings.append(f"Removed unsupported installation command: `{full_cmd}`")
                    removed += 1
                    if is_shell_fence:
                        dropped_empty_fence_check = True
                    continue

            if in_fence:
                out_lines.append(line)
                continue

            # 2. Validate HTTP Endpoints on any bullet/route claim outside code fences
            route_matches = HTTP_ROUTE_RE.findall(line)
            if route_matches:
                all_valid_routes = all(
                    (method.upper(), path) in allowed["routes"]
                    for method, path in route_matches
                )
                if not all_valid_routes:
                    warnings.append(f"Removed unsupported HTTP endpoint claim: {route_matches[0][0]} {route_matches[0][1]}")
                    removed += 1
                    continue

            # 3. Validate Database model claims when DB is not evidenced
            if not allowed["has_db_tech"] and re.search(
                r"(?i)\b(?:sqlalchemy\s+model|mongoose\s+model|database\s+table|prisma\s+model|mongodb\s+collection)\b",
                line,
            ):
                warnings.append("Removed unsupported database model claim.")
                removed += 1
                continue

            # 4. Validate Runtime Version claims on version requirement lines
            if RUNTIME_REQ_LINE_RE.search(line) or "installation" in current_h2 or "setup" in current_h2:
                bad_version = False
                for m_ver in VERSION_CLAIM_RE.finditer(line):
                    rt_raw, ver_num = m_ver.group(1).lower(), m_ver.group(2)
                    rt_key = "node" if "node" in rt_raw else ("go" if "go" in rt_raw else rt_raw)
                    evidenced_vers = allowed["runtime_versions"].get(rt_key, set())
                    if evidenced_vers and ver_num not in evidenced_vers:
                        bad_version = True
                        warnings.append(
                            f"Removed unsupported runtime version claim `{rt_raw} {ver_num}` (evidenced: {', '.join(sorted(evidenced_vers))})."
                        )
                        removed += 1
                        break
                    elif not evidenced_vers and rt_key in {"python", "node", "go", "rust"} and stripped.startswith("-"):
                        # Avoid inventing e.g. Node 18 requirement in a Python-only repo
                        bad_version = True
                        warnings.append(f"Removed unverified runtime requirement `{rt_raw} {ver_num}`.")
                        removed += 1
                        break
                if bad_version:
                    continue

            # 5. Validate Runtime Dependencies bullets strictly
            if "runtime dependencies" in current_h3 and stripped.startswith("- "):
                m_dep = re.search(r"`([^`]+)`", stripped)
                if m_dep:
                    dep_tok = _normalize_pkg_token(m_dep.group(1))
                    if dep_tok and dep_tok not in allowed["runtime_pkgs"]:
                        warnings.append(f"Removed unsupported runtime dependency `{dep_tok}`.")
                        removed += 1
                        continue

            # 6. Validate Public API signatures (prevent fabricated functions & instance-method-as-function errors)
            if ("public api" in current_h2 or "code reference" in current_h2) and stripped.startswith("- "):
                m_sig = FUNC_CALL_SIG_RE.search(line)
                if m_sig:
                    sym = m_sig.group(1)
                    known_any = (
                        allowed["class_names"]
                        | allowed["qual_method_names"]
                        | allowed["fn_names"]
                        | allowed["js_names"]
                    )
                    if sym not in known_any:
                        # Allow bare method name only when it's not falsely labeled `- **function:**`
                        is_known_bare_method = sym in allowed["method_names"] and "**function:**" not in line.lower()
                        if not is_known_bare_method:
                            warnings.append(f"Removed unsupported API signature `{sym}`.")
                            removed += 1
                            continue
                    # Even if sym is a bare method name known on a class, reject classifying it as module `- **function:**`
                    if "**function:**" in line.lower() and sym in allowed["method_names"] and sym not in allowed["fn_names"]:
                        warnings.append(f"Removed misclassified method-as-function `{sym}`.")
                        removed += 1
                        continue

            # 7. Validate all source file paths outside external links
            cleaned_line = self._sanitize_unverified_file_paths(line, safe_paths, warnings)
            if cleaned_line != line:
                removed += 1
            out_lines.append(cleaned_line)

        result_md = "\n".join(out_lines)
        result_md = re.sub(r"\n{3,}", "\n\n", result_md).strip()
        return GroundingValidationResult(
            markdown=result_md,
            warnings=warnings[:20],
            removed_claims_count=removed,
        )

    @staticmethod
    def _sanitize_unverified_file_paths(
        line: str,
        safe_paths: Set[str],
        warnings: List[str],
    ) -> str:
        if not safe_paths:
            return line

        # Skip external URLs from path rewriting by splitting around them
        parts = re.split(r"(https?://[^\s)>\]]+)", line)
        for idx in range(0, len(parts), 2):
            seg = parts[idx]
            def _replace(match: re.Match) -> str:
                full = match.group(0)
                ticks = match.group(1)
                candidate = match.group(2)
                if candidate.lower().startswith(("e.g.", "i.e.")):
                    return full
                if _path_exists_in_repo(candidate, safe_paths):
                    return full
                # Only treat as unverified file path if it contains a slash OR explicit source extension
                if "/" in candidate or posixpath.splitext(candidate)[1].lower() in {
                    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".c", ".h", ".toml", ".yaml", ".yml", ".json", ".sql"
                }:
                    warnings.append(f"Flagged unverified file path reference `{candidate}`.")
                    return f"{ticks}{candidate}{ticks} *(unverified path)*"
                return full

            parts[idx] = CANDIDATE_PATH_RE.sub(_replace, seg)

        # Also strip broken internal /repo/.../files links whose path query fails verification
        rebuilt = "".join(parts)
        return rebuilt
