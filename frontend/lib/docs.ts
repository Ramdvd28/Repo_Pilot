import type { ChunkSource, DocSection } from "../types/repo";
import { buildFileCitationUrl } from "./citations";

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
    const url = buildFileCitationUrl(
      repoId,
      src.file_path,
      src.start_line,
      src.end_line
    );
    if (!url) continue;

    const dedupeKey = `${src.file_path}:${src.start_line}-${src.end_line}`;
    if (seen.has(dedupeKey)) continue;
    seen.add(dedupeKey);

    const lineLabel =
      src.start_line && src.end_line && src.end_line > src.start_line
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

/**
 * Formats markdown content for clean README.md export.
 */
export function prepareReadmeExportContent(markdown: string): string {
  const normalized = (markdown || "").replace(/\r\n/g, "\n").trim();
  return normalized ? `${normalized}\n` : "";
}
