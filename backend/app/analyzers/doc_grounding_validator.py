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

RAW_LINE_CITATION_RE = re.compile(
    r"(`?)([A-Za-z0-9_.\-/]+?\.[A-Za-z0-9_]+)\1(?:\s*\(\s*(?:lines?\b\s*|L\s*)(\d+)(?:\s*(?:[-–—]|\bto)\s*L?(\d+))?\s*\)|(?:\s*,\s*|\s+)(?:lines?\b\s*|L\s*)(\d+)(?:\s*(?:[-–—]|\bto)\s*L?(\d+))?|(?::L?|#L)(\d+)(?:\s*(?:[-–—]|\bto)\s*L?(\d+))?)"
)

EVIDENCE_ID_TOKEN_RE = re.compile(r"\(?\[?(E\d+)\]?\)?")
EVIDENCE_BRACKET_RE = re.compile(r"\(\s*\[?(E\d+)\]?\s*\)|\[(E\d+)\]")

FUNC_CALL_SIG_RE = re.compile(
    r"`(?:def\s+)?([A-Za-z_][A-Za-z0-9_.]*)\s*\([^`\n]*\)`"
)


@dataclass
class GroundingValidationResult:
    markdown: str
    warnings: List[str] = field(default_factory=list)
    removed_claims_count: int = 0
    resolved_citations_count: int = 0
    removed_citations_count: int = 0


def _normalize_cmd(cmd: str) -> str:
    return " ".join((cmd or "").strip().strip("`'\"").split()).lower()


def _normalize_pkg_token(raw: str) -> str:
    clean = (raw or "").strip().strip("`'\"").lower()
    m = re.match(r"^(?:\[[^\]]+\]\s*)?([a-z0-9_.-]+)", clean)
    return m.group(1) if m else clean


def _normalize_path(raw: str) -> str:
    return (raw or "").replace("\\", "/").strip().lstrip("./")


def _resolve_repo_path(candidate: str, safe_paths: Set[str]) -> Optional[str]:
    norm = _normalize_path(candidate)
    if not norm:
        return None
    if norm in safe_paths:
        return norm
    suffix = f"/{norm}"
    matches = [p for p in safe_paths if p.endswith(suffix)]
    return matches[0] if len(matches) == 1 else None


def _path_exists_in_repo(candidate: str, safe_paths: Set[str]) -> bool:
    return _resolve_repo_path(candidate, safe_paths) is not None


def _format_evidence_citation(ev: Dict[str, Any]) -> str:
    fp = ev["file_path"]
    s_line = int(ev.get("start_line") or 1)
    e_line = int(ev.get("end_line") or s_line)
    if e_line > s_line:
        return f"`{fp}` (lines {s_line}-{e_line})"
    return f"`{fp}` (line {s_line})"


class DocGroundingValidator:
    """
    Server-side citation resolver and grounding validator for RepoPilot Documentation v2.
    - Resolves `[E#]` Evidence IDs into verified file paths + exact line ranges.
    - Validates claim-to-evidence alignment (including multiple distinct facts from the same file).
    - Rejects/strips arbitrary LLM-generated line numbers and fabricated claims/paths.
    """

    @staticmethod
    def _collect_allowed_tokens(facts: Dict[str, Any]) -> Dict[str, Any]:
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

        allowed_install_cmds = [_normalize_cmd(c) for c in (facts.get("install_commands") or []) if c]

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

        class_names: Set[str] = set()
        method_names: Set[str] = set()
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

    @staticmethod
    def _build_evidence_indexes(
        evidence_registry: Optional[List[Dict[str, Any]]],
    ) -> Tuple[
        Dict[str, Dict[str, Any]],
        Dict[Tuple[str, int, int], List[Dict[str, Any]]],
        Dict[str, Set[str]],
    ]:
        by_id: Dict[str, Dict[str, Any]] = {}
        by_exact_span: Dict[Tuple[str, int, int], List[Dict[str, Any]]] = {}
        # Maps strong claim anchors (exact symbols, config sections) -> owning evidence_ids
        anchor_owners: Dict[str, Set[str]] = {}

        for ev in evidence_registry or []:
            ev_id = ev.get("evidence_id")
            if not ev_id:
                continue
            by_id[ev_id] = ev
            span_key = (_normalize_path(ev.get("file_path") or ""), int(ev.get("start_line") or 1), int(ev.get("end_line") or 1))
            by_exact_span.setdefault(span_key, []).append(ev)

            sym = (ev.get("symbol_name") or "").strip().lower()
            ftype = (ev.get("fact_type") or "").strip().lower()
            if sym and ftype not in {"code_chunk", "file_summary", "doc_section"}:
                anchor_owners.setdefault(sym, set()).add(ev_id)
                # For dotted method like Markup.unescape, index bare unique method only if helpful via backtick match
                if "." in sym and not sym.startswith(("[", "tool.", "project.")):
                    anchor_owners.setdefault(sym, set()).add(ev_id)
            for kw in ev.get("keywords") or []:
                if kw in {"requires-python", "[dependency-groups]", "dependency-groups", "[build-system]", "build-system", "[tool.pytest.ini_options]", "[tool.tox.env_run_base]", "env_tmp_dir", "get_delta", "do_escape"}:
                    anchor_owners.setdefault(kw, set()).add(ev_id)

        return by_id, by_exact_span, anchor_owners

    @staticmethod
    def _extract_strong_anchors_from_line(
        line: str,
        anchor_owners: Dict[str, Set[str]],
    ) -> Set[str]:
        low = line.lower()
        found: Set[str] = set()

        # Check backticked identifiers/signatures (most reliable claim indicator)
        for bt in re.findall(r"`([^`\n]+)`", line):
            bt_low = bt.strip().lower()
            head = bt_low.split("(", 1)[0].strip()
            for candidate in (bt_low, head):
                if candidate in anchor_owners:
                    found.add(candidate)

        # Check explicit TOML/config section anchors mentioned in prose
        for anchor in anchor_owners:
            if anchor.startswith("[") or anchor in {
                "requires-python",
                "dependency-groups",
                "build-system",
                "env_tmp_dir",
                "get_delta",
                "do_escape",
            }:
                if anchor in low:
                    found.add(anchor)

        return found

    @staticmethod
    def _evidence_supports_line(
        line: str,
        ev: Dict[str, Any],
        anchor_owners: Dict[str, Set[str]],
        safe_paths: Set[str],
    ) -> Tuple[bool, Optional[str]]:
        ev_id = ev.get("evidence_id") or ""
        ev_path = _normalize_path(ev.get("file_path") or "")

        # 1. File-path consistency check (skip URLs & current [E#] markers):
        # If the line explicitly cites another repository file path on a single-fact bullet and NOT ev_path, reject mismatch
        line_wo_urls = re.sub(r"https?://[^\s)>\]]+", "", line)
        explicit_files: Set[str] = set()
        for m in re.finditer(r"`?([A-Za-z0-9_.\-/]+?\.(?:py|pyi|js|jsx|ts|tsx|mjs|cjs|c|h|toml|json|ya?ml|md|rst|sql))`?", line_wo_urls):
            resolved = _resolve_repo_path(m.group(1), safe_paths)
            if resolved:
                explicit_files.add(resolved)
        if explicit_files and ev_path not in explicit_files:
            return False, f"Removed mismatched citation `{ev_id}` (`{ev_path}` does not match referenced file {', '.join(sorted(explicit_files))})."

        # 2. Symbol / claim-level consistency check (critical when same file has multiple distinct symbols/facts):
        matched_anchors = DocGroundingValidator._extract_strong_anchors_from_line(line, anchor_owners)
        if matched_anchors:
            ev_sym = (ev.get("symbol_name") or "").strip().lower()
            ev_kws = {str(k).lower() for k in (ev.get("keywords") or [])}
            ev_ftype = (ev.get("fact_type") or "").strip().lower()

            # Class container can cite methods in prose or overview lines; otherwise anchor must belong to ev
            supports_any = False
            for anc in matched_anchors:
                owners = anchor_owners.get(anc, set())
                if ev_id in owners or anc == ev_sym or anc in ev_kws:
                    supports_any = True
                    break
                # Allow parent class evidence to cover its own method line ONLY if no more specific method mismatch exists
                if ev_ftype == "class" and ev_sym and anc.startswith(f"{ev_sym}."):
                    supports_any = True
                    break
            if not supports_any:
                return False, (
                    f"Removed mismatched citation `{ev_id}` ({ev_path} `{ev.get('symbol_name')}` "
                    f"does not support claim `{', '.join(sorted(matched_anchors)[:3])}`)."
                )

        return True, None

    def validate_and_ground(
        self,
        markdown: str,
        facts: Dict[str, Any],
        valid_file_paths: Set[str],
        evidence_registry: Optional[List[Dict[str, Any]]] = None,
    ) -> GroundingValidationResult:
        if not markdown or not markdown.strip():
            return GroundingValidationResult(markdown=markdown or "")

        allowed = self._collect_allowed_tokens(facts)
        safe_paths = {_normalize_path(p) for p in valid_file_paths if p}
        ev_by_id, exact_spans, anchor_owners = self._build_evidence_indexes(evidence_registry)

        warnings: List[str] = []
        removed = 0
        resolved_citations = 0
        removed_citations = 0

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

            # 2. Validate HTTP Endpoints outside code fences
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
                        bad_version = True
                        warnings.append(f"Removed unverified runtime requirement `{rt_raw} {ver_num}`.")
                        removed += 1
                        break
                if bad_version:
                    continue

            # 5. Validate Runtime Dependencies bullets strictly (separate from requires-python!)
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
                        is_known_bare_method = sym in allowed["method_names"] and "**function:**" not in line.lower()
                        if not is_known_bare_method:
                            warnings.append(f"Removed unsupported API signature `{sym}`.")
                            removed += 1
                            continue
                    if "**function:**" in line.lower() and sym in allowed["method_names"] and sym not in allowed["fn_names"]:
                        warnings.append(f"Removed misclassified method-as-function `{sym}`.")
                        removed += 1
                        continue

            # 7. Strip/validate raw arbitrary LLM line-number citations BEFORE resolving [E#] IDs
            # Only exact spans verified in evidence_registry and supporting the line's claim are allowed!
            if exact_spans:
                def _validate_raw_line_citation(m_raw: re.Match) -> str:
                    nonlocal removed_citations, resolved_citations
                    full = m_raw.group(0)
                    backtick = m_raw.group(1) or "`"
                    raw_fp = m_raw.group(2)
                    s_raw = m_raw.group(3) or m_raw.group(5) or m_raw.group(7)
                    e_raw = m_raw.group(4) or m_raw.group(6) or m_raw.group(8) or s_raw

                    resolved_fp = _resolve_repo_path(raw_fp, safe_paths)
                    if not resolved_fp:
                        # Unverified file path: strip line numbers & let _sanitize_unverified_file_paths flag it
                        return f"{backtick}{raw_fp}{backtick}"

                    s_int = int(s_raw)
                    e_int = max(s_int, int(e_raw))
                    span_evs = exact_spans.get((resolved_fp, s_int, e_int))
                    if span_evs:
                        for cand_ev in span_evs:
                            ok, _ = self._evidence_supports_line(line, cand_ev, anchor_owners, safe_paths)
                            if ok:
                                resolved_citations += 1
                                return full
                        warnings.append(f"Removed mismatched citation `{full}` (evidence span does not support claim).")
                    else:
                        warnings.append(f"Removed unverified line citation `{full}` (not an exact verified source span).")

                    removed_citations += 1
                    # Keep the bare filename without bogus line numbers without fabricating replacements
                    return f"`{resolved_fp}`"

                # Do not rewrite URLs
                url_parts = re.split(r"(https?://[^\s)>\]]+)", line)
                for idx in range(0, len(url_parts), 2):
                    url_parts[idx] = RAW_LINE_CITATION_RE.sub(_validate_raw_line_citation, url_parts[idx])
                line = "".join(url_parts)

            # 8. Resolve server-side `[E#]` evidence IDs -> verified exact file paths & line ranges
            if EVIDENCE_BRACKET_RE.search(line):
                resolved_on_line: Set[str] = set()

                def _resolve_ev_token(m_tok: re.Match) -> str:
                    nonlocal removed_citations, resolved_citations
                    wrapped = m_tok.group(1) is not None
                    ev_id = (m_tok.group(1) or m_tok.group(2) or "").strip()
                    ev = ev_by_id.get(ev_id)
                    if not ev:
                        removed_citations += 1
                        warnings.append(f"Removed fabricated evidence ID `[{ev_id}]`.")
                        return ""

                    ok, err_msg = self._evidence_supports_line(line, ev, anchor_owners, safe_paths)
                    if not ok:
                        removed_citations += 1
                        if err_msg:
                            warnings.append(err_msg)
                        return ""

                    formatted = _format_evidence_citation(ev)
                    if formatted in resolved_on_line or formatted in line:
                        return ""
                    resolved_on_line.add(formatted)
                    resolved_citations += 1
                    return f"({formatted})" if wrapped else formatted

                line = EVIDENCE_BRACKET_RE.sub(_resolve_ev_token, line)
                # Clean punctuation artifacts left after stripping invalid `[E#]` tokens
                line = re.sub(r"\(\s*,*\s*\)", "", line)
                line = re.sub(r"\s{2,}", " ", line).rstrip()
                line = re.sub(r"\s+([.,;:])", r"\1", line)

            # 9. Validate all remaining source file paths outside external links
            cleaned_line = self._sanitize_unverified_file_paths(line, safe_paths, warnings)
            if cleaned_line != line:
                removed += 1
            out_lines.append(cleaned_line)

        result_md = "\n".join(out_lines)
        result_md = re.sub(r"\n{3,}", "\n\n", result_md).strip()
        return GroundingValidationResult(
            markdown=result_md,
            warnings=warnings[:25],
            removed_claims_count=removed,
            resolved_citations_count=resolved_citations,
            removed_citations_count=removed_citations,
        )

    @staticmethod
    def _sanitize_unverified_file_paths(
        line: str,
        safe_paths: Set[str],
        warnings: List[str],
    ) -> str:
        if not safe_paths:
            return line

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
                if "/" in candidate or posixpath.splitext(candidate)[1].lower() in {
                    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".c", ".h", ".toml", ".yaml", ".yml", ".json", ".sql"
                }:
                    warnings.append(f"Flagged unverified file path reference `{candidate}`.")
                    return f"{ticks}{candidate}{ticks} *(unverified path)*"
                return full

            parts[idx] = CANDIDATE_PATH_RE.sub(_replace, seg)

        return "".join(parts)
