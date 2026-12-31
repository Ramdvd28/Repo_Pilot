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

# Supports single, grouped, ranged, and inner-backticked evidence tokens:
# [E1], [E1, E2], [`E98`], [`E110`-`E111`], [E27-E55], [E1–E4], [E1, E3-E5]
MAX_EVIDENCE_RANGE_EXPANSION = 8
_EVIDENCE_DASH = r"\-\u2010-\u2015\u2212"
_EVIDENCE_UNIT = rf"`?E\d+`?(?:\s*[{_EVIDENCE_DASH}]\s*`?E\d+`?)?"
_EVIDENCE_LIST = rf"{_EVIDENCE_UNIT}(?:\s*[,;]\s*{_EVIDENCE_UNIT})*"

EVIDENCE_GROUP_RE = re.compile(
    rf"`?(?:(\(\s*)\[\s*({_EVIDENCE_LIST})\s*\](\s*\))|\[\s*({_EVIDENCE_LIST})\s*\]|\(\s*({_EVIDENCE_LIST})\s*\))`?"
)

# Final fallback sweep removing any unresolved internal evidence placeholders outside fenced code blocks
UNRESOLVED_PLACEHOLDER_RE = EVIDENCE_GROUP_RE

# Explicit internal prompt/meta attribution tags that must never leak into rendered docs
# Uses (?!\s*\() lookahead to never match genuine `[text](url)` Markdown links.
_INVISIBLE_FORMAT_CHARS_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")

INTERNAL_PROMPT_LABEL_RE = re.compile(
    r"(?i)\[\s*(?:"
    r"TESTING_INSTALL_EXAMPLES"
    r"|MANIFESTS_AND_RUNTIME"
    r"|ARCHITECTURE_AND_DEPENDENCIES"
    r"|ROUTES_AND_MODELS"
    r"|PUBLIC_API"
    r"|IDENTITY"
    r"|EXCERPTS"
    r"|EVIDENCE_REGISTRY"
    r"|EVIDENCE\s+LIST"
    r"|DEPENDENCY_GROUPS"
    r"|TESTS?\s+COUNT\s*:\s*\d+"
    r"|VERIFIED(?:\s+DETERMINISTIC)?\s+FACTS"
    r"|implicit(?:\s+from\s+[^\]\n]+)?"
    r"|architecture\s+component(?:\s+evidence)?"
    r"|architecture\s+evidence"
    r"|README\s+contribution\s+section"
    r")\s*\](?!\()"
)

# Known JS/web framework & runtime brand names often written with `.js` in prose (not repository files)
KNOWN_TECH_DOT_NAMES: Set[str] = {
    "node.js",
    "express.js",
    "next.js",
    "vue.js",
    "nuxt.js",
    "deno.js",
    "react.js",
    "angular.js",
    "svelte.js",
    "nest.js",
    "d3.js",
    "three.js",
    "chart.js",
    "ember.js",
    "alpine.js",
    "preact.js",
    "solid.js",
    "hapi.js",
    "koa.js",
    "fastify.js",
    "electron.js",
}

FENCED_CODE_SPLIT_RE = re.compile(r"(```[\s\S]*?```|~~~[\s\S]*?~~~)")
URL_SPLIT_RE = re.compile(r"(https?://[^\s)>\]]+)")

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
    return re.sub(r"^(?:\./|/+)+", "", (raw or "").replace("\\", "/").strip())


def _resolve_repo_path(candidate: str, safe_paths: Set[str]) -> Optional[str]:
    norm = _normalize_path(candidate)
    if not norm:
        return None
    if norm in safe_paths:
        return norm
    # Normalize Unicode hyphens/dashes when checking existing repo filenames (e.g. `docker‑compose.yml`)
    ascii_norm = re.sub(r"[\u2010-\u2015\u2212]", "-", norm)
    if ascii_norm in safe_paths:
        return ascii_norm
    for cand in (norm, ascii_norm):
        suffix = f"/{cand}"
        matches = [p for p in safe_paths if p.endswith(suffix)]
        if len(matches) == 1:
            return matches[0]
    return None


def normalize_evidence_token_syntax(segment: str) -> str:
    """
    Normalizes inner-backticked, zero-width-padded, or dash-split evidence citations
    outside code blocks and URLs:
    - ``[\\u200bE1]`` -> `[E1]`
    - ``[`E98`]`` -> `[E98]`
    - ``[`E110`‑`E111`]`` -> `[E110-E111]`
    - ``[E73]‑[E75]`` / ``[`E73`]-[`E75`]`` -> `[E73-E75]`
    Preserves Markdown links `[text](url)`, inline code, and arbitrary brackets untouched.
    """
    if not segment:
        return segment

    # Strip zero-width invisible format characters (`\u200b`, BOM, etc.) that break `[E#]` matching
    cleaned_seg = _INVISIBLE_FORMAT_CHARS_RE.sub("", segment)
    if "E" not in cleaned_seg:
        return cleaned_seg

    # 1. Merge adjacent dashed evidence brackets: `[`E73`]‑[`E75`]` -> `[E73-E75]`
    updated = re.sub(
        rf"`?\[\s*`?(E\d+)`?\s*\]`?\s*[{_EVIDENCE_DASH}]\s*`?\[\s*`?(E\d+)`?\s*\]`?",
        r"[\1-\2]",
        cleaned_seg,
    )

    # 2. Normalize inner backticks & unicode dashes inside matched `[...]` or `(E...)` evidence tokens
    def _clean_match(m: re.Match) -> str:
        text = m.group(0)
        if "`" not in text and not re.search(r"[\u2010-\u2015\u2212]", text):
            return text
        cleaned = text.replace("`", "")
        cleaned = re.sub(r"[\u2010-\u2015\u2212]", "-", cleaned)
        return cleaned

    return EVIDENCE_GROUP_RE.sub(_clean_match, updated)


def _expand_evidence_token_list(
    id_list_str: str,
    warnings: Optional[List[str]] = None,
) -> Tuple[List[str], int]:
    """
    Parses comma/semicolon lists and bounded `E<start>-E<end>` ranges.
    Ranges wider than MAX_EVIDENCE_RANGE_EXPANSION are skipped rather than
    blindly attaching large blocks of citations.
    """
    ids: List[str] = []
    skipped_ranges = 0
    for item in re.split(r"\s*[,;]\s*", (id_list_str or "").strip()):
        token = item.replace("`", "").strip()
        if not token:
            continue
        m_range = re.match(rf"^E(\d+)\s*[{_EVIDENCE_DASH}]\s*E(\d+)$", token)
        if m_range:
            start_n = int(m_range.group(1))
            end_n = int(m_range.group(2))
            if end_n < start_n:
                skipped_ranges += 1
                continue
            span = end_n - start_n + 1
            if span > MAX_EVIDENCE_RANGE_EXPANSION:
                skipped_ranges += 1
                if warnings is not None:
                    warnings.append(
                        f"Skipped oversized evidence range `[E{start_n}-E{end_n}]` (>{MAX_EVIDENCE_RANGE_EXPANSION} items)."
                    )
                continue
            for num in range(start_n, end_n + 1):
                ids.append(f"E{num}")
            continue
        m_single = re.match(r"^E(\d+)$", token)
        if m_single:
            ids.append(f"E{m_single.group(1)}")
    return ids, skipped_ranges


def _path_exists_in_repo(candidate: str, safe_paths: Set[str]) -> bool:
    return _resolve_repo_path(candidate, safe_paths) is not None


def _format_evidence_citation(ev: Dict[str, Any]) -> str:
    fp = ev["file_path"]
    if ev.get("fact_type") in {"entrypoint", "file_summary"}:
        return f"`{fp}`"
    s_line = int(ev.get("start_line") or 1)
    e_line = int(ev.get("end_line") or s_line)
    if e_line > s_line:
        return f"`{fp}` (lines {s_line}-{e_line})"
    return f"`{fp}` (line {s_line})"


def _cleanup_punctuation(line: str) -> str:
    cleaned = re.sub(r"\(\s*[,;]*\s*\)", "", line)
    cleaned = re.sub(r"\(\s*[,;]+\s*", "(", cleaned)
    cleaned = re.sub(r"\s*[,;]+\s*\)", ")", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).rstrip()
    cleaned = re.sub(r"\s+([.,;:])", r"\1", cleaned)
    return cleaned


def normalize_markdown_fences(markdown: str) -> str:
    """
    Repairs malformed heading + fenced-code or prose + fenced-code concatenations
    (e.g. `## Usage Examples```pycon` or `Example:~~~python`) before truncation
    checks and grounding validation, while preserving legitimate code blocks,
    indentation, and inline Markdown.
    """
    if not markdown:
        return markdown or ""

    normalized_input = markdown.replace("\r\n", "\n")
    lines = normalized_input.split("\n")
    out_lines: List[str] = []

    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in lines:
        if in_fence:
            out_lines.append(line)
            if re.match(rf"^[ \t]{{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", line):
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue

        # Standard opening fence at start of line
        m_open = re.match(r"^[ \t]{0,3}(`{3,}|~{3,})(.*)$", line)
        if m_open:
            seq = m_open.group(1)
            rest = m_open.group(2) or ""
            # Single-line inline triple-backtick span (not a fenced code block)
            if seq not in rest:
                in_fence = True
                fence_char = seq[0]
                fence_len = len(seq)
            out_lines.append(line)
            continue

        # 1. ATX heading directly concatenated with opening fence (e.g., `## Usage Examples```pycon`)
        m_heading_fence = re.match(
            r"^([ \t]{0,3}#{1,6}[ \t]+.+?)[ \t]*(`{3,}|~{3,})([A-Za-z0-9_+.#-]*[ \t]*)$",
            line,
        )
        if m_heading_fence:
            head_part = m_heading_fence.group(1).rstrip()
            seq = m_heading_fence.group(2)
            info = (m_heading_fence.group(3) or "").rstrip()
            if seq not in head_part and seq not in info:
                out_lines.append(head_part)
                out_lines.append("")
                out_lines.append(f"{seq}{info}")
                in_fence = True
                fence_char = seq[0]
                fence_len = len(seq)
                continue

        # 2. Prose line directly concatenated with explicit language-tagged fence (e.g., `Example:```python`)
        m_prose_fence = re.match(
            r"^(.+?)[ \t]*(`{3,}|~{3,})([A-Za-z][A-Za-z0-9_+.#-]*[ \t]*)$",
            line,
        )
        if m_prose_fence:
            prose_part = m_prose_fence.group(1).rstrip()
            seq = m_prose_fence.group(2)
            info = (m_prose_fence.group(3) or "").rstrip()
            if (
                prose_part
                and not prose_part.endswith(seq[0])
                and seq not in prose_part
                and seq not in info
            ):
                out_lines.append(prose_part)
                out_lines.append("")
                out_lines.append(f"{seq}{info}")
                in_fence = True
                fence_char = seq[0]
                fence_len = len(seq)
                continue

        out_lines.append(line)

    return "\n".join(out_lines)


def strip_remaining_evidence_placeholders(markdown: str) -> Tuple[str, int]:
    """
    Final safety pass removing any leftover internal `[E#]` / `[E#, E#]` placeholders
    outside fenced code blocks (backtick or tilde) and URLs without altering code blocks
    or inventing citations.
    """
    if not markdown:
        return markdown or "", 0

    removed_count = 0
    in_fence = False
    fence_char = ""
    fence_len = 0
    new_lines: List[str] = []

    for ln in markdown.splitlines():
        if in_fence:
            new_lines.append(ln)
            if re.match(rf"^[ \t]{{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", ln):
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue

        m_open = re.match(r"^[ \t]{0,3}(`{3,}|~{3,})(.*)$", ln)
        if m_open:
            seq = m_open.group(1)
            rest = m_open.group(2) or ""
            if seq not in rest:
                in_fence = True
                fence_char = seq[0]
                fence_len = len(seq)
                new_lines.append(ln)
                continue

        if not UNRESOLVED_PLACEHOLDER_RE.search(ln) and not INTERNAL_PROMPT_LABEL_RE.search(ln) and "[" not in ln:
            new_lines.append(ln)
            continue

        parts = URL_SPLIT_RE.split(ln)
        for p_idx in range(0, len(parts), 2):
            seg = normalize_evidence_token_syntax(parts[p_idx])
            m_ev = UNRESOLVED_PLACEHOLDER_RE.findall(seg)
            m_lbl = INTERNAL_PROMPT_LABEL_RE.findall(seg)
            if m_ev or m_lbl:
                removed_count += len(m_ev) + len(m_lbl)
                seg = UNRESOLVED_PLACEHOLDER_RE.sub("", seg)
                seg = INTERNAL_PROMPT_LABEL_RE.sub("", seg)
                parts[p_idx] = _cleanup_punctuation(seg)
            else:
                parts[p_idx] = seg
        new_lines.append("".join(parts))

    result = "\n".join(new_lines)
    result = re.sub(r"\n{3,}", "\n\n", result).strip()
    return result, removed_count


class DocGroundingValidator:
    """
    Server-side citation resolver and grounding validator for RepoPilot Documentation v4.
    - Resolves single & grouped `[E#]` / `[E1, E2]` Evidence IDs into verified paths + lines.
    - Validates each ID independently against the evidence registry and its line claim.
    - Rejects/strips fabricated IDs, arbitrary LLM line numbers, and unsupported claims/paths.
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

        known_tech_dot_names: Set[str] = set(KNOWN_TECH_DOT_NAMES)
        for raw_tech in facts.get("technologies") or []:
            t_low = str(raw_tech or "").strip().lower()
            if not t_low:
                continue
            known_tech_dot_names.add(t_low)
            base_word = t_low.split()[0].rstrip(".")
            if base_word and not base_word.endswith(".js"):
                known_tech_dot_names.add(f"{base_word}.js")
            elif t_low.endswith(".js"):
                known_tech_dot_names.add(t_low)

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
            "known_tech_dot_names": known_tech_dot_names,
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
        anchor_owners: Dict[str, Set[str]] = {}

        for ev in evidence_registry or []:
            ev_id = ev.get("evidence_id")
            if not ev_id:
                continue
            by_id[ev_id] = ev
            span_key = (
                _normalize_path(ev.get("file_path") or ""),
                int(ev.get("start_line") or 1),
                int(ev.get("end_line") or 1),
            )
            by_exact_span.setdefault(span_key, []).append(ev)

            sym = (ev.get("symbol_name") or "").strip().lower()
            ftype = (ev.get("fact_type") or "").strip().lower()
            if sym and ftype not in {"code_chunk", "file_summary", "doc_section"}:
                anchor_owners.setdefault(sym, set()).add(ev_id)
                if ftype == "dependency_group" and sym.startswith("[dependency-groups]."):
                    grp_name = sym.split(".", 1)[1].strip()
                    if grp_name:
                        anchor_owners.setdefault(f"depgroup:{grp_name}", set()).add(ev_id)
            if ftype == "dependency_group" and sym == "[dependency-groups]":
                for kw in ev.get("keywords") or []:
                    if kw != "dependency-groups":
                        anchor_owners.setdefault(f"depgroup:{kw}", set()).add(ev_id)
            if ftype == "entrypoint":
                anchor_owners.setdefault("entrypoint", set()).add(ev_id)
            if ftype == "native_fallback":
                anchor_owners.setdefault("native_fallback", set()).add(ev_id)
                for kw in ev.get("keywords") or []:
                    if kw and kw not in {"native_fallback", "fallback", "importerror"} and not kw.endswith((".py", ".c", ".h")):
                        anchor_owners.setdefault(kw, set()).add(ev_id)
            for kw in ev.get("keywords") or []:
                if kw in {
                    "requires-python",
                    "[dependency-groups]",
                    "dependency-groups",
                    "[build-system]",
                    "build-system",
                    "[tool.pytest.ini_options]",
                    "[tool.tox.env_run_base]",
                    "env_tmp_dir",
                    "get_delta",
                    "do_escape",
                    "_speedups",
                    "native_fallback",
                }:
                    anchor_owners.setdefault(kw, set()).add(ev_id)

        return by_id, by_exact_span, anchor_owners

    @staticmethod
    def _extract_strong_anchors_from_line(
        line: str,
        anchor_owners: Dict[str, Set[str]],
    ) -> Set[str]:
        low = line.lower()
        found: Set[str] = set()

        # Strip bracketed evidence placeholders before inspecting identifiers
        line_clean = EVIDENCE_GROUP_RE.sub(" ", line)
        low_clean = line_clean.lower()

        if re.search(r"\bentrypoint\b", low_clean) and "entrypoint" in anchor_owners:
            # Only treat generic entrypoint line without a specific named symbol as an entrypoint anchor
            has_named_sym = any(
                f"`{k}`" in low_clean or f"{k}(" in low_clean
                for k in anchor_owners
                if k not in {"entrypoint"} and not k.startswith("[")
            )
            if not has_named_sym:
                found.add("entrypoint")

        # Backticked identifiers/signatures (exact symbol/group tokens)
        for bt in re.findall(r"`([^`\n]+)`", line_clean):
            bt_low = bt.strip().lower()
            head = bt_low.split("(", 1)[0].strip()
            for candidate in (bt_low, head):
                if candidate in anchor_owners:
                    found.add(candidate)
                if f"depgroup:{candidate}" in anchor_owners and (
                    "dependency" in low_clean or "group" in low_clean or "dev" in low_clean
                ):
                    found.add(f"depgroup:{candidate}")

        # Word-boundary symbol mentions in plain prose (e.g. "Markup, escape, escape_silent, and soft_str")
        for sym in anchor_owners:
            if sym.startswith(("depgroup:", "[")) or len(sym) < 3:
                continue
            if "." in sym:
                if re.search(rf"(?<![A-Za-z0-9_.]){re.escape(sym)}(?![A-Za-z0-9_])", low_clean):
                    found.add(sym)
            else:
                if re.search(rf"(?<![A-Za-z0-9_.]){re.escape(sym)}(?![A-Za-z0-9_])", low_clean):
                    found.add(sym)

        for anchor in anchor_owners:
            if anchor.startswith("[") or anchor in {
                "requires-python",
                "dependency-groups",
                "build-system",
                "env_tmp_dir",
                "get_delta",
                "do_escape",
                "_speedups",
            }:
                if anchor in low_clean:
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
        ev_ftype = (ev.get("fact_type") or "").strip().lower()

        # 1. File-path consistency check (skip URLs & current [E#] markers):
        # Allow verified cross-file evidence (`related_paths` on `native_fallback` / `c_extension`)
        # only when extracted evidence explicitly links the named sibling files.
        line_clean = EVIDENCE_GROUP_RE.sub(" ", line)
        line_wo_urls = re.sub(r"https?://[^\s)>\]]+", "", line_clean)
        explicit_files: Set[str] = set()
        for m in re.finditer(r"`?([A-Za-z0-9_.\-/]+?\.(?:py|pyi|js|jsx|ts|tsx|mjs|cjs|c|h|toml|json|ya?ml|md|rst|sql))`?", line_wo_urls):
            resolved = _resolve_repo_path(m.group(1), safe_paths)
            if resolved:
                explicit_files.add(resolved)
        ev_allowed_paths: Set[str] = {ev_path}
        if ev_ftype in {"native_fallback", "c_extension"}:
            for rp in ev.get("related_paths") or []:
                norm_rp = _normalize_path(str(rp or ""))
                if norm_rp and norm_rp in safe_paths:
                    ev_allowed_paths.add(norm_rp)
        if explicit_files and not (explicit_files & ev_allowed_paths):
            return False, (
                f"Removed mismatched citation `{ev_id}` (`{ev_path}` does not match "
                f"referenced file {', '.join(sorted(explicit_files))})."
            )

        # 2. Symbol / claim-level consistency check:
        matched_anchors = DocGroundingValidator._extract_strong_anchors_from_line(line, anchor_owners)
        if matched_anchors:
            ev_sym = (ev.get("symbol_name") or "").strip().lower()
            ev_kws = {str(k).lower() for k in (ev.get("keywords") or [])}

            supports_any = False
            for anc in matched_anchors:
                owners = anchor_owners.get(anc, set())
                if ev_id in owners or anc == ev_sym or anc in ev_kws:
                    supports_any = True
                    break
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

        markdown = normalize_markdown_fences(markdown)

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
        fence_char = ""
        fence_len = 0
        fence_lang = ""
        current_h2 = ""
        current_h3 = ""
        skip_ungrounded_db_section = False
        dropped_empty_fence_check = False

        for line in lines:
            stripped = line.strip()

            if in_fence:
                if re.match(rf"^[ \t]{{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", line):
                    in_fence = False
                    fence_char = ""
                    fence_len = 0
                    fence_lang = ""
                    if not skip_ungrounded_db_section:
                        if dropped_empty_fence_check and out_lines and out_lines[-1].strip().startswith(("```", "~~~")):
                            out_lines.pop()
                        else:
                            out_lines.append(line)
                    dropped_empty_fence_check = False
                    continue
            else:
                m_open = re.match(r"^[ \t]{0,3}(`{3,}|~{3,})(.*)$", line)
                if m_open:
                    seq = m_open.group(1)
                    rest = m_open.group(2) or ""
                    if seq not in rest:
                        in_fence = True
                        fence_char = seq[0]
                        fence_len = len(seq)
                        fence_lang = rest.strip().lower()
                        if not skip_ungrounded_db_section:
                            out_lines.append(line)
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

            # 5. Validate Runtime Dependencies bullets strictly
            if "runtime dependencies" in current_h3 and stripped.startswith("- "):
                m_dep = re.search(r"`([^`]+)`", stripped)
                if m_dep:
                    dep_tok = _normalize_pkg_token(m_dep.group(1))
                    if dep_tok and dep_tok not in allowed["runtime_pkgs"]:
                        warnings.append(f"Removed unsupported runtime dependency `{dep_tok}`.")
                        removed += 1
                        continue

            # 6. Validate Public API signatures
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
                    return f"`{resolved_fp}`"

                url_parts = URL_SPLIT_RE.split(line)
                for idx in range(0, len(url_parts), 2):
                    url_parts[idx] = RAW_LINE_CITATION_RE.sub(_validate_raw_line_citation, url_parts[idx])
                line = "".join(url_parts)

            # 7b. Strip internal prompt labels & normalize evidence token formats (`[`E98`]`, `[E110]‑[E111]`, `[E1–E4]`)
            if "[" in line or "(E" in line:
                url_parts = URL_SPLIT_RE.split(line)
                for idx in range(0, len(url_parts), 2):
                    seg = normalize_evidence_token_syntax(url_parts[idx])
                    if INTERNAL_PROMPT_LABEL_RE.search(seg):
                        lbl_matches = INTERNAL_PROMPT_LABEL_RE.findall(seg)
                        removed_citations += len(lbl_matches)
                        warnings.append(f"Removed leaked internal prompt label(s): {', '.join(lbl_matches[:3])}.")
                        seg = INTERNAL_PROMPT_LABEL_RE.sub("", seg)
                    url_parts[idx] = seg
                line = _cleanup_punctuation("".join(url_parts))

            # 8. Resolve single, grouped, and bounded ranged `[E#]` / `[E1, E3-E5]` evidence IDs independently
            if EVIDENCE_GROUP_RE.search(line):
                resolved_on_line: Set[str] = set()
                line_wo_tags = EVIDENCE_GROUP_RE.sub(" ", line)

                def _resolve_segment_with_adj_dedupe(seg: str) -> str:
                    nonlocal removed_citations, resolved_citations
                    out_parts: List[str] = []
                    last_end = 0
                    for m_grp in EVIDENCE_GROUP_RE.finditer(seg):
                        out_parts.append(seg[last_end:m_grp.start()])
                        last_end = m_grp.end()

                        open_paren = m_grp.group(1) or ""
                        id_list_str = m_grp.group(2) or m_grp.group(4) or m_grp.group(5) or ""
                        wrapped = bool(open_paren or (m_grp.group(5) is not None))

                        raw_ids, skipped_ranges = _expand_evidence_token_list(id_list_str, warnings)
                        removed_citations += skipped_ranges
                        seen_in_group: Set[str] = set()
                        resolved_items: List[str] = []
                        resolved_evs: List[Dict[str, Any]] = []

                        for ev_id in raw_ids:
                            if ev_id in seen_in_group:
                                continue
                            seen_in_group.add(ev_id)

                            ev = ev_by_id.get(ev_id)
                            if not ev:
                                removed_citations += 1
                                warnings.append(f"Removed fabricated evidence ID `[{ev_id}]`.")
                                continue

                            ok, err_msg = self._evidence_supports_line(line, ev, anchor_owners, safe_paths)
                            if not ok:
                                removed_citations += 1
                                if err_msg:
                                    warnings.append(err_msg)
                                continue

                            formatted = _format_evidence_citation(ev)
                            if ev.get("fact_type") in {"entrypoint", "file_summary"} and formatted in line_wo_tags:
                                # Bare entrypoint path already written in line; don't echo redundant path
                                resolved_citations += 1
                                continue
                            if formatted in resolved_on_line or formatted in line_wo_tags:
                                continue

                            resolved_on_line.add(formatted)
                            resolved_citations += 1
                            resolved_items.append(formatted)
                            resolved_evs.append(ev)

                        if not resolved_items:
                            continue

                        joined = "; ".join(resolved_items)
                        if wrapped:
                            replacement = f"({joined})"
                        elif len(resolved_items) > 1:
                            replacement = f"({joined})"
                        else:
                            replacement = joined

                        # Prevent duplicate adjacent file references when preceding token names the same file:
                        # e.g. `pre-commit hooks (`.pre-commit-config.yaml`) [E8]` -> `pre-commit hooks (`.pre-commit-config.yaml` (lines 1-18))`
                        # or `*(Source: `README.md` [E4])*` -> `*(Source: `README.md` (lines 14-33))*`
                        if len(resolved_evs) == 1:
                            fp_norm = _normalize_path(resolved_evs[0].get("file_path") or "")
                            prefix_so_far = "".join(out_parts)
                            m_adj_paren = re.search(
                                rf"\(\s*`?{re.escape(fp_norm)}`?\s*\)\s*$",
                                prefix_so_far,
                            )
                            m_adj_bare = (
                                None
                                if m_adj_paren
                                else re.search(
                                    rf"(?<![A-Za-z0-9_.\-/])`?{re.escape(fp_norm)}`?\s*$",
                                    prefix_so_far,
                                )
                            )
                            if m_adj_paren:
                                trimmed_prefix = prefix_so_far[: m_adj_paren.start()] + f"({resolved_items[0]})"
                                out_parts = [trimmed_prefix]
                                continue
                            if m_adj_bare:
                                trimmed_prefix = prefix_so_far[: m_adj_bare.start()] + resolved_items[0]
                                out_parts = [trimmed_prefix]
                                continue

                        out_parts.append(replacement)

                    out_parts.append(seg[last_end:])
                    return "".join(out_parts)

                url_parts = URL_SPLIT_RE.split(line)
                for idx in range(0, len(url_parts), 2):
                    url_parts[idx] = _resolve_segment_with_adj_dedupe(url_parts[idx])
                line = _cleanup_punctuation("".join(url_parts))

            # 9. Validate all remaining source file paths outside external links
            cleaned_line = self._sanitize_unverified_file_paths(
                line,
                safe_paths,
                warnings,
                known_tech_dot_names=allowed.get("known_tech_dot_names"),
            )
            if cleaned_line != line:
                removed += 1
            out_lines.append(cleaned_line)

        result_md = "\n".join(out_lines)
        # Final validation sweep: guarantee zero unresolved `[E#]` placeholders escape into rendered/cached Markdown
        result_md, extra_removed = strip_remaining_evidence_placeholders(result_md)
        if extra_removed:
            removed_citations += extra_removed
            warnings.append(f"Removed {extra_removed} unresolved evidence placeholder(s) in final safety pass.")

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
        known_tech_dot_names: Optional[Set[str]] = None,
    ) -> str:
        if not safe_paths:
            return line

        tech_names = known_tech_dot_names if known_tech_dot_names is not None else KNOWN_TECH_DOT_NAMES
        parts = URL_SPLIT_RE.split(line)
        for idx in range(0, len(parts), 2):
            seg = parts[idx]

            def _replace(match: re.Match) -> str:
                full = match.group(0)
                ticks = match.group(1)
                candidate = match.group(2)
                cand_low = candidate.lower()
                if cand_low.startswith(("e.g.", "i.e.")):
                    return full
                if _path_exists_in_repo(candidate, safe_paths):
                    return full

                # Distinguish technology/framework brand names (Node.js, Express.js, Next.js, Vue.js, Nuxt.js, Deno.js)
                # from actual unverified file paths without weakening path-traversal or filename validation.
                has_path_sep = "/" in candidate or candidate.startswith((".", "~"))
                has_line_suffix = len(full) > (len(candidate) + (2 if ticks else 0))
                if not has_path_sep and not has_line_suffix:
                    if cand_low in tech_names:
                        return full
                    if not ticks and re.match(r"^[A-Z][A-Za-z0-9]*\.js$", candidate):
                        return full

                if "/" in candidate or posixpath.splitext(candidate)[1].lower() in {
                    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".c", ".h", ".toml", ".yaml", ".yml", ".json", ".sql"
                }:
                    warnings.append(f"Flagged unverified file path reference `{candidate}`.")
                    return f"{ticks}{candidate}{ticks} *(unverified path)*"
                return full

            parts[idx] = CANDIDATE_PATH_RE.sub(_replace, seg)

        return "".join(parts)
