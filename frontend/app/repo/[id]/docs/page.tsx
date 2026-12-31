"use client";

import { useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import {
  BookOpen,
  Loader2,
  RefreshCw,
  ArrowLeft,
  Sparkles,
  Copy,
  Check,
  FileText,
  Download,
  Clock,
  AlertTriangle,
  ListTree,
  FileCode2,
  X,
} from "lucide-react";
import { api, ApiError } from "@/services/api";
import { Repository, TechDocsResponse } from "@/types/repo";
import { RepoNotFound } from "@/components/RepoNotFound";
import { MarkdownRenderer } from "@/components/MarkdownRenderer";
import {
  buildValidatedDocSources,
  prepareReadmeExportContent,
  resolveTocSections,
} from "@/lib/docs";

function formatTimestamp(isoString?: string | null): string | null {
  if (!isoString) return null;
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function TechnicalDocsPage() {
  const params = useParams();
  const repoId = params.id as string;

  const [repo, setRepo] = useState<Repository | null>(null);
  const [docs, setDocs] = useState<TechDocsResponse | null>(null);
  const [copied, setCopied] = useState(false);

  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [progressStage, setProgressStage] = useState<string>("");
  const [fatalError, setFatalError] = useState<string | null>(null);
  const [genError, setGenError] = useState<string | null>(null);
  const [activeSectionId, setActiveSectionId] = useState<string>("");

  const loadDocs = async () => {
    setLoading(true);
    setFatalError(null);
    setGenError(null);
    try {
      const repoData = await api.getRepo(repoId);
      setRepo(repoData);

      const docsData = await api.getTechnicalDocs(repoId);
      setDocs(docsData);
    } catch (err) {
      if (err instanceof ApiError) {
        setFatalError(err.message);
      } else {
        setFatalError("Failed to load technical documentation.");
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (repoId) loadDocs();
  }, [repoId]);

  useEffect(() => {
    if (!generating) {
      setProgressStage("");
      return;
    }
    setProgressStage("Collecting indexed repository evidence and AST facts...");
    const timer1 = setTimeout(() => {
      setProgressStage("Analyzing dependencies, entrypoints, and architecture...");
    }, 1500);
    const timer2 = setTimeout(() => {
      setProgressStage("Synthesizing grounded documentation and source citations...");
    }, 3500);
    return () => {
      clearTimeout(timer1);
      clearTimeout(timer2);
    };
  }, [generating]);

  const handleGenerateDocs = async () => {
    if (generating) return;
    setGenerating(true);
    setGenError(null);
    try {
      const freshDocs = await api.generateTechnicalDocs(repoId);
      setDocs(freshDocs);
    } catch (err) {
      if (err instanceof ApiError) {
        setGenError(err.message);
      } else {
        setGenError("Failed to generate technical documentation. Please try again.");
      }
    } finally {
      setGenerating(false);
    }
  };

  const hasDocumentation = Boolean(docs?.documentation && docs.documentation.trim().length > 0);
  const isInsufficientOnly = docs?.status === "insufficient_evidence";

  const tocSections = useMemo(
    () => resolveTocSections(docs?.documentation || "", docs?.sections),
    [docs?.documentation, docs?.sections]
  );

  const validatedSources = useMemo(
    () => buildValidatedDocSources(repoId, docs?.sources),
    [repoId, docs?.sources]
  );

  const formattedGeneratedAt = useMemo(
    () => formatTimestamp(docs?.generated_at),
    [docs?.generated_at]
  );

  const handleCopyMarkdown = async () => {
    if (!docs?.documentation) return;
    await navigator.clipboard.writeText(docs.documentation);
    setCopied(true);
    setTimeout(() => setCopied(false), 2500);
  };

  const handleDownloadReadme = () => {
    if (!docs?.documentation) return;
    const content = prepareReadmeExportContent(docs.documentation, {
      owner: repo?.owner,
      name: repo?.name,
      defaultBranch: repo?.default_branch,
      commitSha: docs.commit_sha,
      sources: docs.sources || [],
    });
    const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "README.md";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  };

  const handleTocClick = (sectionId: string) => {
    setActiveSectionId(sectionId);
    const target = document.getElementById(sectionId);
    if (target) {
      target.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  };

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center min-h-[60vh] space-y-4">
        <Loader2 className="w-10 h-10 text-cyan-400 animate-spin" />
        <p className="text-sm text-gray-400">Loading Technical Documentation Suite...</p>
      </div>
    );
  }

  if (fatalError || !repo) {
    return <RepoNotFound repoId={repoId} message={fatalError} onRetry={loadDocs} />;
  }

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
      {/* Header Bar */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 bg-surface/80 border border-border p-5 rounded-2xl">
        <div className="flex items-center gap-3 min-w-0">
          <Link
            href={`/repo/${repoId}`}
            className="p-2 rounded-xl bg-gray-800 hover:bg-gray-700 text-gray-300 transition-colors border border-border shrink-0"
            title="Back to Repository Overview"
          >
            <ArrowLeft className="w-4 h-4" />
          </Link>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-base sm:text-lg font-bold text-white flex items-start sm:items-center gap-2 min-w-0 break-words">
                <BookOpen className="w-5 h-5 text-violet-400 shrink-0 mt-0.5 sm:mt-0" />
                <span className="break-words">
                  {repo.owner} / {repo.name} — Technical Documentation
                </span>
              </h1>
              {docs?.repository_type && docs.repository_type !== "unknown" && (
                <span className="px-2 py-0.5 rounded-full text-[11px] font-medium bg-violet-500/15 text-violet-300 border border-violet-500/30 capitalize">
                  {docs.repository_type}
                </span>
              )}
              {docs?.generation_mode === "deterministic_fallback" && (
                <span className="px-2 py-0.5 rounded-full text-[11px] font-medium bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">
                  Deterministic Fallback
                </span>
              )}
              {docs?.is_stale && (
                <span className="px-2 py-0.5 rounded-full text-[11px] font-medium bg-amber-500/15 text-amber-300 border border-amber-500/30">
                  Index updated · Stale
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-3 text-xs text-gray-400 mt-1">
              <span>Evidence-backed developer documentation & clickable source citations</span>
              {formattedGeneratedAt && (
                <span className="inline-flex items-center gap-1 text-gray-300">
                  <Clock className="w-3.5 h-3.5 text-cyan-400" />
                  Last generated: {formattedGeneratedAt}
                </span>
              )}
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {hasDocumentation && !isInsufficientOnly && (
            <>
              <button
                type="button"
                onClick={handleCopyMarkdown}
                className="px-3.5 py-2.5 rounded-xl bg-gray-800 hover:bg-gray-700 text-gray-200 border border-border text-xs font-semibold flex items-center gap-2 transition-colors"
              >
                {copied ? (
                  <>
                    <Check className="w-4 h-4 text-emerald-400" />
                    <span>Copied Markdown!</span>
                  </>
                ) : (
                  <>
                    <Copy className="w-4 h-4" />
                    <span>Copy Markdown</span>
                  </>
                )}
              </button>

              <button
                type="button"
                onClick={handleDownloadReadme}
                className="px-3.5 py-2.5 rounded-xl bg-gray-800 hover:bg-gray-700 text-gray-200 border border-border text-xs font-semibold flex items-center gap-2 transition-colors"
              >
                <Download className="w-4 h-4 text-cyan-400" />
                <span>Download README.md</span>
              </button>
            </>
          )}

          <button
            type="button"
            onClick={handleGenerateDocs}
            disabled={generating}
            className="px-5 py-2.5 rounded-xl bg-gradient-to-r from-violet-600 to-indigo-600 hover:from-violet-500 hover:to-indigo-500 text-white font-semibold text-xs transition-all shadow-lg shadow-violet-600/20 flex items-center justify-center gap-2 disabled:opacity-50"
          >
            {generating ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                <span>Generating Documentation...</span>
              </>
            ) : hasDocumentation && !isInsufficientOnly ? (
              <>
                <RefreshCw className="w-4 h-4" />
                <span>Regenerate Documentation</span>
              </>
            ) : (
              <>
                <Sparkles className="w-4 h-4" />
                <span>Generate Documentation</span>
              </>
            )}
          </button>
        </div>
      </div>

      {/* Generation Progress Banner */}
      {generating && (
        <div className="bg-violet-500/10 border border-violet-500/30 rounded-2xl p-4 flex items-center gap-3 text-xs text-violet-200">
          <Loader2 className="w-4 h-4 text-violet-400 animate-spin shrink-0" />
          <span>{progressStage || "Generating technical documentation..."}</span>
        </div>
      )}

      {/* Non-fatal Generation Error Banner (preserves prior cached docs underneath) */}
      {genError && (
        <div className="bg-rose-500/10 border border-rose-500/30 rounded-2xl p-4 flex items-start justify-between gap-3 text-xs text-rose-200">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
            <div className="space-y-1">
              <p className="font-semibold text-rose-300">Documentation generation failed</p>
              <p>{genError}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setGenError(null)}
            className="text-rose-300 hover:text-white p-1"
            aria-label="Dismiss error"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Stale / Insufficient Evidence / Truncation Notices */}
      {hasDocumentation && docs?.is_stale && (
        <div className="bg-amber-500/10 border border-amber-500/30 rounded-2xl p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs text-amber-200">
          <div className="flex items-center gap-2.5">
            <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
            <span>
              Indexed repository files have changed since this documentation was generated. Regenerate to reflect recent updates.
            </span>
          </div>
          <button
            type="button"
            onClick={handleGenerateDocs}
            disabled={generating}
            className="px-3 py-1.5 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 font-semibold shrink-0 transition-colors"
          >
            Refresh Now
          </button>
        </div>
      )}

      {docs?.insufficient_evidence && (
        <div className="bg-amber-500/10 border border-amber-500/30 rounded-2xl p-4 flex items-start gap-2.5 text-xs text-amber-200">
          <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
          <span>
            {isInsufficientOnly
              ? "Insufficient repository evidence: no indexed files were found. Ingest the repository first so documentation can cite real source files."
              : "Some indexed files had incomplete code chunks. Unverified details were omitted rather than guessed."}
          </span>
        </div>
      )}

      {docs?.truncated && (
        <div className="bg-amber-500/10 border border-amber-500/30 rounded-2xl p-4 flex items-start gap-2.5 text-xs text-amber-200">
          <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
          <span>
            The AI response reached its output limit and may be truncated. Try regenerating if trailing sections appear incomplete.
          </span>
        </div>
      )}

      {docs?.validation_warnings && docs.validation_warnings.length > 0 && (
        <div className="bg-amber-500/10 border border-amber-500/30 rounded-2xl p-4 space-y-1 text-xs text-amber-200">
          <div className="flex items-center gap-2 font-semibold text-amber-300">
            <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
            <span>Grounding validator filtered {docs.validation_warnings.length} unsupported claim(s)</span>
          </div>
        </div>
      )}

      {/* Main Content Layout */}
      {hasDocumentation ? (
        <div className="grid grid-cols-1 lg:grid-cols-4 gap-6 items-start">
          {/* Sidebar: Table of Contents + Verified Source References */}
          <aside className="lg:col-span-1 space-y-4 lg:sticky lg:top-6">
            {tocSections.length > 0 && (
              <nav
                aria-label="Table of Contents"
                className="bg-surface/90 border border-border rounded-2xl p-4 space-y-3"
              >
                <div className="flex items-center gap-2 text-xs font-semibold text-white border-b border-border pb-2.5">
                  <ListTree className="w-4 h-4 text-violet-400" />
                  <span>Table of Contents</span>
                </div>
                <ul className="space-y-1">
                  {tocSections.map((sec) => {
                    const isActive = activeSectionId === sec.id;
                    return (
                      <li key={sec.id}>
                        <button
                          type="button"
                          onClick={() => handleTocClick(sec.id)}
                          className={`w-full text-left px-2.5 py-1.5 rounded-lg text-xs transition-colors ${
                            isActive
                              ? "bg-violet-500/20 text-violet-200 font-semibold"
                              : "text-gray-300 hover:bg-gray-800/80 hover:text-white"
                          }`}
                        >
                          {sec.title}
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </nav>
            )}

            {validatedSources.length > 0 && (
              <div className="bg-surface/90 border border-border rounded-2xl p-4 space-y-3">
                <div className="flex items-center justify-between border-b border-border pb-2.5">
                  <div className="flex items-center gap-2 text-xs font-semibold text-white">
                    <FileCode2 className="w-4 h-4 text-cyan-400" />
                    <span>Source References</span>
                  </div>
                  <span className="text-[11px] text-gray-400">
                    {validatedSources.length}
                  </span>
                </div>
                <ul className="space-y-1.5 max-h-80 overflow-y-auto pr-1">
                  {validatedSources.map(({ source, url, label }) => (
                    <li key={`${source.file_path}:${source.start_line}-${source.end_line}`}>
                      <Link
                        href={url}
                        className="block px-2.5 py-1.5 rounded-lg text-xs text-cyan-300 hover:text-cyan-200 hover:bg-cyan-500/10 transition-colors break-all"
                        title="Open file and highlight line range in File Explorer"
                      >
                        <span className="font-mono">{label}</span>
                        {source.symbol_name && (
                          <span className="block text-[11px] text-gray-400 truncate">
                            {source.symbol_name}
                          </span>
                        )}
                      </Link>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </aside>

          {/* Documentation Markdown Body */}
          <div className="lg:col-span-3 bg-surface/90 border border-border rounded-2xl p-6 sm:p-8 space-y-6 shadow-2xl min-w-0">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-4">
              <div className="flex items-center gap-2 text-xs font-semibold text-violet-300">
                <FileText className="w-4 h-4" />
                <span>README.md · Technical Reference</span>
              </div>
              <span className="text-xs text-gray-400 font-mono">
                {validatedSources.length} cited source{validatedSources.length === 1 ? "" : "s"}
              </span>
            </div>

            <MarkdownRenderer
              content={docs?.documentation || ""}
              repoId={repoId}
              sources={docs?.sources || []}
              stripInternalArtifacts
            />
          </div>
        </div>
      ) : (
        <div className="bg-surface/90 border border-border rounded-2xl p-8 sm:p-12 text-center space-y-4 shadow-2xl">
          <BookOpen className="w-10 h-10 text-violet-400 mx-auto" />
          <h2 className="text-lg font-bold text-white">
            No Technical Documentation Generated Yet
          </h2>
          <p className="text-xs text-gray-400 max-w-lg mx-auto leading-relaxed">
            Click &ldquo;Generate Documentation&rdquo; to extract verified dependencies, API signatures,
            entrypoints, test commands, and architecture context from the indexed files of{" "}
            <span className="text-gray-200 font-semibold">
              {repo.owner}/{repo.name}
            </span>
            .
          </p>
          <div>
            <button
              type="button"
              onClick={handleGenerateDocs}
              disabled={generating}
              className="px-5 py-2.5 rounded-xl bg-gradient-to-r from-violet-600 to-indigo-600 hover:from-violet-500 hover:to-indigo-500 text-white font-semibold text-xs transition-all shadow-lg shadow-violet-600/20 inline-flex items-center gap-2 disabled:opacity-50"
            >
              <Sparkles className="w-4 h-4" />
              <span>Generate Documentation</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
