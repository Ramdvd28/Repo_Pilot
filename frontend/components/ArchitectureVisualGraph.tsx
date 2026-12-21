"use client";

import React, { memo, useCallback, useEffect, useMemo, useState } from "react";
import {
  Background,
  BaseEdge,
  Controls,
  EdgeLabelRenderer,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  ArrowDownUp,
  ArrowLeftRight,
  Database,
  Download,
  Folder,
  Github,
  Layers,
  Layout,
  Loader2,
  Maximize2,
  Package,
  Server,
  Sparkles,
  X,
} from "lucide-react";
import type { ArchEdge, ArchNode } from "../types/repo";
import {
  computeDagreLayout,
  routeArchitectureEdges,
  type LayoutDirection,
  type NodeCardLayoutMeta,
} from "../lib/architectureLayout";
import { exportFlowDiagram, type ExportFormat } from "../lib/architectureExport";

interface ArchitectureFlowNodeData extends Record<string, unknown> {
  archNode: ArchNode;
  direction: LayoutDirection;
  isSelected: boolean;
  layoutWidth: number;
  layoutHeight: number;
  layoutMeta: NodeCardLayoutMeta;
}

type ArchitectureRFNode = Node<ArchitectureFlowNodeData, "architectureNode">;

interface ArchitectureEdgeData extends Record<string, unknown> {
  routedPath: string;
  labelX: number;
  labelY: number;
  labelText?: string;
  isConnected?: boolean;
  isDimmed?: boolean;
}

type ArchitectureRFEdge = Edge<ArchitectureEdgeData, "architectureEdge">;

const CATEGORY_STYLES: Record<
  string,
  {
    border: string;
    selectedBorder: string;
    bg: string;
    badge: string;
    iconColor: string;
    minimapColor: string;
  }
> = {
  core: {
    border: "border-cyan-500/50",
    selectedBorder: "border-cyan-300 ring-2 ring-cyan-400/70 shadow-lg shadow-cyan-500/25",
    bg: "bg-slate-900/95",
    badge: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30",
    iconColor: "text-cyan-400",
    minimapColor: "#22d3ee",
  },
  frontend: {
    border: "border-sky-500/50",
    selectedBorder: "border-sky-300 ring-2 ring-sky-400/70 shadow-lg shadow-sky-500/25",
    bg: "bg-slate-900/95",
    badge: "bg-sky-500/15 text-sky-300 border-sky-500/30",
    iconColor: "text-sky-400",
    minimapColor: "#38bdf8",
  },
  backend: {
    border: "border-indigo-500/50",
    selectedBorder: "border-indigo-300 ring-2 ring-indigo-400/70 shadow-lg shadow-indigo-500/25",
    bg: "bg-slate-900/95",
    badge: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
    iconColor: "text-indigo-400",
    minimapColor: "#818cf8",
  },
  database: {
    border: "border-emerald-500/50",
    selectedBorder: "border-emerald-300 ring-2 ring-emerald-400/70 shadow-lg shadow-emerald-500/25",
    bg: "bg-slate-900/95",
    badge: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    iconColor: "text-emerald-400",
    minimapColor: "#34d399",
  },
  ai: {
    border: "border-violet-500/50",
    selectedBorder: "border-violet-300 ring-2 ring-violet-400/70 shadow-lg shadow-violet-500/25",
    bg: "bg-slate-900/95",
    badge: "bg-violet-500/15 text-violet-300 border-violet-500/30",
    iconColor: "text-violet-400",
    minimapColor: "#a78bfa",
  },
  external: {
    border: "border-amber-500/50",
    selectedBorder: "border-amber-300 ring-2 ring-amber-400/70 shadow-lg shadow-amber-500/25",
    bg: "bg-slate-900/95",
    badge: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    iconColor: "text-amber-400",
    minimapColor: "#fbbf24",
  },
  package: {
    border: "border-teal-500/55",
    selectedBorder: "border-teal-300 ring-2 ring-teal-400/70 shadow-lg shadow-teal-500/25",
    bg: "bg-slate-900/95",
    badge: "bg-teal-500/15 text-teal-300 border-teal-500/30",
    iconColor: "text-teal-400",
    minimapColor: "#2dd4bf",
  },
  module: {
    border: "border-slate-500/70",
    selectedBorder: "border-cyan-300 ring-2 ring-cyan-400/70 shadow-lg shadow-cyan-500/25",
    bg: "bg-gray-900/95",
    badge: "bg-slate-700/70 text-slate-200 border-slate-600",
    iconColor: "text-slate-300",
    minimapColor: "#94a3b8",
  },
};

const CATEGORY_ICON_MAP: Record<string, React.ComponentType<{ className?: string }>> = {
  core: Layers,
  frontend: Layout,
  backend: Server,
  database: Database,
  ai: Sparkles,
  external: Github,
  package: Package,
  module: Folder,
};

const ArchitectureFlowNode = memo(function ArchitectureFlowNode({
  data,
}: NodeProps<ArchitectureRFNode>) {
  const { archNode, direction, isSelected, layoutWidth, layoutHeight, layoutMeta } = data;
  const category = archNode.data.category || "module";
  const style = CATEGORY_STYLES[category] || CATEGORY_STYLES.module;
  const IconComp = CATEGORY_ICON_MAP[category] || Layers;
  const technologies = layoutMeta.technologies;
  const fileCount = (archNode.data.files || []).length;

  const targetPos = direction === "LR" ? Position.Left : Position.Top;
  const sourcePos = direction === "LR" ? Position.Right : Position.Bottom;

  return (
    <div
      style={{ width: `${layoutWidth}px`, minHeight: `${layoutHeight}px` }}
      className={`rounded-xl border px-3.5 py-3 transition-all select-none flex flex-col justify-between ${
        style.bg
      } ${isSelected ? style.selectedBorder : style.border}`}
    >
      <Handle
        type="target"
        position={targetPos}
        className="!w-2 !h-2 !bg-cyan-400 !border-slate-950"
      />

      <div className="flex items-start justify-between gap-2">
        <div className="flex items-start gap-2 min-w-0">
          <div className="p-1.5 rounded-lg bg-slate-800/90 border border-slate-700/70 shrink-0 mt-0.5">
            <IconComp className={`w-3.5 h-3.5 ${style.iconColor}`} />
          </div>
          <div className="min-w-0">
            <span className="text-xs font-bold text-white leading-snug break-words block">
              {layoutMeta.displayLabel}
            </span>
            {layoutMeta.packagePath && (
              <span className="text-[10px] font-mono text-gray-400 block truncate">
                {layoutMeta.packagePath}
              </span>
            )}
          </div>
        </div>

        <span
          className={`text-[9px] font-mono uppercase px-1.5 py-0.5 rounded border shrink-0 ${style.badge}`}
        >
          {category}
        </span>
      </div>

      <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
        {technologies.map((tech) => (
          <span
            key={tech}
            className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-800/95 text-slate-200 border border-slate-700/80 whitespace-nowrap"
          >
            {tech}
          </span>
        ))}
        {technologies.length === 0 && (
          <span className="text-[10px] text-gray-400 font-mono">
            {fileCount > 0 ? `${fileCount} source file${fileCount === 1 ? "" : "s"}` : "Detected node"}
          </span>
        )}
      </div>

      <Handle
        type="source"
        position={sourcePos}
        className="!w-2 !h-2 !bg-cyan-400 !border-slate-950"
      />
    </div>
  );
});

const ArchitectureFlowEdge = memo(function ArchitectureFlowEdge({
  id,
  style,
  markerEnd,
  data,
}: EdgeProps<ArchitectureRFEdge>) {
  const path = data?.routedPath || "";
  const labelText = data?.labelText;
  const labelX = data?.labelX ?? 0;
  const labelY = data?.labelY ?? 0;

  return (
    <>
      <BaseEdge id={id} path={path} markerEnd={markerEnd} style={style} />
      {labelText && (
        <EdgeLabelRenderer>
          <div
            style={{
              position: "absolute",
              transform: `translate(-50%, -50%) translate(${labelX}px,${labelY}px)`,
              pointerEvents: "none",
              opacity: data?.isDimmed ? 0.85 : 1,
              zIndex: data?.isConnected ? 30 : 15,
            }}
            className={`px-2 py-0.5 rounded font-mono text-[10px] border shadow-md whitespace-nowrap ${
              data?.isConnected
                ? "bg-slate-950 text-cyan-200 border-cyan-400/60"
                : "bg-slate-950 text-slate-200 border-slate-700"
            }`}
          >
            {labelText}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
});

const NODE_TYPES = {
  architectureNode: ArchitectureFlowNode,
};

const EDGE_TYPES = {
  architectureEdge: ArchitectureFlowEdge,
};

interface ArchitectureVisualGraphProps {
  nodes: ArchNode[];
  edges: ArchEdge[];
  selectedNodeId: string | null;
  repoName: string;
  onSelectNode: (node: ArchNode | null) => void;
}

function VisualGraphCanvas({
  nodes,
  edges,
  selectedNodeId,
  repoName,
  onSelectNode,
}: ArchitectureVisualGraphProps) {
  const { fitView } = useReactFlow();
  const [direction, setDirection] = useState<LayoutDirection>("TB");
  const [exportingFormat, setExportingFormat] = useState<ExportFormat | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  const layout = useMemo(
    () => computeDagreLayout(nodes, edges, direction),
    [nodes, edges, direction]
  );

  const routedEdges = useMemo(
    () => routeArchitectureEdges(layout.nodes, layout.edges, direction),
    [layout.nodes, layout.edges, direction]
  );

  const flowNodes: ArchitectureRFNode[] = useMemo(
    () =>
      layout.nodes.map((n) => ({
        id: n.id,
        type: "architectureNode",
        position: n.position,
        initialWidth: n.layoutWidth,
        initialHeight: n.layoutHeight,
        data: {
          archNode: n,
          direction,
          isSelected: selectedNodeId === n.id,
          layoutWidth: n.layoutWidth,
          layoutHeight: n.layoutHeight,
          layoutMeta: n.layoutMeta,
        },
        selected: selectedNodeId === n.id,
      })),
    [layout.nodes, direction, selectedNodeId]
  );

  const flowEdges: ArchitectureRFEdge[] = useMemo(
    () =>
      layout.edges.map((e) => {
        const route = routedEdges.get(e.id);
        const hasSelection = Boolean(selectedNodeId);
        const isConnected =
          hasSelection &&
          (e.source === selectedNodeId || e.target === selectedNodeId);
        const isDimmed = hasSelection && !isConnected;
        const relType = e.relationship_type || "verified";
        const isAnimatedRuntime = isConnected && (relType === "verified" || relType === "runtime" || relType === "workspace");
        const strokeDasharray =
          relType === "type_only"
            ? "3 4"
            : relType === "configuration"
              ? "8 4 2 4"
              : relType === "development"
                ? "4 4"
                : relType === "inferred"
                  ? "6 4"
                  : undefined;
        const baseColor =
          relType === "type_only"
            ? "#38bdf8"
            : relType === "configuration"
              ? "#a78bfa"
              : relType === "development"
                ? "#64748b"
                : hasSelection
                  ? "#64748b"
                  : "#94a3b8";

        return {
          id: e.id,
          source: e.source,
          target: e.target,
          type: "architectureEdge",
          animated: isAnimatedRuntime,
          zIndex: isConnected ? 20 : 2,
          markerEnd: {
            type: MarkerType.ArrowClosed,
            width: 16,
            height: 16,
            color: isConnected ? "#22d3ee" : relType === "type_only" ? "#38bdf8" : relType === "configuration" ? "#a78bfa" : "#cbd5e1",
          },
          style: {
            stroke: isConnected ? "#22d3ee" : baseColor,
            strokeWidth: isConnected ? 2.5 : 1.75,
            strokeDasharray,
            opacity: isDimmed ? 0.72 : 1,
          },
          data: {
            routedPath: route?.pathD || "",
            labelX: route?.labelX ?? 0,
            labelY: route?.labelY ?? 0,
            labelText: route?.labelText,
            isConnected,
            isDimmed,
          },
        };
      }),
    [layout.edges, routedEdges, selectedNodeId]
  );

  const fitPadding = useMemo(
    () => ({
      top: "20px" as const,
      right: "24px" as const,
      bottom: "102px" as const,
      left: "44px" as const,
    }),
    []
  );

  useEffect(() => {
    const timer = setTimeout(() => {
      fitView({ padding: fitPadding, duration: 250 });
    }, 45);
    return () => clearTimeout(timer);
  }, [direction, nodes.length, edges.length, fitView, fitPadding]);

  // Escape key clears active selection when Visual Graph is active
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || !selectedNodeId) return;
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.isContentEditable)
      ) {
        return;
      }
      onSelectNode(null);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [selectedNodeId, onSelectNode]);

  const handleNodeClick = useCallback(
    (_event: React.MouseEvent, rfNode: ArchitectureRFNode) => {
      onSelectNode(rfNode.data.archNode);
    },
    [onSelectNode]
  );

  const handlePaneClick = useCallback(() => {
    onSelectNode(null);
  }, [onSelectNode]);

  const handleExport = async (format: ExportFormat) => {
    setExportError(null);
    setExportingFormat(format);
    try {
      await exportFlowDiagram({
        nodes: flowNodes,
        edges: layout.edges,
        repoName,
        direction,
        routedEdges,
        format,
      });
    } catch (err) {
      setExportError(
        err instanceof Error ? err.message : `Failed to export ${format.toUpperCase()}.`
      );
    } finally {
      setExportingFormat(null);
    }
  };

  if (nodes.length === 0) {
    return (
      <div className="bg-gray-950/90 border border-border/80 rounded-2xl p-12 min-h-[460px] flex flex-col items-center justify-center text-center space-y-2">
        <Layers className="w-8 h-8 text-gray-600" />
        <h3 className="text-sm font-semibold text-white">No Components Match This Filter</h3>
        <p className="text-xs text-gray-400 max-w-sm">
          Switch back to &quot;All Components&quot; or select another category to view architecture nodes.
        </p>
      </div>
    );
  }

  return (
    <div className="bg-gray-950/90 border border-border/80 rounded-2xl overflow-hidden shadow-2xl flex flex-col">
      {/* Top Graph Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 bg-gray-900/90 border-b border-border/60 text-xs">
        <div className="flex items-center gap-3 text-gray-300 font-mono">
          <span className="text-cyan-400 font-semibold flex items-center gap-1.5">
            <Layers className="w-3.5 h-3.5" />
            <span>{nodes.length} Node(s)</span>
          </span>
          <span className="text-gray-600">|</span>
          <span className="text-gray-400">{flowEdges.length} Edge(s)</span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {selectedNodeId && (
            <button
              type="button"
              onClick={() => onSelectNode(null)}
              className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-cyan-500/40 text-cyan-200 flex items-center gap-1.5 transition-colors"
              title="Clear selected component (Esc)"
            >
              <X className="w-3.5 h-3.5 text-cyan-400" />
              <span>Clear Selection</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => setDirection((prev) => (prev === "TB" ? "LR" : "TB"))}
            className="px-2.5 py-1.5 rounded-lg bg-gray-800 hover:bg-gray-700 border border-border text-gray-200 flex items-center gap-1.5 transition-colors"
            title="Switch layout orientation"
          >
            {direction === "TB" ? (
              <>
                <ArrowLeftRight className="w-3.5 h-3.5 text-cyan-400" />
                <span>Horizontal</span>
              </>
            ) : (
              <>
                <ArrowDownUp className="w-3.5 h-3.5 text-cyan-400" />
                <span>Vertical</span>
              </>
            )}
          </button>

          <button
            type="button"
            onClick={() => fitView({ padding: fitPadding, duration: 250 })}
            className="px-2.5 py-1.5 rounded-lg bg-gray-800 hover:bg-gray-700 border border-border text-gray-200 flex items-center gap-1.5 transition-colors"
            title="Fit diagram to view"
          >
            <Maximize2 className="w-3.5 h-3.5 text-cyan-400" />
            <span>Fit View</span>
          </button>

          <button
            type="button"
            disabled={exportingFormat !== null}
            onClick={() => handleExport("png")}
            className="px-2.5 py-1.5 rounded-lg bg-cyan-600/20 hover:bg-cyan-600/30 border border-cyan-500/40 text-cyan-200 flex items-center gap-1.5 transition-colors disabled:opacity-50"
            title="Export complete diagram as PNG"
          >
            {exportingFormat === "png" ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Download className="w-3.5 h-3.5" />
            )}
            <span>PNG</span>
          </button>

          <button
            type="button"
            disabled={exportingFormat !== null}
            onClick={() => handleExport("svg")}
            className="px-2.5 py-1.5 rounded-lg bg-violet-600/20 hover:bg-violet-600/30 border border-violet-500/40 text-violet-200 flex items-center gap-1.5 transition-colors disabled:opacity-50"
            title="Export complete diagram as SVG"
          >
            {exportingFormat === "svg" ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Download className="w-3.5 h-3.5" />
            )}
            <span>SVG</span>
          </button>
        </div>
      </div>

      {exportError && (
        <div className="px-4 py-2 bg-rose-500/10 border-b border-rose-500/30 text-xs text-rose-300">
          {exportError}
        </div>
      )}

      {/* React Flow Viewport Container */}
      <div className="w-full h-[460px] sm:h-[560px] lg:h-[620px] bg-gray-950">
        <ReactFlow
          nodes={flowNodes}
          edges={flowEdges}
          nodeTypes={NODE_TYPES}
          edgeTypes={EDGE_TYPES}
          onNodeClick={handleNodeClick}
          onPaneClick={handlePaneClick}
          fitView
          fitViewOptions={{ padding: fitPadding }}
          minZoom={0.2}
          maxZoom={1.75}
          nodesDraggable={false}
          nodesConnectable={false}
          elementsSelectable
          proOptions={{ hideAttribution: true }}
        >
          <Background color="#1e293b" gap={22} size={1} />
          <Controls showInteractive={false} />
          <MiniMap
            pannable
            zoomable
            nodeColor={(n) => {
              const cat = (n as ArchitectureRFNode).data?.archNode?.data?.category || "module";
              return (CATEGORY_STYLES[cat] || CATEGORY_STYLES.module).minimapColor;
            }}
            maskColor="rgba(2, 6, 23, 0.78)"
            style={{
              width: 144,
              height: 94,
              backgroundColor: "#0f172a",
              border: "1px solid rgba(51, 65, 85, 0.75)",
              borderRadius: "0.75rem",
            }}
          />
        </ReactFlow>
      </div>

      {/* Edge Legend */}
      <div className="px-4 py-2.5 bg-gray-900/70 border-t border-border/50 flex flex-wrap items-center gap-4 text-[11px] text-gray-400 font-mono">
        <span className="flex items-center gap-1.5">
          <span className="inline-block w-5 h-0.5 bg-slate-300" />
          Runtime / Verified
        </span>
        <span className="flex items-center gap-1.5">
          <span className="inline-block w-5 h-0.5 border-b border-dotted border-sky-400" />
          Type-only
        </span>
        <span className="flex items-center gap-1.5">
          <span className="inline-block w-5 h-0.5 border-b border-dashed border-violet-400" />
          Config / Extends
        </span>
        <span className="flex items-center gap-1.5">
          <span className="inline-block w-5 h-0.5 border-b border-dashed border-slate-400" />
          Inferred / Dev
        </span>
        <span className="ml-auto text-gray-500">
          Click node to inspect • Click canvas or press Esc to deselect
        </span>
      </div>
    </div>
  );
}

export function ArchitectureVisualGraph(props: ArchitectureVisualGraphProps) {
  return (
    <ReactFlowProvider>
      <VisualGraphCanvas {...props} />
    </ReactFlowProvider>
  );
}
