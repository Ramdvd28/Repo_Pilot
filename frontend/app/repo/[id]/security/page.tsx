"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import {
  Compass,
  ShieldAlert,
  Loader2,
  RefreshCw,
  Sparkles,
  ArrowLeft,
  CheckCircle2,
  AlertCircle,
  AlertTriangle,
  Info,
  Shield,
  Layers,
} from "lucide-react";
import { api, ApiError } from "@/services/api";
import {
  Repository,
  SecurityFinding,
  SecurityScanStatusValue,
} from "@/types/repo";
import { SecurityFindingCard } from "@/components/SecurityFindingCard";
import { RepoNotFound } from "@/components/RepoNotFound";

export default function SecurityAnalysisPage() {
  const params = useParams();
  const repoId = params.id as string;

  const [repo, setRepo] = useState<Repository | null>(null);
  const [findings, setFindings] = useState<SecurityFinding[]>([]);
  const [counts, setCounts] = useState({ critical: 0, high: 0, medium: 0, low: 0 });
  const [scanStatus, setScanStatus] = useState<SecurityScanStatusValue>("never_scanned");
  const [lastScannedAt, setLastScannedAt] = useState<string | null>(null);
  const [selectedSeverity, setSelectedSeverity] = useState<string>("all");

  const [loading, setLoading] = useState(true);
  const [scanning, setScanning] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [scanError, setScanError] = useState<string | null>(null);

  const loadSecurityData = async (severityFilter?: string) => {
    try {
      const repoData = await api.getRepo(repoId);
      setRepo(repoData);
      setLoadError(null);

      const filterVal = severityFilter && severityFilter !== "all" ? severityFilter : undefined;
      const [statusData, findingsData] = await Promise.all([
        api.getSecurityScanStatus(repoId),
        api.getSecurityFindings(repoId, filterVal),
      ]);

      setScanStatus(statusData.status);
      setCounts(statusData.counts);
      setLastScannedAt(statusData.last_scanned_at ?? null);
      setScanError(statusData.status === "failed" ? statusData.error_message || "Security scan failed." : null);
      setFindings(findingsData);

      setLoading(false);
    } catch (err) {
      setLoading(false);
      if (err instanceof ApiError) {
        setLoadError(err.message);
      } else {
        setLoadError("Failed to load security analysis data.");
      }
    }
  };

  useEffect(() => {
    if (repoId) {
      loadSecurityData(selectedSeverity);
    }
  }, [repoId, selectedSeverity]);

  const handleRunScan = async () => {
    setScanning(true);
    setScanError(null);
    try {
      const scanSummary = await api.runSecurityScan(repoId);
      setCounts(scanSummary.counts);
      setLastScannedAt(scanSummary.scanned_at ?? new Date().toISOString());
      setScanStatus(
        scanSummary.total_findings > 0 ? "completed_with_findings" : "completed_clean"
      );

      if (selectedSeverity !== "all") {
        setFindings(
          scanSummary.findings.filter(
            (f) => f.severity.toLowerCase() === selectedSeverity.toLowerCase()
          )
        );
      } else {
        setFindings(scanSummary.findings);
      }
    } catch (err) {
      setScanStatus("failed");
      if (err instanceof ApiError) {
        setScanError(err.message);
      } else {
        setScanError("Security scan failed to complete.");
      }
    } finally {
      setScanning(false);
    }
  };

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center min-h-[60vh] space-y-4">
        <Loader2 className="w-10 h-10 text-cyan-400 animate-spin" />
        <p className="text-sm text-gray-400">Loading Static Security Dashboard...</p>
      </div>
    );
  }

  if (loadError || !repo) {
    return <RepoNotFound repoId={repoId} message={loadError} onRetry={() => loadSecurityData(selectedSeverity)} />;
  }

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
      {/* Header Bar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 bg-surface/80 border border-border p-5 rounded-2xl">
        <div className="flex items-center gap-3">
          <Link
            href={`/repo/${repoId}`}
            className="p-2 rounded-xl bg-gray-800 hover:bg-gray-700 text-gray-300 transition-colors border border-border"
          >
            <ArrowLeft className="w-4 h-4" />
          </Link>
          <div>
            <h1 className="text-lg font-bold text-white flex items-center gap-2">
              <ShieldAlert className="w-5 h-5 text-rose-400" />
              <span>{repo?.owner} / {repo?.name} — Security & Code-Quality Analysis</span>
            </h1>
            <p className="text-xs text-gray-400">
              Built-in Static Rules and Dependency Version Checks with AI remediation guidance
            </p>
          </div>
        </div>

        <button
          onClick={handleRunScan}
          disabled={scanning}
          className="px-5 py-2.5 rounded-xl bg-gradient-to-r from-rose-600 to-amber-500 hover:from-rose-500 hover:to-amber-400 text-white font-semibold text-xs transition-all shadow-lg shadow-rose-600/20 flex items-center justify-center gap-2 disabled:opacity-50 shrink-0"
        >
          {scanning ? (
            <>
              <Loader2 className="w-4 h-4 animate-spin" />
              <span>Running Security Rules...</span>
            </>
          ) : (
            <>
              <RefreshCw className="w-4 h-4" />
              <span>Run Security Scan</span>
            </>
          )}
        </button>
      </div>

      {scanError && (
        <div className="p-4 rounded-xl bg-rose-500/10 border border-rose-500/30 text-xs text-rose-200 flex items-start justify-between gap-3">
          <div className="flex items-start gap-2.5">
            <AlertCircle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
            <div>
              <strong className="text-white">Security Scan Failed:</strong> {scanError}
            </div>
          </div>
          <button
            onClick={handleRunScan}
            disabled={scanning}
            className="px-3 py-1 rounded-lg bg-rose-600/80 hover:bg-rose-500 text-white font-semibold shrink-0 disabled:opacity-50"
          >
            Retry
          </button>
        </div>
      )}

      {/* Severity Counters & Tool Badges */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
        <div className="bg-surface/90 border border-rose-500/30 p-4 rounded-2xl space-y-1">
          <div className="text-xs font-semibold text-rose-400 flex items-center gap-1.5">
            <AlertCircle className="w-4 h-4" /> Critical Vulnerabilities
          </div>
          <div className="text-2xl font-extrabold text-white">{counts.critical}</div>
        </div>

        <div className="bg-surface/90 border border-orange-500/30 p-4 rounded-2xl space-y-1">
          <div className="text-xs font-semibold text-orange-400 flex items-center gap-1.5">
            <AlertCircle className="w-4 h-4" /> High Severity
          </div>
          <div className="text-2xl font-extrabold text-white">{counts.high}</div>
        </div>

        <div className="bg-surface/90 border border-amber-500/30 p-4 rounded-2xl space-y-1">
          <div className="text-xs font-semibold text-amber-400 flex items-center gap-1.5">
            <AlertTriangle className="w-4 h-4" /> Medium Severity
          </div>
          <div className="text-2xl font-extrabold text-white">{counts.medium}</div>
        </div>

        <div className="bg-surface/90 border border-cyan-500/30 p-4 rounded-2xl space-y-1">
          <div className="text-xs font-semibold text-cyan-400 flex items-center gap-1.5">
            <Info className="w-4 h-4" /> Low / Info Alerts
          </div>
          <div className="text-2xl font-extrabold text-white">{counts.low}</div>
        </div>
      </div>

      {/* Static Tools Integrated Row */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-3.5 rounded-xl bg-gray-900/80 border border-border text-xs text-gray-400">
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-semibold text-gray-300 uppercase tracking-wider">Active Security Checks:</span>
          <span className="px-2.5 py-0.5 rounded bg-blue-500/10 text-cyan-300 border border-cyan-500/20 font-mono">
            Built-in Static Rules
          </span>
          <span className="px-2.5 py-0.5 rounded bg-emerald-500/10 text-emerald-300 border border-emerald-500/20 font-mono">
            Dependency Version Checks
          </span>
        </div>
        {lastScannedAt && (
          <span className="text-[11px] text-gray-400 font-mono">
            Last scanned: {new Date(lastScannedAt).toLocaleString()}
          </span>
        )}
      </div>

      {/* Severity Filter Tabs */}
      <div className="flex items-center gap-2 border-b border-border pb-3 overflow-x-auto">
        {[
          { id: "all", label: "All Findings" },
          { id: "critical", label: "Critical" },
          { id: "high", label: "High" },
          { id: "medium", label: "Medium" },
          { id: "low", label: "Low" },
        ].map((tab) => (
          <button
            key={tab.id}
            onClick={() => setSelectedSeverity(tab.id)}
            className={`px-4 py-2 rounded-xl text-xs font-semibold whitespace-nowrap transition-all ${
              selectedSeverity === tab.id
                ? "bg-blue-600 text-white shadow-lg shadow-blue-600/20"
                : "bg-surface text-gray-400 hover:text-white border border-border"
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* Findings List & Scan Status Empty States */}
      {findings.length === 0 ? (
        scanStatus === "failed" ? (
          <div className="bg-surface/60 border border-rose-500/30 rounded-2xl p-16 text-center space-y-4">
            <div className="w-14 h-14 rounded-2xl bg-rose-600/10 border border-rose-500/30 flex items-center justify-center mx-auto text-rose-400">
              <AlertCircle className="w-7 h-7" />
            </div>
            <h2 className="text-xl font-bold text-white">Security Scan Failed</h2>
            <p className="text-sm text-gray-300 max-w-md mx-auto">
              {scanError || "Unable to complete the repository security scan."}
            </p>
            <div>
              <button
                onClick={handleRunScan}
                disabled={scanning}
                className="px-6 py-3 rounded-xl bg-gradient-to-r from-rose-600 to-amber-500 hover:from-rose-500 text-white font-semibold text-sm transition-all disabled:opacity-50"
              >
                {scanning ? "Retrying Scan..." : "Retry Security Scan"}
              </button>
            </div>
          </div>
        ) : scanStatus === "completed_clean" ? (
          <div className="bg-surface/60 border border-emerald-500/30 rounded-2xl p-16 text-center space-y-4">
            <div className="w-14 h-14 rounded-2xl bg-emerald-500/10 border border-emerald-500/30 flex items-center justify-center mx-auto text-emerald-400">
              <CheckCircle2 className="w-7 h-7" />
            </div>
            <h2 className="text-xl font-bold text-white">Scan Completed — 0 Issues Found</h2>
            <p className="text-sm text-gray-300 max-w-lg mx-auto">
              RepoPilot&apos;s Built-in Static Rules and Dependency Version Checks scanned this repository and found no security issues.
            </p>
            <div>
              <button
                onClick={handleRunScan}
                disabled={scanning}
                className="px-6 py-3 rounded-xl bg-gray-800 hover:bg-gray-700 border border-border text-white font-semibold text-sm transition-all disabled:opacity-50"
              >
                {scanning ? "Scanning Codebase..." : "Re-run Security Scan"}
              </button>
            </div>
          </div>
        ) : scanStatus === "completed_with_findings" && selectedSeverity !== "all" ? (
          <div className="bg-surface/60 border border-border/80 rounded-2xl p-16 text-center space-y-4">
            <div className="w-14 h-14 rounded-2xl bg-cyan-600/10 border border-cyan-500/30 flex items-center justify-center mx-auto text-cyan-400">
              <Shield className="w-7 h-7" />
            </div>
            <h2 className="text-xl font-bold text-white capitalize">
              No {selectedSeverity} Severity Findings
            </h2>
            <p className="text-sm text-gray-400 max-w-md mx-auto">
              The latest security scan completed with findings in other severity levels. Switch back to view all findings.
            </p>
            <div>
              <button
                onClick={() => setSelectedSeverity("all")}
                className="px-6 py-3 rounded-xl bg-blue-600 hover:bg-blue-500 text-white font-semibold text-sm transition-all"
              >
                Show All Findings
              </button>
            </div>
          </div>
        ) : (
          <div className="bg-surface/60 border border-border/80 rounded-2xl p-16 text-center space-y-4">
            <div className="w-14 h-14 rounded-2xl bg-rose-600/10 border border-rose-500/30 flex items-center justify-center mx-auto text-rose-400">
              <Shield className="w-7 h-7" />
            </div>
            <h2 className="text-xl font-bold text-white">No Security Scan Performed Yet</h2>
            <p className="text-sm text-gray-400 max-w-md mx-auto">
              Click &quot;Run Security Scan&quot; to audit hardcoded secrets, shell command injections, SQL vectors, and known vulnerable dependency versions.
            </p>
            <div>
              <button
                onClick={handleRunScan}
                disabled={scanning}
                className="px-6 py-3 rounded-xl bg-gradient-to-r from-rose-600 to-amber-500 hover:from-rose-500 text-white font-semibold text-sm transition-all disabled:opacity-50"
              >
                {scanning ? "Scanning Codebase..." : "Run Security Scan Now"}
              </button>
            </div>
          </div>
        )
      ) : (
        <div className="space-y-4">
          {findings.map((f, idx) => (
            <SecurityFindingCard key={f.id || idx} finding={f} />
          ))}
        </div>
      )}
    </div>
  );
}
