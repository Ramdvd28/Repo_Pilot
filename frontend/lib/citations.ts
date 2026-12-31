import type { ChunkSource } from "../types/repo";

export interface LineRange {
  startLine: number;
  endLine: number;
}

const FENCED_CODE_BLOCK_RE = /(```[\s\S]*?```|~~~[\s\S]*?~~~)/g;

// Matches existing Markdown links `[...](...)`, images `![...](...)`, or inline URLs so we never rewrite them.
const PROTECTED_SEGMENT_RE =
  /(!?\[[^\]\n]*\]\([^)\n]+\)|<a\b[^>]*>[\s\S]*?<\/a>|https?:\/\/[^\s)>\]]+)/gi;

// Matches inline file citations with optional backticks and optional line/range suffix:
// Examples:
// - `src/markupsafe/__init__.py` (lines 24–40)
// - src/markupsafe/__init__.py lines 45–47
// - src/markupsafe/__init__.py, lines 45–47
// - `src/markupsafe/__init__.py` lines 45–47
// - src/markupsafe/__init__.py lines 45 to 47
// - src/markupsafe/__init__.py (line 24)
// - src/markupsafe/__init__.py:45-47
// - src/markupsafe/__init__.py#L45-L47
// - src/markupsafe/__init__.py L45
// - `src/markupsafe/__init__.py`
const CITATION_CANDIDATE_RE =
  /(`?)([A-Za-z0-9_.\-/]+?\.[A-Za-z0-9_]+)\1(?:\s*\(\s*(?:lines?\b\s*|L\s*)(\d+)(?:\s*(?:[-–—]|\bto)\s*L?(\d+))?\s*\)|(?:\s*,\s*|\s+)(?:lines?\b\s*|L\s*)(\d+)(?:\s*(?:[-–—]|\bto)\s*L?(\d+))?|(?::L?|#L)(\d+)(?:\s*(?:[-–—]|\bto)\s*L?(\d+))?)?/gi;

export function normalizeRepoPath(rawPath: string): string {
  const trimmed = rawPath.trim().replace(/\\/g, "/");
  return trimmed.replace(/^\.\//, "");
}

export function isSafeRepoFilePath(rawPath: string | null | undefined): boolean {
  if (!rawPath) return false;
  const trimmed = rawPath.trim();
  if (!trimmed) return false;
  if (/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(trimmed)) return false;

  const normalized = trimmed.replace(/\\/g, "/");
  if (normalized.startsWith("/")) return false;
  if (normalized.includes("\0")) return false;

  const segments = normalized.split("/");
  if (segments.some((seg) => seg === "..")) return false;

  return normalizeRepoPath(normalized).length > 0;
}

export function parsePositiveInt(
  value: string | number | null | undefined
): number | null {
  if (value === null || value === undefined || value === "") return null;
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isInteger(num) || num < 1) return null;
  return num;
}

export function parseLineRange(
  rawStart: string | number | null | undefined,
  rawEnd: string | number | null | undefined,
  fallbackStart?: number | null,
  fallbackEnd?: number | null
): LineRange | null {
  const parsedStart = parsePositiveInt(rawStart);
  const parsedEnd = parsePositiveInt(rawEnd);

  if (parsedStart !== null) {
    const end = parsedEnd !== null ? Math.max(parsedStart, parsedEnd) : parsedStart;
    return { startLine: parsedStart, endLine: end };
  }

  if (fallbackStart !== null && fallbackStart !== undefined && fallbackStart >= 1) {
    const safeStart = Math.floor(fallbackStart);
    const safeEnd =
      fallbackEnd !== null && fallbackEnd !== undefined && fallbackEnd >= safeStart
        ? Math.floor(fallbackEnd)
        : safeStart;
    return { startLine: safeStart, endLine: safeEnd };
  }

  return null;
}

export function clampLineRange(
  startLine: number | null | undefined,
  endLine: number | null | undefined,
  totalLines: number
): LineRange | null {
  if (!Number.isFinite(totalLines) || totalLines < 1) return null;
  const start = parsePositiveInt(startLine);
  if (start === null) return null;

  const maxLine = Math.floor(totalLines);
  const clampedStart = Math.min(Math.max(1, start), maxLine);
  const rawEnd = parsePositiveInt(endLine) ?? clampedStart;
  const clampedEnd = Math.min(Math.max(clampedStart, rawEnd), maxLine);

  return { startLine: clampedStart, endLine: clampedEnd };
}

export function buildFileCitationUrl(
  repoId: string,
  filePath: string,
  startLine?: number | null,
  endLine?: number | null
): string | null {
  if (!repoId || !isSafeRepoFilePath(filePath)) return null;

  const normalizedPath = normalizeRepoPath(filePath);
  const params = new URLSearchParams();
  params.set("path", normalizedPath);

  const range = parseLineRange(startLine, endLine);
  if (range) {
    params.set("start", String(range.startLine));
    params.set("end", String(range.endLine));
  }

  return `/repo/${encodeURIComponent(repoId)}/files?${params.toString()}`;
}

export function findMatchingSource(
  candidatePath: string,
  sources: ChunkSource[],
  requestedStart?: number | null,
  requestedEnd?: number | null
): ChunkSource | null {
  if (!isSafeRepoFilePath(candidatePath) || sources.length === 0) return null;

  const normalizedCandidate = normalizeRepoPath(candidatePath);
  let matching = sources.filter(
    (src) => normalizeRepoPath(src.file_path) === normalizedCandidate
  );

  // Fallback: allow unique suffix match (e.g. `__init__.py` matching `src/pkg/__init__.py`)
  if (matching.length === 0) {
    const suffixMatches = sources.filter((src) =>
      normalizeRepoPath(src.file_path).endsWith(`/${normalizedCandidate}`)
    );
    const uniquePaths = new Set(
      suffixMatches.map((src) => normalizeRepoPath(src.file_path))
    );
    if (uniquePaths.size === 1) {
      matching = suffixMatches;
    }
  }

  if (matching.length === 0) return null;

  if (requestedStart !== null && requestedStart !== undefined) {
    const reqEnd = requestedEnd ?? requestedStart;
    const overlapping = matching.find(
      (src) => src.start_line <= reqEnd && src.end_line >= requestedStart
    );
    if (overlapping) return overlapping;
  } else {
    const genericFileSource = matching.find(
      (src) => src.fact_type === "entrypoint" || src.fact_type === "file_summary"
    );
    if (genericFileSource) return genericFileSource;
  }

  return matching[0];
}

export function collapseDuplicateAdjacentCitations(segment: string): string {
  // 1. `(`file.ext`) `file.ext` (lines 1-18)` -> `(`file.ext` (lines 1-18))`
  let updated = segment.replace(
    /\(\s*(`?)([A-Za-z0-9_.\-/]+?\.[A-Za-z0-9_]+)\1\s*\)\s+(`?)([A-Za-z0-9_.\-/]+?\.[A-Za-z0-9_]+)\3(\s*(?:\(\s*(?:lines?\b\s*|L\s*)\d+[^)\n]*\)|(?:,\s*|\s+)(?:lines?\b\s*|L\s*)\d+(?:\s*(?:[-–—]|\bto)\s*L?\d+)?|(?::L?|#L)\d+(?:\s*(?:[-–—]|\bto)\s*L?\d+)?))/gi,
    (full, q1, p1: string, q2, p2: string, lineSuffix: string) => {
      if (normalizeRepoPath(p1) !== normalizeRepoPath(p2)) return full;
      return `(${q2}${p2}${q2}${lineSuffix})`;
    }
  );
  // 2. `` `file.ext` `file.ext` (lines 14-33) `` -> `` `file.ext` (lines 14-33) ``
  updated = updated.replace(
    /(`?)([A-Za-z0-9_.\-/]+?\.[A-Za-z0-9_]+)\1\s+(`?)([A-Za-z0-9_.\-/]+?\.[A-Za-z0-9_]+)\3(\s*(?:\(\s*(?:lines?\b\s*|L\s*)\d+[^)\n]*\)|(?:,\s*|\s+)(?:lines?\b\s*|L\s*)\d+(?:\s*(?:[-–—]|\bto)\s*L?\d+)?|(?::L?|#L)\d+(?:\s*(?:[-–—]|\bto)\s*L?\d+)?))/gi,
    (full, _q1, p1: string, q2, p2: string, lineSuffix: string) => {
      if (normalizeRepoPath(p1) !== normalizeRepoPath(p2)) return full;
      return `${q2}${p2}${q2}${lineSuffix}`;
    }
  );
  return updated;
}

function linkifyPlainSegment(
  segment: string,
  repoId: string,
  sources: ChunkSource[]
): string {
  const deduped = collapseDuplicateAdjacentCitations(segment);
  return deduped.replace(
    CITATION_CANDIDATE_RE,
    (
      fullMatch,
      _backtick: string,
      rawPath: string,
      parenStart?: string,
      parenEnd?: string,
      wordStart?: string,
      wordEnd?: string,
      colonStart?: string,
      colonEnd?: string
    ) => {
      const parsedRange = parseLineRange(
        parenStart ?? wordStart ?? colonStart,
        parenEnd ?? wordEnd ?? colonEnd
      );
      const matchedSource = findMatchingSource(
        rawPath,
        sources,
        parsedRange?.startLine,
        parsedRange?.endLine
      );

      if (!matchedSource) {
        return fullMatch;
      }

      const omitRangeForBareDoc =
        !parsedRange && Boolean(matchedSource.fact_type);

      const resolvedRange = omitRangeForBareDoc
        ? null
        : parseLineRange(
            parsedRange?.startLine,
            parsedRange?.endLine,
            matchedSource.start_line,
            matchedSource.end_line
          );

      const url = buildFileCitationUrl(
        repoId,
        matchedSource.file_path,
        resolvedRange?.startLine,
        resolvedRange?.endLine
      );

      if (!url) {
        return fullMatch;
      }

      return `[${fullMatch}](${url})`;
    }
  );
}

function linkifyOutsideLinks(
  text: string,
  repoId: string,
  sources: ChunkSource[]
): string {
  const parts = text.split(PROTECTED_SEGMENT_RE);
  return parts
    .map((part, idx) => {
      // Odd indices are matched protected segments (Markdown links, URLs, HTML <a> tags)
      if (idx % 2 === 1) return part;
      return linkifyPlainSegment(part, repoId, sources);
    })
    .join("");
}

/**
 * Rewrites validated inline RAG file citations in Markdown responses into clickable
 * deep links pointing to `/repo/{repoId}/files?path=...&start=...&end=...`.
 *
 * Preserves fenced code blocks, existing Markdown links, and external URLs,
 * and skips file paths that do not match the structured RAG `sources` array.
 */
export function linkifyInlineCitations(
  markdown: string,
  repoId?: string,
  sources?: ChunkSource[]
): string {
  if (!markdown || !repoId || !sources || sources.length === 0) {
    return markdown;
  }

  const blocks = markdown.split(FENCED_CODE_BLOCK_RE);
  return blocks
    .map((block, idx) => {
      // Odd indices are fenced code blocks
      if (idx % 2 === 1) return block;
      return linkifyOutsideLinks(block, repoId, sources);
    })
    .join("");
}
