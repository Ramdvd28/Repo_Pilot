"use client";

import React, { useMemo, useState } from "react";
import {
  ArrowDownLeft,
  ArrowUpRight,
  ChevronDown,
  ChevronRight,
  ChevronsDownUp,
  ChevronsUpDown,
  Database,
  Folder,
  Github,
  Layers,
  Layout,
  Package,
  Server,
  Sparkles,
} from "lucide-react";
import type { ArchEdge, ArchNode } from "../types/repo";
import {
  buildArchitectureTree,
  collectExpandableTreeIds,
  dedupeDisplayTechnologies,
  formatArchNodeLabel,
} from "../lib/architecture";

interface ArchitectureTreeViewProps {
  visibleNodes: ArchNode[];
  allNodes: ArchNode[];
  edges: ArchEdge[];
  selectedNodeId: string | null;
  onSelectNode: (node: ArchNode) => void;
}

const CATEGORY_ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
  core: Layers,
  frontend: Layout,
  backend: Server,
  database: Database,
  ai: Sparkles,
  external: Github,
  package: Package,
  module: Folder,
};

export function ArchitectureTreeView({
  visibleNodes,
  allNodes,
  edges,
  selectedNodeId,
  onSelectNode,
}: ArchitectureTreeViewProps) {
  const groups = useMemo(
    () => buildArchitectureTree(visibleNodes, allNodes, edges),
    [visibleNodes, allNodes, edges]
  );

  const allExpandableIds = useMemo(
    () => collectExpandableTreeIds(groups),
    [groups]
  );

  const [collapsedMap, setCollapsedMap] = useState<Record<string, boolean>>({});

  const isExpanded = (id: string): boolean => !collapsedMap[id];

  const toggleExpanded = (id: string) => {
    setCollapsedMap((prev) => ({
      ...prev,
      [id]: !prev[id],
    }));
  };

  const handleExpandAll = () => {
    setCollapsedMap({});
  };

  const handleCollapseAll = () => {
    const next: Record<string, boolean> = {};
    for (const id of allExpandableIds) {
      next[id] = true;
    }
    setCollapsedMap(next);
  };

  if (groups.length === 0) {
    return (
      <div className="bg-gray-950/90 border border-border/80 rounded-2xl p-12 min-h-[420px] flex flex-col items-center justify-center text-center space-y-2">
        <Folder className="w-8 h-8 text-gray-600" />
        <h3 className="text-sm font-semibold text-white">No Hierarchy Items Match Filter</h3>
        <p className="text-xs text-gray-400">
          Select &quot;All Components&quot; to inspect the full architecture hierarchy.
        </p>
      </div>
    );
  }

  return (
    <div className="bg-gray-950/90 border border-border/80 rounded-2xl overflow-hidden shadow-2xl">
      {/* Tree Controls Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3.5 bg-gray-900/90 border-b border-border/60 text-xs">
        <div className="flex items-center gap-2 font-mono text-cyan-400 font-semibold">
          <Folder className="w-4 h-4" />
          <span>Architecture Hierarchy ({visibleNodes.length} Components)</span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleExpandAll}
            className="px-2.5 py-1.5 rounded-lg bg-gray-800 hover:bg-gray-700 border border-border text-gray-200 flex items-center gap-1.5 transition-colors"
          >
            <ChevronsUpDown className="w-3.5 h-3.5 text-cyan-400" />
            <span>Expand All</span>
          </button>
          <button
            type="button"
            onClick={handleCollapseAll}
            className="px-2.5 py-1.5 rounded-lg bg-gray-800 hover:bg-gray-700 border border-border text-gray-200 flex items-center gap-1.5 transition-colors"
          >
            <ChevronsDownUp className="w-3.5 h-3.5 text-cyan-400" />
            <span>Collapse All</span>
          </button>
        </div>
      </div>

      {/* Expandable Groups */}
      <div className="p-5 space-y-4">
        {groups.map((group) => {
          const groupOpen = isExpanded(group.id);
          return (
            <div
              key={group.id}
              className="rounded-xl border border-border/70 bg-surface/60 overflow-hidden"
            >
              <button
                type="button"
                onClick={() => toggleExpanded(group.id)}
                className="w-full px-4 py-3 flex items-center justify-between gap-3 bg-gray-900/70 hover:bg-gray-900 text-left transition-colors"
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  {groupOpen ? (
                    <ChevronDown className="w-4 h-4 text-cyan-400 shrink-0" />
                  ) : (
                    <ChevronRight className="w-4 h-4 text-gray-400 shrink-0" />
                  )}
                  <div className="min-w-0">
                    <div className="text-xs font-bold text-white uppercase tracking-wider">
                      {group.title}
                    </div>
                    <div className="text-[11px] text-gray-400 truncate">
                      {group.subtitle}
                    </div>
                  </div>
                </div>
                <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-gray-800 text-cyan-300 border border-border shrink-0">
                  {group.items.length}
                </span>
              </button>

              {groupOpen && (
                <div className="p-3 space-y-2.5 border-t border-border/50">
                  {group.items.map(({ node, incoming, outgoing }) => {
                    const isSelected = selectedNodeId === node.id;
                    const itemOpen = isExpanded(node.id);
                    const IconComp = CATEGORY_ICONS[node.data.category] || Layers;
                    const techs = dedupeDisplayTechnologies(node.data.technologies);
                    const files = node.data.files || [];
                    const hasSubdetails =
                      techs.length > 0 ||
                      files.length > 0 ||
                      incoming.length > 0 ||
                      outgoing.length > 0;

                    return (
                      <div
                        key={node.id}
                        className={`rounded-xl border transition-all ${
                          isSelected
                            ? "bg-cyan-950/35 border-cyan-400 ring-1 ring-cyan-400/70"
                            : "bg-gray-900/50 border-border/70 hover:border-cyan-500/40"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2 px-3.5 py-2.5">
                          <div className="flex items-center gap-2 min-w-0 flex-1">
                            {hasSubdetails ? (
                              <button
                                type="button"
                                onClick={() => toggleExpanded(node.id)}
                                aria-label={
                                  itemOpen
                                    ? `Collapse ${node.data.label}`
                                    : `Expand ${node.data.label}`
                                }
                                className="p-1 rounded hover:bg-gray-800 text-gray-400 hover:text-white shrink-0"
                              >
                                {itemOpen ? (
                                  <ChevronDown className="w-3.5 h-3.5 text-cyan-400" />
                                ) : (
                                  <ChevronRight className="w-3.5 h-3.5" />
                                )}
                              </button>
                            ) : (
                              <span className="w-5 shrink-0" />
                            )}

                            <button
                              type="button"
                              onClick={() => onSelectNode(node)}
                              className="flex items-center gap-2 min-w-0 flex-1 text-left"
                            >
                              <IconComp className="w-4 h-4 text-cyan-400 shrink-0" />
                              <span className="text-xs font-semibold text-white break-words">
                                {formatArchNodeLabel(node.data.label)}
                                {node.data.package_path && (
                                  <span className="ml-2 text-[10px] font-mono text-gray-400 font-normal">
                                    ({node.data.package_path})
                                  </span>
                                )}
                              </span>
                            </button>
                          </div>

                          <div className="flex items-center gap-2 shrink-0">
                            <span className="text-[10px] font-mono uppercase px-2 py-0.5 rounded bg-gray-800 text-gray-300 border border-border">
                              {node.data.category}
                            </span>
                            <button
                              type="button"
                              onClick={() => onSelectNode(node)}
                              className={`text-[11px] font-semibold px-2 py-0.5 rounded-md border transition-colors ${
                                isSelected
                                  ? "bg-cyan-500/20 text-cyan-200 border-cyan-400/50"
                                  : "text-cyan-400 hover:bg-cyan-500/10 border-transparent hover:border-cyan-500/30"
                              }`}
                            >
                              {isSelected ? "Inspecting" : "Inspect"}
                            </button>
                          </div>
                        </div>

                        {itemOpen && hasSubdetails && (
                          <div className="px-4 pb-3 pt-1 pl-10 space-y-2 border-t border-border/40 text-[11px]">
                            {techs.length > 0 && (
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="text-gray-400">Technologies:</span>
                                {techs.map((tech) => (
                                  <span
                                    key={tech}
                                    className="font-mono px-1.5 py-0.5 rounded bg-gray-800 text-cyan-200 border border-border/60"
                                  >
                                    {tech}
                                  </span>
                                ))}
                              </div>
                            )}

                            {files.length > 0 && (
                              <div className="text-gray-400 font-mono truncate">
                                Evidence files ({files.length}): {files.slice(0, 3).join(", ")}
                                {files.length > 3 ? ` +${files.length - 3} more` : ""}
                              </div>
                            )}

                            {(incoming.length > 0 || outgoing.length > 0) && (
                              <div className="pt-1 flex flex-wrap gap-2">
                                {outgoing.map((rel) => (
                                  <button
                                    type="button"
                                    key={`out-${rel.edgeId}`}
                                    onClick={() => onSelectNode(rel.node)}
                                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-violet-500/10 hover:bg-violet-500/20 text-violet-200 border border-violet-500/30 font-mono transition-colors"
                                    title={`Inspect ${rel.node.data.label}`}
                                  >
                                    <ArrowUpRight className="w-3 h-3 text-violet-400" />
                                    <span>{rel.node.data.label}</span>
                                    <span className="text-gray-400">({rel.label})</span>
                                  </button>
                                ))}
                                {incoming.map((rel) => (
                                  <button
                                    type="button"
                                    key={`in-${rel.edgeId}`}
                                    onClick={() => onSelectNode(rel.node)}
                                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-cyan-500/10 hover:bg-cyan-500/20 text-cyan-200 border border-cyan-500/30 font-mono transition-colors"
                                    title={`Inspect ${rel.node.data.label}`}
                                  >
                                    <ArrowDownLeft className="w-3 h-3 text-cyan-400" />
                                    <span>{rel.node.data.label}</span>
                                    <span className="text-gray-400">({rel.label})</span>
                                  </button>
                                ))}
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
