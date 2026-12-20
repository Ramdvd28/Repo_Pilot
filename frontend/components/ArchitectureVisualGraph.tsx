"use client";

import React, { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Background,
  BaseEdge,
  Controls,
  EdgeLabelRenderer,
  getBezierPath,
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
  Server,
  Sparkles,
} from "lucide-react";
import type { ArchEdge, ArchNode } from "../types/repo";
import {
  computeDagreLayout,
  selectClearLabelPoint,
  type BoxRect,
  type LayoutDirection,
} from "../lib/architectureLayout";
import { exportFlowDiagram, type ExportFormat } from "../lib/architectureExport";

interface ArchitectureFlowNodeData extends Record<string, unknown> {
  archNode: ArchNode;
  direction: LayoutDirection;
  isSelected: boolean;
}

type ArchitectureRFNode = Node<ArchitectureFlowNodeData, "architectureNode">;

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
    border: "border-cyan-500/40",
    selectedBorder: "border-cyan-300 ring-2 ring-cyan-400/60 shadow-lg shadow-cyan-500/20",
    bg: "bg-slate-900/95",
    badge: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30",
    iconColor: "text-cyan-400",
    minimapColor: "#22d3ee",
  },
  frontend: {
    border: "border-sky-500/40",
    selectedBorder: "border-sky-300 ring-2 ring-sky-400/60 shadow-lg shadow-sky-500/20",
    bg: "bg-slate-900/95",
    badge: "bg-sky-500/15 text-sky-300 border-sky-500/30",
    iconColor: "text-sky-400",
    minimapColor: "#38bdf8",
  },
  backend: {
    border: "border-indigo-500/40",
    selectedBorder: "border-indigo-300 ring-2 ring-indigo-400/60 shadow-lg shadow-indigo-500/20",
    bg: "bg-slate-900/95",
    badge: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
    iconColor: "text-indigo-400",
    minimapColor: "#818cf8",
  },
  database: {
    border: "border-emerald-500/40",
    selectedBorder: "border-emerald-300 ring-2 ring-emerald-400/60 shadow-lg shadow-emerald-500/20",
    bg: "bg-slate-900/95",
    badge: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    iconColor: "text-emerald-400",
    minimapColor: "#34d399",
  },
  ai: {
    border: "border-violet-500/40",
    selectedBorder: "border-violet-300 ring-2 ring-violet-400/60 shadow-lg shadow-violet-500/20",
    bg: "bg-slate-900/95",
    badge: "bg-violet-500/15 text-violet-300 border-violet-500/30",
    iconColor: "text-violet-400",
    minimapColor: "#a78bfa",
  },
  external: {
    border: "border-amber-500/40",
    selectedBorder: "border-amber-300 ring-2 ring-amber-400/60 shadow-lg shadow-amber-500/20",
    bg: "bg-slate-900/95",
    badge: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    iconColor: "text-amber-400",
    minimapColor: "#fbbf24",
  },
  module: {
    border: "border-slate-600/70",
    selectedBorder: "border-cyan-300 ring-2 ring-cyan-400/60 shadow-lg shadow-cyan-500/20",
    bg: "bg-gray-900/95",
    badge: "bg-slate-700/60 text-slate-300 border-slate-600",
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
  module: Folder,
};

const ArchitectureFlowNode = memo(function ArchitectureFlowNode({
  data,
}: NodeProps<ArchitectureRFNode>) {
  const { archNode, direction, isSelected } = data;
  const category = archNode.data.category || "module";
  const style = CATEGORY_STYLES[category] || CATEGORY_STYLES.module;
  const IconComp = CATEGORY_ICON_MAP[category] || Layers;
  const technologies = archNode.data.technologies || [];
  const fileCount = (archNode.data.files || []).length;

  const targetPos = direction === "LR" ? Position.Left : Position.Top;
  const sourcePos = direction === "LR" ? Position.Right : Position.Bottom;

  return (
    <div
      className={`w-[260px] rounded-xl border px-3.5 py-3 transition-all select-none ${
        style.bg
      } ${isSelected ? style.selectedBorder : style.border}`}
    >
      <Handle
        type="target"
        position={targetPos}
        className="!w-2 !h-2 !bg-cyan-400 !border-slate-950"
      />

      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <div className="p-1.5 rounded-lg bg-slate-800/90 border border-slate-700/70 shrink-0">
            <IconComp className={`w-3.5 h-3.5 ${style.iconColor}`} />
          </div>
          <span
            className="text-xs font-bold text-white leading-snug line-clamp-2 break-words"
            title={archNode.data.label}
          >
            {archNode.data.label}
          </span>
        </div>

        <span
          className={`text-[9px] font-mono uppercase px-1.5 py-0.5 rounded border shrink-0 ${style.badge}`}
        >
          {category}
        </span>
      </div>

      <div className="mt-2.5 flex flex-wrap items-center gap-1">
        {technologies.slice(0, 3).map((tech) => (
          <span
            key={tech}
            className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-800/90 text-gray-300 border border-slate-700/60 truncate max-w-[110px]"
            title={tech}
          >
            {tech}
          </span>
        ))}
        {technologies.length > 3 && (
          <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-800 text-cyan-300 border border-slate-700">
            +{technologies.length - 3}
          </span>
        )}
        {technologies.length === 0 && (
          <span className="text-[10px] text-gray-500 font-mono">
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

interface ArchitectureEdgeData extends Record<string, unknown> {
  labelText?: string;
  isConnected?: boolean;
  isDimmed?: boolean;
  nodeRects?: BoxRect[];
  siblingRank?: number;
}

type ArchitectureRFEdge = Edge<ArchitectureEdgeData, "architectureEdge">;

function samplePathNumbers(
  edgePath: string,
  t: number
): { x: number; y: number } | null {
  const nums = edgePath.match(/-?\d+(?:\.\d+)?/g);
  if (!nums || nums.length < 8) return null;
  const [sx, sy, cx1, cy1, cx2, cy2, tx, ty] = nums.map(Number);
  const mt = 1 - t;
  return {
    x:
      mt * mt * mt * sx +
      3 * mt * mt * t * cx1 +
      3 * mt * t * t * cx2 +
      t * t * t * tx,
    y:
      mt * mt * mt * sy +
      3 * mt * mt * t * cy1 +
      3 * mt * t * t * cy2 +
      t * t * t * ty,
  };
}

const ArchitectureFlowEdge = memo(function ArchitectureFlowEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  style,
  markerEnd,
  data,
}: EdgeProps<ArchitectureRFEdge>) {
  const [edgePath, defaultX, defaultY] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });

  const labelText = data?.labelText;
  let labelX = defaultX;
  let labelY = defaultY;

  if (labelText && data?.nodeRects && data.nodeRects.length > 0) {
    const rankOffset = ((data.siblingRank || 0) % 2) * 0.08;
    const clear = selectClearLabelPoint(
      (t) => {
        const adjT = Math.min(0.84, Math.max(0.16, t + (t === 0.5 ? rankOffset : 0)));
        return samplePathNumbers(edgePath, adjT);
      },
      labelText,
      data.nodeRects
    );
    if (clear) {
      labelX = clear.x;
      labelY = clear.y;
    }
  }

  return (
    <>
      <BaseEdge id={id} path={edgePath} markerEnd={markerEnd} style={style} />
      {labelText && (
        <EdgeLabelRenderer>
          <div
            style={{
              position: "absolute",
              transform: `translate(-50%, -50%) translate(${labelX}px,${labelY}px)`,
              pointerEvents: "none",
              opacity: data?.isDimmed ? 0.35 : 1,
            }}
            className={`px-1.5 py-0.5 rounded font-mono text-[10px] border shadow-sm whitespace-nowrap ${
              data?.isConnected
                ? "bg-slate-950/95 text-cyan-200 border-cyan-500/40"
                : "bg-slate-950/92 text-slate-300 border-slate-800/90"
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
  onSelectNode: (node: ArchNode) => void;
}

function VisualGraphCanvas({
  nodes,
  edges,
  selectedNodeId,
  repoName,
  onSelectNode,
}: ArchitectureVisualGraphProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const { fitView, getNodes } = useReactFlow();
  const [direction, setDirection] = useState<LayoutDirection>("TB");
  const [exportingFormat, setExportingFormat] = useState<ExportFormat | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  const layout = useMemo(
    () => computeDagreLayout(nodes, edges, direction),
    [nodes, edges, direction]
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
        },
        selected: selectedNodeId === n.id,
      })),
    [layout.nodes, direction, selectedNodeId]
  );

  const flowEdges: ArchitectureRFEdge[] = useMemo(() => {
    const nodeRects: BoxRect[] = layout.nodes.map((n) => ({
      x: n.position.x,
      y: n.position.y,
      width: n.layoutWidth,
      height: n.layoutHeight,
    }));
    const sourceSeen = new Map<string, number>();

    return layout.edges.map((e) => {
      const siblingRank = sourceSeen.get(e.source) || 0;
      sourceSeen.set(e.source, siblingRank + 1);

      const isConnected =
        Boolean(selectedNodeId) &&
        (e.source === selectedNodeId || e.target === selectedNodeId);
      const isDimmed = Boolean(selectedNodeId) && !isConnected;
      const isInferred = e.relationship_type === "inferred";
      const rawLabel = (e.label || "").trim();
      const canvasLabel =
        rawLabel.length > 28 ? `${rawLabel.slice(0, 26)}…` : rawLabel || undefined;

      return {
        id: e.id,
        source: e.source,
        target: e.target,
        type: "architectureEdge",
        animated: isConnected && !isInferred,
        zIndex: isConnected ? 20 : 1,
        markerEnd: {
          type: MarkerType.ArrowClosed,
          width: 15,
          height: 15,
          color: isConnected ? "#22d3ee" : "#64748b",
        },
        style: {
          stroke: isConnected ? "#22d3ee" : "#475569",
          strokeWidth: isConnected ? 2.4 : 1.4,
          strokeDasharray: isInferred ? "5 4" : undefined,
          opacity: isDimmed ? 0.28 : 1,
        },
        data: {
          labelText: canvasLabel,
          isConnected,
          isDimmed,
          nodeRects,
          siblingRank,
        },
      };
    });
  }, [layout.edges, layout.nodes, selectedNodeId]);

  const fitPadding = useMemo(
    () => ({
      top: "26px" as const,
      right: "30px" as const,
      bottom: "118px" as const,
      left: "48px" as const,
    }),
    []
  );

  useEffect(() => {
    const timer = setTimeout(() => {
      fitView({ padding: fitPadding, duration: 250 });
    }, 45);
    return () => clearTimeout(timer);
  }, [direction, nodes.length, edges.length, fitView, fitPadding]);

  const handleNodeClick = useCallback(
    (_event: React.MouseEvent, rfNode: ArchitectureRFNode) => {
      onSelectNode(rfNode.data.archNode);
    },
    [onSelectNode]
  );

  const handleExport = async (format: ExportFormat) => {
    setExportError(null);
    setExportingFormat(format);
    try {
      const measuredMap = new Map(getNodes().map((n) => [n.id, n]));
      const exportNodes: Node[] = flowNodes.map((fn) => {
        const live = measuredMap.get(fn.id);
        return live
          ? {
              ...fn,
              measured: live.measured ?? fn.measured,
              width: live.width ?? fn.width,
              height: live.height ?? fn.height,
            }
          : fn;
      });
      await exportFlowDiagram({
        containerElement: containerRef.current,
        nodes: exportNodes,
        edges: layout.edges,
        repoName,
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
            title="Export diagram as PNG"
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
            title="Export diagram as SVG"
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
      <div
        ref={containerRef}
        className="w-full h-[460px] sm:h-[560px] lg:h-[620px] bg-gray-950"
      >
        <ReactFlow
          nodes={flowNodes}
          edges={flowEdges}
          nodeTypes={NODE_TYPES}
          edgeTypes={EDGE_TYPES}
          onNodeClick={handleNodeClick}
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
              width: 148,
              height: 100,
              backgroundColor: "#0f172a",
              border: "1px solid rgba(51, 65, 85, 0.7)",
              borderRadius: "0.75rem",
            }}
          />
        </ReactFlow>
      </div>

      {/* Edge Legend */}
      <div className="px-4 py-2.5 bg-gray-900/70 border-t border-border/50 flex flex-wrap items-center gap-4 text-[11px] text-gray-400 font-mono">
        <span className="flex items-center gap-1.5">
          <span className="inline-block w-5 h-0.5 bg-cyan-400" />
          Verified relation
        </span>
        <span className="flex items-center gap-1.5">
          <span className="inline-block w-5 h-0.5 border-b border-dashed border-slate-400" />
          Inferred dependency
        </span>
        <span className="ml-auto text-gray-500">Click any node to inspect details</span>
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
