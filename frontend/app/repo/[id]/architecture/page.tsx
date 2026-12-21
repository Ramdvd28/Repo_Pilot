"use client";

import { useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import {
  Network,
  Loader2,
  RefreshCw,
  ArrowLeft,
  ArrowDownLeft,
  ArrowUpRight,
  Layers,
  Server,
  Database,
  Sparkles,
  Github,
  Folder,
  Layout,
  Info,
  ChevronRight,
  FileCode,
  ExternalLink,
  CheckCircle2,
  GitFork,
  LayoutGrid,
  Package,
  X,
} from "lucide-react";
import { api, ApiError } from "@/services/api";
import { Repository, ArchitectureGraphResponse, ArchNode } from "@/types/repo";
import { RepoNotFound } from "@/components/RepoNotFound";
import { ArchitectureVisualGraph } from "@/components/ArchitectureVisualGraph";
import { ArchitectureTreeView } from "@/components/ArchitectureTreeView";
import {
  dedupeDisplayTechnologies,
  filterArchitectureNodes,
  formatArchNodeLabel,
  getNodeConnections,
  getSafeArchitectureFileUrl,
  resolveCategoryForNodeSelection,
  syncSelectionWithCategory,
} from "@/lib/architecture";

type ArchitectureViewMode = "visual" | "tree" | "cards";

const REPO_TYPE_LABELS: Record<string, string> = {
  application: "Application",
  library: "Library / Framework",
  monorepo: "Monorepo",
  cli: "CLI / Tool",
  mixed: "Mixed Library & App",
  unknown: "Repository",
};

const PROVENANCE_LABELS: Record<string, string> = {
  production_source: "Production Source",
  production_dependency: "Production Dependency",
  configuration: "Configuration",
  optional_dependency: "Optional Dependency",
  tests_fixtures: "Tests / Fixtures",
  documentation_examples: "Docs / Examples",
  dev_dependency: "Dev Dependency",
};

export default function ArchitectureVisualizationPage() {
  const params = useParams();
  const repoId = params.id as string;
  const inspectorRef = useRef<HTMLDivElement | null>(null);

  const [repo, setRepo] = useState<Repository | null>(null);
  const [graph, setGraph] = useState<ArchitectureGraphResponse | null>(null);
  const [selectedNode, setSelectedNode] = useState<ArchNode | null>(null);
  const [activeCategory, setActiveCategory] = useState<string>("all");
  const [viewMode, setViewMode] = useState<ArchitectureViewMode>("visual");

  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!repoId || typeof window === "undefined") return;
    try {
      const saved = window.sessionStorage.getItem(`repopilot_arch_view_${repoId}`);
      if (saved === "visual" || saved === "tree" || saved === "cards") {
        setViewMode(saved);
      }
    } catch {
      // Ignore storage access errors in restricted browsing contexts
    }
  }, [repoId]);

  const handleViewChange = (mode: ArchitectureViewMode) => {
    setViewMode(mode);
    if (typeof window !== "undefined" && repoId) {
      try {
        window.sessionStorage.setItem(`repopilot_arch_view_${repoId}`, mode);
      } catch {
        // Ignore storage write errors
      }
    }
  };

  const loadGraph = async (isCancelled?: () => boolean) => {
    try {
      const repoData = await api.getRepo(repoId);
      if (isCancelled?.()) return;
      setRepo(repoData);

      const graphData = await api.getArchitectureGraph(repoId);
      if (isCancelled?.()) return;
      setGraph(graphData);
      setSelectedNode(null);
      setLoading(false);
    } catch (err) {
      if (isCancelled?.()) return;
      setLoading(false);
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Failed to load architecture graph.");
      }
    }
  };

  useEffect(() => {
    if (!repoId) return;
    let cancelled = false;
    loadGraph(() => cancelled);
    return () => {
      cancelled = true;
    };
  }, [repoId]);

  const handleRegenerate = async () => {
    setGenerating(true);
    setError(null);
    try {
      const freshGraph = await api.generateArchitectureGraph(repoId);
      setGraph(freshGraph);
      setActiveCategory("all");
      setSelectedNode(null);
    } catch (err) {
      if (err instanceof ApiError) setError(err.message);
      else setError("Failed to re-analyze repository architecture.");
    } finally {
      setGenerating(false);
    }
  };

  const handleCategoryChange = (categoryId: string) => {
    setActiveCategory(categoryId);
    setSelectedNode((prev) =>
      syncSelectionWithCategory(graph?.nodes || [], categoryId, prev)
    );
  };

  const handleInspectNode = (node: ArchNode | null, scrollIntoView: boolean = false) => {
    setSelectedNode(node);
    if (!node) return;
    setActiveCategory((prev) => resolveCategoryForNodeSelection(node, prev));

    if (scrollIntoView && inspectorRef.current) {
      const isDesktop =
        typeof window !== "undefined" &&
        window.matchMedia("(min-width: 1024px)").matches;
      if (!isDesktop) {
        inspectorRef.current.scrollIntoView({
          behavior: "smooth",
          block: "start",
        });
      } else {
        inspectorRef.current.scrollIntoView({
          behavior: "smooth",
          block: "nearest",
        });
      }
    }
  };

  const categoryIcons: Record<string, any> = {
    core: Layers,
    frontend: Layout,
    backend: Server,
    database: Database,
    ai: Sparkles,
    external: Github,
    package: Package,
    module: Folder,
  };

  const categoryDefinitions = [
    { id: "core", label: "Core App" },
    { id: "package", label: "Workspace Packages" },
    { id: "frontend", label: "Frontend / UI" },
    { id: "backend", label: "Backend / Server" },
    { id: "database", label: "Data Store" },
    { id: "ai", label: "AI / ML" },
    { id: "external", label: "External Services" },
    { id: "module", label: "Modules" },
  ];

  const categoryCounts = (graph?.nodes || []).reduce<Record<string, number>>(
    (acc, node) => {
      const cat = node.data.category;
      acc[cat] = (acc[cat] || 0) + 1;
      return acc;
    },
    {}
  );

  const visibleCategoryTabs = [
    { id: "all", label: `All Components (${graph?.nodes.length || 0})` },
    ...categoryDefinitions
      .filter((def) => (categoryCounts[def.id] || 0) > 0)
      .map((def) => ({
        id: def.id,
        label: `${def.label} (${categoryCounts[def.id]})`,
      })),
  ];

  const filteredNodes = filterArchitectureNodes(graph?.nodes || [], activeCategory);
  const selectedConnections = selectedNode
    ? getNodeConnections(selectedNode.id, graph?.nodes || [], graph?.edges || [])
    : { incoming: [], outgoing: [] };
  const selectedTechnologies = dedupeDisplayTechnologies(selectedNode?.data.technologies);
  const selectedFiles = selectedNode?.data.files || [];

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center min-h-[60vh] space-y-4">
        <Loader2 className="w-10 h-10 text-cyan-400 animate-spin" />
        <p className="text-sm text-gray-400">Loading Repository Architecture Visualization...</p>
      </div>
    );
  }

  if (error || !repo) {
    return <RepoNotFound repoId={repoId} message={error} onRetry={loadGraph} />;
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
          <div className="space-y-1.5">
            <h1 className="text-lg font-bold text-white flex items-center gap-2">
              <Network className="w-5 h-5 text-cyan-400" />
              <span>{repo?.owner} / {repo?.name} — System Architecture Map</span>
            </h1>
            <p className="text-xs text-gray-400">
              Evidence-backed architecture topology, provenance classification, and interactive module exploration
            </p>
            {graph && (
              <div className="flex flex-wrap items-center gap-2 pt-1 text-[11px]">
                <span className="px-2 py-0.5 rounded-md bg-cyan-500/15 text-cyan-300 border border-cyan-500/30 font-medium">
                  Type: {REPO_TYPE_LABELS[graph.repository_type || "unknown"] || graph.repository_type}
                </span>
                <span className="px-2 py-0.5 rounded-md bg-gray-800/90 text-gray-300 border border-border font-mono">
                  Entrypoint: {graph.entrypoint || "Not confidently identified"}
                </span>
              </div>
            )}
          </div>
        </div>

        <button
          onClick={handleRegenerate}
          disabled={generating}
          className="px-5 py-2.5 rounded-xl bg-gradient-to-r from-cyan-600 to-blue-600 hover:from-cyan-500 hover:to-blue-500 text-white font-semibold text-xs transition-all shadow-lg shadow-cyan-600/20 flex items-center justify-center gap-2 disabled:opacity-50 shrink-0"
        >
          {generating ? (
            <>
              <Loader2 className="w-4 h-4 animate-spin" />
              <span>Analyzing Architecture...</span>
            </>
          ) : (
            <>
              <RefreshCw className="w-4 h-4" />
              <span>Re-analyze Graph</span>
            </>
          )}
        </button>
      </div>

      {error && <p className="text-xs text-rose-400 pl-2">{error}</p>}

      {/* View Switcher & Category Filter Bar */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 border-b border-border pb-3">
        <div
          className="inline-flex items-center gap-1 p-1 rounded-xl bg-gray-900/90 border border-border self-start"
          role="tablist"
          aria-label="Architecture view mode"
        >
          <button
            type="button"
            role="tab"
            aria-selected={viewMode === "visual"}
            onClick={() => handleViewChange("visual")}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-all ${
              viewMode === "visual"
                ? "bg-cyan-600 text-white shadow-md shadow-cyan-600/20"
                : "text-gray-400 hover:text-white"
            }`}
          >
            <Network className="w-3.5 h-3.5" />
            <span>Visual Graph</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={viewMode === "tree"}
            onClick={() => handleViewChange("tree")}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-all ${
              viewMode === "tree"
                ? "bg-cyan-600 text-white shadow-md shadow-cyan-600/20"
                : "text-gray-400 hover:text-white"
            }`}
          >
            <GitFork className="w-3.5 h-3.5" />
            <span>Tree View</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={viewMode === "cards"}
            onClick={() => handleViewChange("cards")}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-all ${
              viewMode === "cards"
                ? "bg-cyan-600 text-white shadow-md shadow-cyan-600/20"
                : "text-gray-400 hover:text-white"
            }`}
          >
            <LayoutGrid className="w-3.5 h-3.5" />
            <span>Component Cards</span>
          </button>
        </div>

        <div className="flex items-center gap-2 overflow-x-auto">
          {visibleCategoryTabs.map((tab) => (
            <button
              type="button"
              key={tab.id}
              onClick={() => handleCategoryChange(tab.id)}
              className={`px-3 py-1.5 rounded-xl text-xs font-semibold whitespace-nowrap transition-all ${
                activeCategory === tab.id
                  ? "bg-cyan-600 text-white shadow-lg shadow-cyan-600/20"
                  : "bg-surface text-gray-400 hover:text-white border border-border"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {/* Main Architecture Workspace */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Active View Column */}
        <div className="lg:col-span-2">
          {viewMode === "visual" ? (
            <ArchitectureVisualGraph
              nodes={filteredNodes}
              edges={graph?.edges || []}
              selectedNodeId={selectedNode?.id ?? null}
              repoName={repo.name}
              onSelectNode={(node) => handleInspectNode(node, true)}
            />
          ) : viewMode === "tree" ? (
            <ArchitectureTreeView
              visibleNodes={filteredNodes}
              allNodes={graph?.nodes || []}
              edges={graph?.edges || []}
              selectedNodeId={selectedNode?.id ?? null}
              onSelectNode={(node) => handleInspectNode(node, true)}
            />
          ) : (
            <div className="bg-gray-950/90 border border-border/80 rounded-2xl p-6 min-h-[500px] space-y-6 relative overflow-hidden shadow-2xl">
          <div className="flex items-center justify-between border-b border-border/40 pb-3">
            <span className="text-xs font-mono uppercase tracking-wider text-cyan-400 flex items-center gap-2">
              <Layers className="w-4 h-4" /> Dynamic Component Nodes ({filteredNodes.length})
            </span>
            <span className="text-[11px] text-gray-400 font-mono">Total Edges: {graph?.total_edges || 0}</span>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {filteredNodes.map((node) => {
              const IconComp = categoryIcons[node.data.category] || Layers;
              const isSelected = selectedNode?.id === node.id;
              return (
                <div
                  key={node.id}
                  onClick={() => handleInspectNode(node, false)}
                  className={`p-5 rounded-2xl border transition-all cursor-pointer space-y-3 relative group ${
                    isSelected
                      ? "bg-cyan-950/40 border-cyan-400 shadow-xl shadow-cyan-500/10 ring-1 ring-cyan-400"
                      : "bg-surface/80 border-border hover:border-cyan-500/50 hover:bg-surface"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2.5 min-w-0">
                      <div className={`p-2 rounded-xl border shrink-0 ${isSelected ? "bg-cyan-500/20 text-cyan-300 border-cyan-400/50" : "bg-gray-800 text-cyan-400 border-border"}`}>
                        <IconComp className="w-4 h-4" />
                      </div>
                      <span className="text-xs font-bold text-white tracking-wide truncate">{node.data.label}</span>
                    </div>

                    <span className="text-[10px] px-2 py-0.5 rounded-full font-mono uppercase bg-gray-800 text-gray-300 border border-border shrink-0">
                      {node.data.category}
                    </span>
                  </div>

                  <p className="text-xs text-gray-400 leading-relaxed font-sans line-clamp-2">
                    {node.data.description}
                  </p>

                  <div className="pt-1 flex items-center justify-between">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleInspectNode(node, true);
                      }}
                      aria-pressed={isSelected}
                      className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-semibold transition-all ${
                        isSelected
                          ? "bg-cyan-500/20 text-cyan-200 border border-cyan-400/40"
                          : "text-cyan-400 hover:text-cyan-200 hover:bg-cyan-500/10 border border-transparent hover:border-cyan-500/30"
                      }`}
                    >
                      {isSelected ? (
                        <>
                          <CheckCircle2 className="w-3.5 h-3.5 text-cyan-300" />
                          <span>Inspecting</span>
                        </>
                      ) : (
                        <>
                          <span>Inspect Details</span>
                          <ChevronRight className="w-3.5 h-3.5 group-hover:translate-x-0.5 transition-transform" />
                        </>
                      )}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>

          {/* Connection Edges Overview Table */}
          <div className="pt-4 border-t border-border/40 space-y-3">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-gray-400">Architectural Relations & Edges</h4>
            <div className="space-y-2">
              {graph?.edges.map((edge) => (
                <div key={edge.id} className="flex items-center justify-between p-2.5 rounded-xl bg-gray-900/60 border border-border/50 text-xs font-mono">
                  <div className="flex items-center gap-2 text-cyan-300">
                    <span>{edge.source}</span>
                    <span className="text-gray-500">→</span>
                    <span className="text-violet-300">{edge.target}</span>
                  </div>
                  <span className="text-[11px] px-2 py-0.5 rounded bg-gray-800 text-gray-400 border border-border">
                    {edge.label || "connects"}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
          )}
        </div>

        {/* Node Inspector Side Panel */}
        <div
          ref={inspectorRef}
          className="bg-surface/90 border border-border rounded-2xl p-6 space-y-5 shadow-xl lg:sticky lg:top-6 self-start"
        >
          <div className="flex items-center justify-between gap-2 border-b border-border pb-3">
            <h3 className="text-sm font-bold text-white uppercase tracking-wider flex items-center gap-2">
              <Info className="w-4 h-4 text-cyan-400" />
              <span>Component Inspector</span>
            </h3>
            {selectedNode ? (
              <div className="flex items-center gap-1.5">
                <span className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">
                  Inspecting
                </span>
                <button
                  type="button"
                  onClick={() => handleInspectNode(null, false)}
                  className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-gray-800 hover:bg-gray-700 text-gray-300 hover:text-white border border-border flex items-center gap-1 transition-colors"
                  title="Clear Selection"
                >
                  <X className="w-3 h-3" />
                  <span>Clear</span>
                </button>
              </div>
            ) : (
              <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-gray-800 text-gray-400 border border-border">
                Overview
              </span>
            )}
          </div>

          {selectedNode ? (
            <div className="space-y-5">
              <div className="p-4 rounded-xl bg-cyan-500/10 border border-cyan-500/30 space-y-2">
                <span className="text-[10px] uppercase font-mono px-2 py-0.5 rounded bg-cyan-900 text-cyan-200 border border-cyan-400/30">
                  {selectedNode.data.category}
                </span>
                <h4 className="text-base font-bold text-white break-words">
                  {formatArchNodeLabel(selectedNode.data.label)}
                </h4>
                <p className="text-xs text-cyan-100 leading-relaxed font-sans">
                  {selectedNode.data.description}
                </p>
              </div>

              <div className="space-y-2 text-xs">
                <div className="flex justify-between py-2 border-b border-border/50 text-gray-400">
                  <span>Component ID</span>
                  <span className="font-mono text-gray-200">{selectedNode.id}</span>
                </div>
                <div className="flex justify-between py-2 border-b border-border/50 text-gray-400">
                  <span>Category</span>
                  <span className="font-semibold text-cyan-300 uppercase">{selectedNode.data.category}</span>
                </div>
                {selectedNode.data.package_path && (
                  <div className="flex justify-between gap-3 py-2 border-b border-border/50 text-gray-400">
                    <span className="shrink-0">Workspace Path</span>
                    <span className="font-mono text-teal-300 text-right break-all">
                      {selectedNode.data.package_path}
                    </span>
                  </div>
                )}
                {selectedNode.data.entrypoint && (
                  <div className="flex justify-between gap-3 py-2 border-b border-border/50 text-gray-400">
                    <span className="shrink-0">Entrypoint</span>
                    <span className="font-mono text-gray-200 text-right break-all">
                      {selectedNode.data.entrypoint}
                    </span>
                  </div>
                )}
                {selectedNode.data.confidence && (
                  <div className="flex justify-between py-2 border-b border-border/50 text-gray-400">
                    <span>Confidence</span>
                    <span className="font-semibold text-emerald-300 uppercase">
                      {selectedNode.data.confidence}
                    </span>
                  </div>
                )}
                {selectedNode.data.provenance && (
                  <div className="flex justify-between py-2 border-b border-border/50 text-gray-400">
                    <span>Primary Evidence</span>
                    <span className="font-mono text-gray-200">
                      {PROVENANCE_LABELS[selectedNode.data.provenance] || selectedNode.data.provenance}
                    </span>
                  </div>
                )}
              </div>

              {/* Detected Technologies */}
              {selectedTechnologies.length > 0 && (
                <div className="space-y-2">
                  <h4 className="text-[11px] font-semibold uppercase tracking-wider text-gray-400">
                    Detected Technologies
                  </h4>
                  <div className="flex flex-wrap gap-1.5">
                    {selectedTechnologies.map((tech) => (
                      <span
                        key={tech}
                        className="text-[11px] px-2.5 py-1 rounded-lg bg-gray-900/90 text-cyan-200 border border-border font-mono"
                      >
                        {tech}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {/* Package Dependencies (Monorepo Workspaces) */}
              {selectedNode.data.dependencies && selectedNode.data.dependencies.length > 0 && (
                <div className="space-y-2">
                  <h4 className="text-[11px] font-semibold uppercase tracking-wider text-gray-400">
                    Package Dependencies ({selectedNode.data.dependencies.length})
                  </h4>
                  <div className="flex flex-wrap gap-1.5">
                    {selectedNode.data.dependencies.map((dep) => (
                      <span
                        key={dep}
                        className="text-[11px] px-2 py-0.5 rounded-md bg-gray-900/80 text-teal-200 border border-teal-500/30 font-mono"
                      >
                        {dep}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {/* Evidenced Source Files */}
              {selectedFiles.length > 0 && (
                <div className="space-y-2">
                  <h4 className="text-[11px] font-semibold uppercase tracking-wider text-gray-400">
                    Evidenced Source Files ({selectedFiles.length})
                  </h4>
                  <div className="space-y-1.5">
                    {selectedFiles.map((filePath) => {
                      const safeUrl = getSafeArchitectureFileUrl(repoId, filePath);
                      if (!safeUrl) {
                        return (
                          <div
                            key={filePath}
                            className="flex items-center gap-2 px-3 py-2 rounded-lg bg-gray-900/60 border border-border/60 text-xs font-mono text-gray-400"
                          >
                            <FileCode className="w-3.5 h-3.5 text-gray-500 shrink-0" />
                            <span className="truncate">{filePath}</span>
                          </div>
                        );
                      }

                      return (
                        <Link
                          key={filePath}
                          href={safeUrl}
                          className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-gray-900/80 hover:bg-gray-800 border border-border/70 hover:border-cyan-500/40 text-xs font-mono text-cyan-300 hover:text-cyan-200 transition-colors group"
                        >
                          <span className="flex items-center gap-2 min-w-0">
                            <FileCode className="w-3.5 h-3.5 text-cyan-400 shrink-0" />
                            <span className="truncate">{filePath}</span>
                          </span>
                          <ExternalLink className="w-3 h-3 text-gray-500 group-hover:text-cyan-300 shrink-0" />
                        </Link>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Architectural Connections (Incoming & Outgoing) */}
              <div className="space-y-3 pt-1 border-t border-border/50">
                <h4 className="text-[11px] font-semibold uppercase tracking-wider text-gray-400">
                  Architectural Connections
                </h4>

                <div className="space-y-2">
                  <div className="text-[11px] text-gray-400 flex items-center gap-1.5">
                    <ArrowDownLeft className="w-3.5 h-3.5 text-cyan-400" />
                    <span>Incoming ({selectedConnections.incoming.length})</span>
                  </div>
                  {selectedConnections.incoming.length > 0 ? (
                    <div className="space-y-1.5">
                      {selectedConnections.incoming.map((conn) => (
                        <button
                          type="button"
                          key={conn.edgeId}
                          onClick={() => handleInspectNode(conn.node, true)}
                          className="w-full text-left px-3 py-2 rounded-lg bg-gray-900/80 hover:bg-gray-800 border border-border/70 hover:border-cyan-500/40 flex items-center justify-between gap-2 text-xs transition-colors"
                        >
                          <span className="font-medium text-cyan-200 truncate">
                            {conn.node.data.label}
                          </span>
                          <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-gray-800 text-gray-400 shrink-0">
                            {conn.label}
                          </span>
                        </button>
                      ))}
                    </div>
                  ) : (
                    <p className="text-[11px] text-gray-500 italic">No incoming relations.</p>
                  )}
                </div>

                <div className="space-y-2">
                  <div className="text-[11px] text-gray-400 flex items-center gap-1.5">
                    <ArrowUpRight className="w-3.5 h-3.5 text-violet-400" />
                    <span>Outgoing ({selectedConnections.outgoing.length})</span>
                  </div>
                  {selectedConnections.outgoing.length > 0 ? (
                    <div className="space-y-1.5">
                      {selectedConnections.outgoing.map((conn) => (
                        <button
                          type="button"
                          key={conn.edgeId}
                          onClick={() => handleInspectNode(conn.node, true)}
                          className="w-full text-left px-3 py-2 rounded-lg bg-gray-900/80 hover:bg-gray-800 border border-border/70 hover:border-violet-500/40 flex items-center justify-between gap-2 text-xs transition-colors"
                        >
                          <span className="font-medium text-violet-200 truncate">
                            {conn.node.data.label}
                          </span>
                          <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-gray-800 text-gray-400 shrink-0">
                            {conn.label}
                          </span>
                        </button>
                      ))}
                    </div>
                  ) : (
                    <p className="text-[11px] text-gray-500 italic">No outgoing relations.</p>
                  )}
                </div>
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="p-4 rounded-xl bg-gray-900/70 border border-border/80 space-y-2">
                <div className="text-xs font-semibold text-white">No Component Selected</div>
                <p className="text-xs text-gray-400 leading-relaxed">
                  Click any node in the Visual Graph, Tree View, or Component Cards to inspect its technologies, evidence provenance, source files, and connections.
                </p>
              </div>

              {graph && (
                <div className="space-y-2 text-xs">
                  <div className="flex justify-between py-2 border-b border-border/50 text-gray-400">
                    <span>Repository Type</span>
                    <span className="font-semibold text-cyan-300">
                      {REPO_TYPE_LABELS[graph.repository_type || "unknown"] || graph.repository_type}
                    </span>
                  </div>
                  <div className="flex justify-between gap-3 py-2 border-b border-border/50 text-gray-400">
                    <span className="shrink-0">Entrypoint</span>
                    <span className="font-mono text-gray-200 truncate text-right">
                      {graph.entrypoint || "Not confidently identified"}
                    </span>
                  </div>
                  <div className="flex justify-between py-2 border-b border-border/50 text-gray-400">
                    <span>Components / Edges</span>
                    <span className="font-mono text-gray-200">
                      {graph.total_nodes} / {graph.total_edges}
                    </span>
                  </div>
                </div>
              )}

              {filteredNodes.length > 0 && (
                <div className="space-y-2 pt-1">
                  <h4 className="text-[11px] font-semibold uppercase tracking-wider text-gray-400">
                    Components in View ({filteredNodes.length})
                  </h4>
                  <div className="space-y-1.5 max-h-64 overflow-y-auto pr-1">
                    {filteredNodes.map((node) => (
                      <button
                        type="button"
                        key={node.id}
                        onClick={() => handleInspectNode(node, false)}
                        className="w-full text-left px-3 py-2 rounded-lg bg-gray-900/80 hover:bg-gray-800 border border-border/70 hover:border-cyan-500/40 flex items-center justify-between gap-2 text-xs transition-colors"
                      >
                        <span className="font-medium text-gray-200 break-words">
                          {formatArchNodeLabel(node.data.label)}
                        </span>
                        <span className="text-[10px] font-mono uppercase px-1.5 py-0.5 rounded bg-gray-800 text-cyan-300 border border-border shrink-0">
                          {node.data.category}
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
