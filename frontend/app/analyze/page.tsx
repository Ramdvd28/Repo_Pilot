"use client";

import { useState, useEffect, useRef, Suspense } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import {
  Terminal,
  Loader2,
  AlertCircle,
  Clock,
  ArrowRight,
  CheckCircle2,
  RefreshCw,
} from "lucide-react";
import { api, ApiError } from "@/services/api";
import { Repository } from "@/types/repo";
import { RepoCard } from "@/components/RepoCard";

type PipelineStage =
  | "idle"
  | "analyzing"
  | "indexing"
  | "preparing_ai"
  | "done"
  | "error";

const PROGRESS_STEPS: { id: "analyzing" | "indexing" | "preparing_ai"; label: string }[] = [
  { id: "analyzing", label: "Analyzing repository" },
  { id: "indexing", label: "Cloning and indexing files" },
  { id: "preparing_ai", label: "Preparing AI search" },
];

function AnalyzeContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const initialUrl = searchParams.get("url") || "";

  const [githubUrl, setGithubUrl] = useState(initialUrl);
  const [stage, setStage] = useState<PipelineStage>("idle");
  const [error, setError] = useState<string | null>(null);
  const [analyzedRepo, setAnalyzedRepo] = useState<Repository | null>(null);
  const [failedStage, setFailedStage] = useState<"analyze" | "ingest" | null>(null);
  const [recentRepos, setRecentRepos] = useState<Repository[]>([]);

  // Guards to prevent duplicate / concurrent analysis or ingestion calls (including StrictMode)
  const inFlightRef = useRef(false);
  const autoTriggeredUrlRef = useRef<string | null>(null);
  const aiStageTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const isRunning = stage === "analyzing" || stage === "indexing" || stage === "preparing_ai";

  const clearAiStageTimer = () => {
    if (aiStageTimerRef.current) {
      clearTimeout(aiStageTimerRef.current);
      aiStageTimerRef.current = null;
    }
  };

  useEffect(() => {
    api.listRepos()
      .then((res) => setRecentRepos(res.repositories))
      .catch(() => {});

    return () => clearAiStageTimer();
  }, []);

  useEffect(() => {
    if (initialUrl && autoTriggeredUrlRef.current !== initialUrl) {
      autoTriggeredUrlRef.current = initialUrl;
      handleAnalyze(initialUrl);
    }
  }, [initialUrl]);

  const runIngestion = async (repo: Repository) => {
    setStage("indexing");
    setError(null);
    setFailedStage(null);

    // Advance indicator from cloning/indexing to preparing AI search while /ingest completes
    clearAiStageTimer();
    aiStageTimerRef.current = setTimeout(() => {
      setStage((current) => (current === "indexing" ? "preparing_ai" : current));
    }, 2500);

    try {
      await api.ingestRepo(repo.id);
      clearAiStageTimer();
      setStage("done");
      router.push(`/repo/${repo.id}`);
    } catch (err) {
      clearAiStageTimer();
      setStage("error");
      setFailedStage("ingest");
      const detail =
        err instanceof ApiError || err instanceof Error
          ? err.message
          : "Repository ingestion failed.";
      setError(
        `Repository metadata for ${repo.owner}/${repo.name} was saved, but indexing failed: ${detail}`
      );
    }
  };

  const handleAnalyze = async (targetUrl: string) => {
    const trimmed = targetUrl.trim();
    if (!trimmed) {
      setError("Please enter a valid GitHub repository URL.");
      return;
    }

    if (inFlightRef.current) {
      return;
    }

    inFlightRef.current = true;
    setError(null);
    setFailedStage(null);
    setAnalyzedRepo(null);
    setStage("analyzing");

    try {
      const repo = await api.analyzeRepo(trimmed);
      setAnalyzedRepo(repo);
      await runIngestion(repo);
    } catch (err) {
      clearAiStageTimer();
      setStage("error");
      setFailedStage("analyze");
      if (err instanceof ApiError || err instanceof Error) {
        setError(err.message);
      } else {
        setError("Failed to connect to backend server. Ensure the FastAPI backend is running.");
      }
    } finally {
      inFlightRef.current = false;
    }
  };

  const handleRetryIngestion = async () => {
    if (!analyzedRepo || inFlightRef.current) {
      return;
    }
    inFlightRef.current = true;
    try {
      await runIngestion(analyzedRepo);
    } finally {
      inFlightRef.current = false;
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    handleAnalyze(githubUrl);
  };

  const getStepStatus = (stepId: "analyzing" | "indexing" | "preparing_ai") => {
    const order = ["analyzing", "indexing", "preparing_ai"] as const;
    const stepIdx = order.indexOf(stepId);

    if (stage === "done") return "done";
    if (stage === "error") {
      if (failedStage === "ingest") {
        if (stepId === "analyzing") return "done";
        if (stepId === "indexing") return "error";
        return "pending";
      }
      return stepId === "analyzing" ? "error" : "pending";
    }

    const currentIdx = order.indexOf(stage as (typeof order)[number]);
    if (currentIdx === -1) return "pending";
    if (stepIdx < currentIdx) return "done";
    if (stepIdx === currentIdx) return "active";
    return "pending";
  };

  const getButtonLabel = () => {
    if (stage === "analyzing") return "Analyzing repository...";
    if (stage === "indexing") return "Cloning and indexing files...";
    if (stage === "preparing_ai") return "Preparing AI search...";
    if (stage === "done") return "Redirecting to dashboard...";
    return "Execute Analysis";
  };

  return (
    <div className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 py-12 space-y-12">
      {/* Header */}
      <div className="text-center space-y-3">
        <span className="text-xs font-mono uppercase tracking-wider text-blue-400">REST API & AST Parsing</span>
        <h1 className="text-3xl font-extrabold text-white tracking-tight sm:text-4xl">
          Repository Analysis Engine
        </h1>
        <p className="text-zinc-400 max-w-xl mx-auto text-xs sm:text-sm font-sans">
          Enter any public GitHub repository URL to analyze metadata, index source code, and prepare semantic AI search.
        </p>
      </div>

      {/* Input Form Card */}
      <div className="dev-card rounded-2xl p-6 sm:p-8 space-y-5 border border-white/10 shadow-2xl">
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-2">
            <label className="text-xs font-mono font-medium text-zinc-300 uppercase tracking-wider flex items-center gap-2">
              <Terminal className="w-4 h-4 text-blue-400" />
              <span>Target Repository URL</span>
            </label>
            <div className="relative">
              <input
                type="text"
                value={githubUrl}
                onChange={(e) => {
                  setGithubUrl(e.target.value);
                  setError(null);
                  if (stage === "error") {
                    setStage("idle");
                    setFailedStage(null);
                  }
                }}
                disabled={isRunning}
                placeholder="https://github.com/owner/repository"
                className="w-full bg-zinc-900/90 border border-white/15 focus:border-blue-500 rounded-xl px-4 py-3.5 text-white placeholder-zinc-500 focus:outline-none text-xs font-mono transition-colors disabled:opacity-60"
              />
            </div>
          </div>

          {/* 3-Step Pipeline Progress */}
          {stage !== "idle" && (
            <div className="p-4 rounded-xl bg-zinc-900/80 border border-white/10 space-y-2.5">
              {PROGRESS_STEPS.map((step) => {
                const status = getStepStatus(step.id);
                return (
                  <div key={step.id} className="flex items-center gap-3 text-xs font-mono">
                    {status === "done" && <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />}
                    {status === "active" && <Loader2 className="w-4 h-4 text-blue-400 animate-spin shrink-0" />}
                    {status === "error" && <AlertCircle className="w-4 h-4 text-rose-400 shrink-0" />}
                    {status === "pending" && <span className="w-4 h-4 rounded-full border border-zinc-600 shrink-0" />}
                    <span
                      className={
                        status === "done"
                          ? "text-emerald-300"
                          : status === "active"
                          ? "text-white font-semibold"
                          : status === "error"
                          ? "text-rose-300"
                          : "text-zinc-500"
                      }
                    >
                      {step.label}
                    </span>
                  </div>
                );
              })}
            </div>
          )}

          {error && (
            <div className="p-3.5 rounded-xl bg-rose-500/10 border border-rose-500/30 space-y-3 text-rose-300 text-xs font-mono">
              <div className="flex items-start gap-3">
                <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                <div className="leading-relaxed">{error}</div>
              </div>
              {failedStage === "ingest" && analyzedRepo && (
                <div className="flex flex-wrap items-center gap-3 pl-7">
                  <button
                    type="button"
                    onClick={handleRetryIngestion}
                    disabled={isRunning}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-blue-600 hover:bg-blue-500 text-white font-medium text-xs transition-colors disabled:opacity-50"
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                    <span>Retry Ingestion</span>
                  </button>
                  <Link
                    href={`/repo/${analyzedRepo.id}`}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-zinc-800 hover:bg-zinc-700 text-zinc-200 border border-white/10 font-medium text-xs transition-colors"
                  >
                    <span>Open Repository Dashboard</span>
                    <ArrowRight className="w-3.5 h-3.5" />
                  </Link>
                </div>
              )}
            </div>
          )}

          <button
            type="submit"
            disabled={isRunning || stage === "done"}
            className="w-full py-3 px-6 rounded-xl bg-blue-600 hover:bg-blue-500 text-white font-medium text-xs transition-all shadow-md shadow-blue-600/20 flex items-center justify-center gap-2 disabled:opacity-50 border border-blue-400/30"
          >
            {isRunning || stage === "done" ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin text-white" />
                <span>{getButtonLabel()}</span>
              </>
            ) : (
              <>
                <span>Execute Analysis</span>
                <ArrowRight className="w-4 h-4" />
              </>
            )}
          </button>
        </form>
      </div>

      {/* Recently Analyzed Repositories */}
      {recentRepos.length > 0 && (
        <div className="space-y-6">
          <div className="flex items-center justify-between border-b border-white/[0.08] pb-3">
            <div className="flex items-center gap-2 text-white font-semibold text-sm">
              <Clock className="w-4 h-4 text-zinc-400" />
              <span>Previously Analyzed Repositories</span>
            </div>
            <span className="text-xs font-mono text-zinc-500">{recentRepos.length} indexed</span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
            {recentRepos.map((repo) => (
              <RepoCard key={repo.id} repo={repo} />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

export default function AnalyzePage() {
  return (
    <Suspense fallback={
      <div className="flex items-center justify-center min-h-[60vh]">
        <Loader2 className="w-8 h-8 text-blue-500 animate-spin" />
      </div>
    }>
      <AnalyzeContent />
    </Suspense>
  );
}
