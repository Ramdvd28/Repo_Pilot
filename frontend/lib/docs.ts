import type { ChunkSource, DocSection } from "../types/repo";
import {
  buildFileCitationUrl,
  collapseDuplicateAdjacentCitations,
  findMatchingSource,
  isSafeRepoFilePath,
  normalizeRepoPath,
  parseLineRange,
} from "./citations";

/**
 * Generates a deterministic, URL-safe HTML heading anchor ID matching rendered markdown headings.
 */
export function slugifyHeading(text: string): string {
  return text
    .toLowerCase()
    .trim()
    .replace(/[`*_~[\]()]/g, "")
    .replace(/[^a-z0-9\s-]/g, "")
    .replace(/\s+/g, "-")
    .replace(/-+/g, "-")
    .replace(/^-|-$/g, "");
}

/**
 * Builds a reliable Table of Contents list from rendered Markdown H2 headings,
 * falling back to backend-provided DocSection descriptors.
 */
export function resolveTocSections(
  markdown: string,
  backendSections?: DocSection[]
): DocSection[] {
  if (markdown && markdown.trim()) {
    const extracted: DocSection[] = [];
    const seen = new Set<string>();
    const lines = markdown.split(/\r?\n/);
    let inFence = false;

    for (const rawLine of lines) {
      const trimmed = rawLine.trim();
      if (trimmed.startsWith("```") || trimmed.startsWith("~~~")) {
        inFence = !inFence;
        continue;
      }
      if (inFence) continue;

      const match = /^##\s+(.+?)\s*$/.exec(trimmed);
      if (!match) continue;

      const title = match[1].trim();
      const baseSlug = slugifyHeading(title);
      if (!baseSlug) continue;

      let id = baseSlug;
      let counter = 2;
      while (seen.has(id)) {
        id = `${baseSlug}-${counter}`;
        counter += 1;
      }
      seen.add(id);
      extracted.push({ id, title });
    }

    if (extracted.length > 0) {
      return extracted;
    }
  }

  return (backendSections || []).map((sec) => ({
    id: sec.id || slugifyHeading(sec.title),
    title: sec.title,
  }));
}

export interface ValidatedDocSource {
  source: ChunkSource;
  url: string;
  label: string;
}

/**
 * Validates and formats documentation source references for safe File Explorer deep linking.
 */
export function buildValidatedDocSources(
  repoId: string,
  sources?: ChunkSource[]
): ValidatedDocSource[] {
  if (!repoId || !sources || sources.length === 0) return [];

  const seen = new Set<string>();
  const result: ValidatedDocSource[] = [];

  for (const src of sources) {
    const isGenericFile =
      src.fact_type === "entrypoint" || src.fact_type === "file_summary";
    const url = buildFileCitationUrl(
      repoId,
      src.file_path,
      isGenericFile ? undefined : src.start_line,
      isGenericFile ? undefined : src.end_line
    );
    if (!url) continue;

    const dedupeKey = isGenericFile
      ? `${src.file_path}:generic`
      : `${src.file_path}:${src.start_line}-${src.end_line}`;
    if (seen.has(dedupeKey)) continue;
    seen.add(dedupeKey);

    const lineLabel = isGenericFile
      ? ""
      : src.start_line && src.end_line && src.end_line > src.start_line
        ? `lines ${src.start_line}–${src.end_line}`
        : src.start_line
          ? `line ${src.start_line}`
          : "";

    result.push({
      source: src,
      url,
      label: lineLabel ? `${src.file_path} (${lineLabel})` : src.file_path,
    });
  }

  return result;
}

export interface ReadmeExportOptions {
  owner?: string;
  name?: string;
  defaultBranch?: string;
  commitSha?: string | null;
  sources?: ChunkSource[];
}

const FENCED_CODE_BLOCK_RE = /(```[\s\S]*?```|~~~[\s\S]*?~~~)/g;
const INTERNAL_REPO_LINK_RE =
  /\[([^\]\n]+)\]\(\/repo\/[^/\s]+\/files\?([^)\n]+)\)/g;
const PROTECTED_EXTERNAL_LINK_RE =
  /(!?\[[^\]\n]*\]\([^)\n]+\)|https?:\/\/[^\s)>\]]+)/gi;
const EXPORT_CITATION_RE =
  /(`?)([A-Za-z0-9_.\-/]+?\.[A-Za-z0-9_]+)\1(?:\s*\(\s*(?:lines?\b\s*|L\s*)(\d+)(?:\s*(?:[-–—]|\bto)\s*L?(\d+))?\s*\)|(?:\s*,\s*|\s+)(?:lines?\b\s*|L\s*)(\d+)(?:\s*(?:[-–—]|\bto)\s*L?(\d+))?|(?::L?|#L)(\d+)(?:\s*(?:[-–—]|\bto)\s*L?(\d+))?)?/gi;
const EXPORT_EVIDENCE_UNIT =
  "`?E\\d+`?(?:\\s*[-\\u2010-\\u2015\\u2212]\\s*`?E\\d+`?)?";
const EXPORT_EVIDENCE_LIST = `${EXPORT_EVIDENCE_UNIT}(?:\\s*[,;]\\s*${EXPORT_EVIDENCE_UNIT})*`;
const EXPORT_UNRESOLVED_PLACEHOLDER_RE = new RegExp(
  "`?(?:(\\(\\s*)\\[\\s*" +
    EXPORT_EVIDENCE_LIST +
    "\\s*\\](\\s*\\))|\\[\\s*" +
    EXPORT_EVIDENCE_LIST +
    "\\s*\\]|\\(\\s*" +
    EXPORT_EVIDENCE_LIST +
    "\\s*\\))`?",
  "g"
);
const EXPORT_ADJACENT_EVIDENCE_RANGE_RE =
  /`?\[\s*`?E\d+`?\s*\]`?\s*[-\u2010-\u2015\u2212]\s*`?\[\s*`?E\d+`?\s*\]`?/g;
const EXPORT_INTERNAL_LABEL_RE =
  /\[\s*(?:TESTING_INSTALL_EXAMPLES|MANIFESTS_AND_RUNTIME|ARCHITECTURE_AND_DEPENDENCIES|ROUTES_AND_MODELS|PUBLIC_API|IDENTITY|EXCERPTS|EVIDENCE_REGISTRY|EVIDENCE\s+LIST|DEPENDENCY_GROUPS|TESTS?\s+COUNT\s*:\s*\d+|VERIFIED(?:\s+DETERMINISTIC)?\s+FACTS|implicit(?:\s+from\s+[^\]\n]+)?|architecture\s+component(?:\s+evidence)?|architecture\s+evidence|README\s+contribution\s+section)\s*\](?!\()/gi;
const INVISIBLE_FORMAT_CHARS_RE = /[\u200b-\u200f\u202a-\u202e\u2060\ufeff]/g;

export function stripDocInternalArtifactsOutsideFences(markdown: string): string {
  if (!markdown) return markdown || "";
  return markdown
    .split(FENCED_CODE_BLOCK_RE)
    .map((block, idx) => {
      if (idx % 2 === 1) return block;
      const parts = block.split(PROTECTED_EXTERNAL_LINK_RE);
      return parts
        .map((part, pIdx) => {
          if (pIdx % 2 === 1) return part;
          return part
            .replace(INVISIBLE_FORMAT_CHARS_RE, "")
            .replace(EXPORT_ADJACENT_EVIDENCE_RANGE_RE, "")
            .replace(EXPORT_UNRESOLVED_PLACEHOLDER_RE, "")
            .replace(EXPORT_INTERNAL_LABEL_RE, "")
            .replace(/\(\s*[,;]*\s*\)/g, "")
            .replace(/\(\s*[,;]+\s*/g, "(")
            .replace(/\s*[,;]+\s*\)/g, ")")
            .replace(/[ \t]{2,}/g, " ")
            .replace(/[ \t]+([.,;:])/g, "$1");
        })
        .join("");
    })
    .join("");
}

export function isValidGitCommitSha(sha?: string | null): boolean {
  if (!sha) return false;
  return /^[0-9a-f]{40}$/i.test(sha.trim());
}

export function buildGitHubBlobUrl(params: {
  owner?: string;
  name?: string;
  ref?: string | null;
  filePath: string;
  startLine?: number | null;
  endLine?: number | null;
}): string | null {
  const { owner, name, ref, filePath, startLine, endLine } = params;
  if (!owner || !name || !ref || !isSafeRepoFilePath(filePath)) return null;

  const cleanOwner = encodeURIComponent(owner.trim());
  const cleanName = encodeURIComponent(name.trim());
  const cleanRef = ref
    .trim()
    .split("/")
    .map((seg) => encodeURIComponent(seg))
    .join("/");
  const cleanPath = normalizeRepoPath(filePath)
    .split("/")
    .map((seg) => encodeURIComponent(seg))
    .join("/");

  const range = parseLineRange(startLine, endLine);
  const hash =
    range && range.startLine >= 1
      ? range.endLine > range.startLine
        ? `#L${range.startLine}-L${range.endLine}`
        : `#L${range.startLine}`
      : "";

  return `https://github.com/${cleanOwner}/${cleanName}/blob/${cleanRef}/${cleanPath}${hash}`;
}

function convertSegmentToGitHubLinks(
  text: string,
  owner: string,
  name: string,
  ref: string,
  sources: ChunkSource[]
): string {
  // 1. Convert any existing internal `/repo/{id}/files?path=...` links to verified GitHub links
  let updated = text.replace(INTERNAL_REPO_LINK_RE, (full, label, queryStr) => {
    const qs = new URLSearchParams(queryStr);
    const rawPath = qs.get("path");
    if (!rawPath) return full;
    const matched = findMatchingSource(
      rawPath,
      sources,
      qs.get("start") ? Number(qs.get("start")) : undefined,
      qs.get("end") ? Number(qs.get("end")) : undefined
    );
    if (!matched) return full;
    const range = parseLineRange(
      qs.get("start"),
      qs.get("end"),
      matched.start_line,
      matched.end_line
    );
    const ghUrl = buildGitHubBlobUrl({
      owner,
      name,
      ref,
      filePath: matched.file_path,
      startLine: range?.startLine,
      endLine: range?.endLine,
    });
    return ghUrl ? `[${label}](${ghUrl})` : full;
  });

  // 2. Convert verified inline citations outside existing Markdown links/URLs
  const parts = updated.split(PROTECTED_EXTERNAL_LINK_RE);
  updated = parts
    .map((part, idx) => {
      if (idx % 2 === 1) return part;
      const deduped = collapseDuplicateAdjacentCitations(part);
      return deduped.replace(
        EXPORT_CITATION_RE,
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
          if (!matchedSource) return fullMatch;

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
          const ghUrl = buildGitHubBlobUrl({
            owner,
            name,
            ref,
            filePath: matchedSource.file_path,
            startLine: resolvedRange?.startLine,
            endLine: resolvedRange?.endLine,
          });
          return ghUrl ? `[${fullMatch}](${ghUrl})` : fullMatch;
        }
      );
    })
    .join("");

  return updated;
}

/**
 * Formats markdown content for portable README.md export.
 * When repository metadata + verified sources are supplied, converts verified
 * citations into clickable GitHub blob links (preferring valid commit SHAs when
 * available, otherwise falling back to defaultBranch without inventing SHAs).
 */
export function prepareReadmeExportContent(
  markdown: string,
  options?: ReadmeExportOptions
): string {
  const normalized = (markdown || "").replace(/\r\n/g, "\n").trim();
  if (!normalized) return "";

  const sanitizedBase = stripDocInternalArtifactsOutsideFences(normalized);

  const owner = options?.owner;
  const name = options?.name;
  const ref = isValidGitCommitSha(options?.commitSha)
    ? options!.commitSha!.trim()
    : options?.defaultBranch || null;
  const sources = options?.sources || [];

  if (!owner || !name || !ref || sources.length === 0) {
    return `${sanitizedBase}\n`;
  }

  const converted = sanitizedBase
    .split(FENCED_CODE_BLOCK_RE)
    .map((block, idx) =>
      idx % 2 === 1
        ? block
        : convertSegmentToGitHubLinks(block, owner, name, ref, sources)
    )
    .join("");

  return `${converted}\n`;
}
