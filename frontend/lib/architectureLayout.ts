import dagre from "@dagrejs/dagre";
import type { ArchEdge, ArchNode } from "../types/repo";

export type LayoutDirection = "TB" | "LR";

export const DEFAULT_NODE_WIDTH = 260;
export const DEFAULT_NODE_HEIGHT = 112;

export interface LayoutedArchNode extends ArchNode {
  layoutWidth: number;
  layoutHeight: number;
}

/**
 * Computes deterministic, non-overlapping hierarchical coordinates using Dagre
 * while guarding against missing edge endpoints or cyclic edge sets.
 */
export function computeDagreLayout(
  nodes: ArchNode[],
  edges: ArchEdge[],
  direction: LayoutDirection = "TB"
): { nodes: LayoutedArchNode[]; edges: ArchEdge[] } {
  if (nodes.length === 0) {
    return { nodes: [], edges: [] };
  }

  const g = new dagre.graphlib.Graph();
  g.setDefaultEdgeLabel(() => ({}));
  g.setGraph({
    rankdir: direction,
    nodesep: direction === "TB" ? 86 : 68,
    ranksep: direction === "TB" ? 112 : 148,
    marginx: 36,
    marginy: 36,
  });

  const validIds = new Set<string>();
  for (const node of nodes) {
    validIds.add(node.id);
    const hasTechs = (node.data.technologies || []).length > 0;
    const wrapsTitle = (node.data.label || "").length > 26;
    const height = hasTechs ? (wrapsTitle ? 132 : 122) : wrapsTitle ? 118 : DEFAULT_NODE_HEIGHT;
    g.setNode(node.id, {
      width: DEFAULT_NODE_WIDTH,
      height,
    });
  }

  const validEdges: ArchEdge[] = [];
  for (const edge of edges) {
    if (
      validIds.has(edge.source) &&
      validIds.has(edge.target) &&
      edge.source !== edge.target
    ) {
      validEdges.push(edge);
      g.setEdge(edge.source, edge.target);
    }
  }

  dagre.layout(g);

  const layoutedNodes: LayoutedArchNode[] = nodes.map((node) => {
    const pos = g.node(node.id);
    const width = pos?.width ?? DEFAULT_NODE_WIDTH;
    const height = pos?.height ?? DEFAULT_NODE_HEIGHT;
    const x = pos ? pos.x - width / 2 : node.position.x;
    const y = pos ? pos.y - height / 2 : node.position.y;
    return {
      ...node,
      layoutWidth: width,
      layoutHeight: height,
      position: {
        x: Math.round(x),
        y: Math.round(y),
      },
    };
  });

  return { nodes: layoutedNodes, edges: validEdges };
}

export interface BoxRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

function rectsOverlap(a: BoxRect, b: BoxRect, margin: number = 0): boolean {
  return (
    a.x - margin < b.x + b.width &&
    a.x + a.width + margin > b.x &&
    a.y - margin < b.y + b.height &&
    a.y + a.height + margin > b.y
  );
}

/**
 * Evaluates candidate points along a curve (or SVG path) and picks the first
 * point whose label box avoids overlapping node cards and previously placed labels.
 */
export function selectClearLabelPoint(
  sampleAt: (t: number) => { x: number; y: number } | null,
  labelText: string,
  nodeRects: BoxRect[],
  placedLabelRects: BoxRect[] = []
): { x: number; y: number; rect: BoxRect } | null {
  const pillW = Math.max(48, Math.round(Math.min(labelText.length, 28) * 6.4 + 16));
  const pillH = 22;
  const candidateTs = [0.5, 0.28, 0.72, 0.36, 0.64, 0.2, 0.8];

  let fallbackPoint: { x: number; y: number; rect: BoxRect } | null = null;
  let clearOfNodesFallback: { x: number; y: number; rect: BoxRect } | null = null;

  for (const t of candidateTs) {
    const pt = sampleAt(t);
    if (!pt || !Number.isFinite(pt.x) || !Number.isFinite(pt.y)) continue;
    const rect: BoxRect = {
      x: pt.x - pillW / 2,
      y: pt.y - pillH / 2,
      width: pillW,
      height: pillH,
    };
    const candidate = { x: pt.x, y: pt.y, rect };
    if (!fallbackPoint) fallbackPoint = candidate;

    const hitsNode = nodeRects.some((nr) => rectsOverlap(rect, nr, 6));
    if (!hitsNode) {
      if (!clearOfNodesFallback) clearOfNodesFallback = candidate;
      const hitsLabel = placedLabelRects.some((lr) => rectsOverlap(rect, lr, 4));
      if (!hitsLabel) {
        return candidate;
      }
    }
  }

  return clearOfNodesFallback || fallbackPoint;
}
