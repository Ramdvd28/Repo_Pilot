import dagre from "@dagrejs/dagre";
import type { ArchEdge, ArchNode } from "../types/repo";
import { dedupeDisplayTechnologies, formatArchNodeLabel } from "./architecture";

export type LayoutDirection = "TB" | "LR";

export const DEFAULT_NODE_WIDTH = 276;
export const DEFAULT_NODE_HEIGHT = 114;

export interface BoxRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface NodeCardLayoutMeta {
  width: number;
  height: number;
  displayLabel: string;
  packagePath?: string;
  titleLines: string[];
  technologies: string[];
  techRows: string[][];
}

export interface LayoutedArchNode extends ArchNode {
  layoutWidth: number;
  layoutHeight: number;
  layoutMeta: NodeCardLayoutMeta;
}

export interface RoutedEdgeGeometry {
  id: string;
  pathD: string;
  points: Array<{ x: number; y: number }>;
  labelText?: string;
  labelX: number;
  labelY: number;
  labelRect?: BoxRect;
}

/**
 * Wraps arbitrary component titles onto full readable lines without truncating words.
 */
export function wrapLabelWords(text: string, maxCharsPerLine: number): string[] {
  const clean = (text || "Component").trim().replace(/\s+/g, " ");
  if (!clean) return ["Component"];

  const words = clean.split(" ");
  const lines: string[] = [];
  let current = "";

  for (const word of words) {
    if (word.length > maxCharsPerLine) {
      if (current) {
        lines.push(current);
        current = "";
      }
      // Split unusually long unbroken identifiers cleanly instead of overflowing card
      for (let i = 0; i < word.length; i += maxCharsPerLine) {
        lines.push(word.slice(i, i + maxCharsPerLine));
      }
      continue;
    }

    const candidate = current ? `${current} ${word}` : word;
    if (candidate.length <= maxCharsPerLine) {
      current = candidate;
    } else {
      if (current) lines.push(current);
      current = word;
    }
  }

  if (current) lines.push(current);
  return lines;
}

function estimateChipWidth(label: string): number {
  return Math.max(42, Math.round(label.length * 6.3 + 16));
}

function packTechnologyRows(techs: string[], maxRowWidth: number): string[][] {
  if (techs.length === 0) return [];
  const rows: string[][] = [];
  let currentRow: string[] = [];
  let usedWidth = 0;
  const gap = 6;

  for (const tech of techs) {
    const cw = estimateChipWidth(tech);
    const nextWidth = currentRow.length === 0 ? cw : usedWidth + gap + cw;
    if (currentRow.length > 0 && nextWidth > maxRowWidth) {
      rows.push(currentRow);
      currentRow = [tech];
      usedWidth = cw;
    } else {
      currentRow.push(tech);
      usedWidth = nextWidth;
    }
  }
  if (currentRow.length > 0) rows.push(currentRow);
  return rows;
}

/**
 * Dynamically measures component card width & height from complete unwrapped title
 * text, category badge width, and full deduplicated technology badges.
 */
export function measureNodeCardSize(node: ArchNode): NodeCardLayoutMeta {
  const displayLabel = formatArchNodeLabel(node.data.label || node.id);
  const packagePath = (node.data.package_path || "").trim() || undefined;
  const technologies = dedupeDisplayTechnologies(node.data.technologies);
  const longestTechW =
    technologies.length > 0
      ? Math.max(...technologies.map((t) => estimateChipWidth(t)))
      : 0;

  const badgeText = (node.data.category || "module").toUpperCase();
  const badgeReserve = Math.max(54, Math.round(badgeText.length * 6.6 + 16));
  const titleLen = Math.max(displayLabel.length, packagePath ? packagePath.length + 4 : 0);

  let width = 276;
  if (titleLen > 30 || technologies.length >= 3) width = 312;
  if (titleLen > 48 || technologies.length >= 5) width = 336;
  width = Math.max(width, Math.min(370, longestTechW + 32));

  const titleAreaWidth = width - badgeReserve - 64; // icon box + gaps + horizontal padding
  const charsPerLine = Math.max(18, Math.floor(titleAreaWidth / 7.2));
  const titleLines = wrapLabelWords(displayLabel, charsPerLine);

  const innerChipWidth = width - 28;
  const techRows = packTechnologyRows(technologies, innerChipWidth);

  const pathHeight = packagePath ? 18 : 0;
  const titleHeight = Math.max(24, titleLines.length * 17);
  const techHeight = techRows.length > 0 ? techRows.length * 26 + 6 : 22;
  const height = Math.max(
    DEFAULT_NODE_HEIGHT,
    14 + titleHeight + pathHeight + 12 + techHeight + 12
  );

  return {
    width,
    height,
    displayLabel,
    packagePath,
    titleLines,
    technologies,
    techRows,
  };
}

/**
 * Computes deterministic, non-overlapping hierarchical coordinates using Dagre
 * with dynamically measured per-node dimensions.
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
    nodesep: direction === "TB" ? 64 : 54,
    ranksep: direction === "TB" ? 96 : 128,
    marginx: 24,
    marginy: 24,
  });

  const validIds = new Set<string>();
  const metaById = new Map<string, NodeCardLayoutMeta>();

  for (const node of nodes) {
    validIds.add(node.id);
    const meta = measureNodeCardSize(node);
    metaById.set(node.id, meta);
    g.setNode(node.id, {
      width: meta.width,
      height: meta.height,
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
    const meta = metaById.get(node.id) || measureNodeCardSize(node);
    const pos = g.node(node.id);
    const width = pos?.width ?? meta.width;
    const height = pos?.height ?? meta.height;
    const x = pos ? pos.x - width / 2 : node.position.x;
    const y = pos ? pos.y - height / 2 : node.position.y;
    return {
      ...node,
      layoutWidth: Math.round(width),
      layoutHeight: Math.round(height),
      layoutMeta: meta,
      position: {
        x: Math.round(x),
        y: Math.round(y),
      },
    };
  });

  return { nodes: layoutedNodes, edges: validEdges };
}

function rectsOverlap(a: BoxRect, b: BoxRect, margin: number = 0): boolean {
  return (
    a.x - margin < b.x + b.width &&
    a.x + a.width + margin > b.x &&
    a.y - margin < b.y + b.height &&
    a.y + a.height + margin > b.y
  );
}

function segmentIntersectsRect(
  p1: { x: number; y: number },
  p2: { x: number; y: number },
  rect: BoxRect,
  margin: number = 12
): boolean {
  const minX = Math.min(p1.x, p2.x);
  const maxX = Math.max(p1.x, p2.x);
  const minY = Math.min(p1.y, p2.y);
  const maxY = Math.max(p1.y, p2.y);

  return (
    maxX >= rect.x - margin &&
    minX <= rect.x + rect.width + margin &&
    maxY >= rect.y - margin &&
    minY <= rect.y + rect.height + margin
  );
}

function polylineHitsObstacles(
  points: Array<{ x: number; y: number }>,
  obstacles: BoxRect[],
  margin: number = 12
): BoxRect[] {
  const hit: BoxRect[] = [];
  for (const obs of obstacles) {
    for (let i = 0; i < points.length - 1; i++) {
      if (segmentIntersectsRect(points[i], points[i + 1], obs, margin)) {
        hit.push(obs);
        break;
      }
    }
  }
  return hit;
}

function polylineLength(points: Array<{ x: number; y: number }>): number {
  let len = 0;
  for (let i = 0; i < points.length - 1; i++) {
    len +=
      Math.abs(points[i + 1].x - points[i].x) +
      Math.abs(points[i + 1].y - points[i].y);
  }
  return len;
}

function pointsToRoundedSvgPath(
  rawPoints: Array<{ x: number; y: number }>,
  radius: number = 10
): string {
  // Collapse consecutive duplicate/collinear points cleanly
  const points: Array<{ x: number; y: number }> = [];
  for (const pt of rawPoints) {
    const prev = points[points.length - 1];
    if (!prev || Math.hypot(pt.x - prev.x, pt.y - prev.y) > 0.5) {
      points.push({ x: Math.round(pt.x * 10) / 10, y: Math.round(pt.y * 10) / 10 });
    }
  }
  if (points.length === 0) return "";
  if (points.length === 1) return `M ${points[0].x} ${points[0].y}`;
  if (points.length === 2) {
    return `M ${points[0].x} ${points[0].y} L ${points[1].x} ${points[1].y}`;
  }

  const parts: string[] = [`M ${points[0].x} ${points[0].y}`];
  for (let i = 1; i < points.length - 1; i++) {
    const prev = points[i - 1];
    const curr = points[i];
    const next = points[i + 1];

    const v1x = curr.x - prev.x;
    const v1y = curr.y - prev.y;
    const v2x = next.x - curr.x;
    const v2y = next.y - curr.y;

    const len1 = Math.hypot(v1x, v1y);
    const len2 = Math.hypot(v2x, v2y);
    if (len1 < 1 || len2 < 1) {
      parts.push(`L ${curr.x} ${curr.y}`);
      continue;
    }

    const r = Math.min(radius, len1 / 2, len2 / 2);
    const bx = curr.x - (v1x / len1) * r;
    const by = curr.y - (v1y / len1) * r;
    const ax = curr.x + (v2x / len2) * r;
    const ay = curr.y + (v2y / len2) * r;

    parts.push(`L ${bx.toFixed(1)} ${by.toFixed(1)}`);
    parts.push(`Q ${curr.x.toFixed(1)} ${curr.y.toFixed(1)} ${ax.toFixed(1)} ${ay.toFixed(1)}`);
  }

  const last = points[points.length - 1];
  parts.push(`L ${last.x} ${last.y}`);
  return parts.join(" ");
}

/**
 * Evaluates candidate points along a curve (or polyline sampler) and picks
 * the first point whose label box avoids overlapping node cards and placed labels.
 */
export function selectClearLabelPoint(
  sampleAt: (t: number) => { x: number; y: number } | null,
  labelText: string,
  nodeRects: BoxRect[],
  placedLabelRects: BoxRect[] = []
): { x: number; y: number; rect: BoxRect } | null {
  const pillW = Math.max(48, Math.round(Math.min(labelText.length, 32) * 6.4 + 16));
  const pillH = 22;
  const candidateTs = [0.5, 0.34, 0.66, 0.24, 0.76, 0.16, 0.84];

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

    const hitsNode = nodeRects.some((nr) => rectsOverlap(rect, nr, 8));
    if (!hitsNode) {
      if (!clearOfNodesFallback) clearOfNodesFallback = candidate;
      const hitsLabel = placedLabelRects.some((lr) => rectsOverlap(rect, lr, 6));
      if (!hitsLabel) {
        return candidate;
      }
    }
  }

  return clearOfNodesFallback || fallbackPoint;
}

function samplePolylinePoint(
  points: Array<{ x: number; y: number }>,
  t: number
): { x: number; y: number } | null {
  if (points.length === 0) return null;
  if (points.length === 1) return points[0];
  const segLens: number[] = [];
  let total = 0;
  for (let i = 0; i < points.length - 1; i++) {
    const d = Math.hypot(points[i + 1].x - points[i].x, points[i + 1].y - points[i].y);
    segLens.push(d);
    total += d;
  }
  if (total <= 0) return points[0];
  const target = Math.max(0, Math.min(total, total * t));
  let acc = 0;
  for (let i = 0; i < segLens.length; i++) {
    const d = segLens[i];
    if (acc + d >= target && d > 0) {
      const localT = (target - acc) / d;
      return {
        x: points[i].x + (points[i + 1].x - points[i].x) * localT,
        y: points[i].y + (points[i + 1].y - points[i].y) * localT,
      };
    }
    acc += d;
  }
  return points[points.length - 1];
}

/**
 * Computes obstacle-aware routed SVG paths and collision-free label positions
 * shared between the live React Flow canvas and PNG/SVG exports.
 */
export function routeArchitectureEdges(
  nodes: LayoutedArchNode[],
  edges: ArchEdge[],
  direction: LayoutDirection = "TB"
): Map<string, RoutedEdgeGeometry> {
  const routed = new Map<string, RoutedEdgeGeometry>();
  if (nodes.length === 0 || edges.length === 0) return routed;

  const rectById = new Map<string, BoxRect>();
  for (const n of nodes) {
    rectById.set(n.id, {
      x: n.position.x,
      y: n.position.y,
      width: n.layoutWidth || DEFAULT_NODE_WIDTH,
      height: n.layoutHeight || DEFAULT_NODE_HEIGHT,
    });
  }
  const allRects = Array.from(rectById.values());

  // Group outgoing/incoming counts for clean separated port offsets
  const outBySource = new Map<string, ArchEdge[]>();
  const inByTarget = new Map<string, ArchEdge[]>();
  for (const e of edges) {
    if (!rectById.has(e.source) || !rectById.has(e.target) || e.source === e.target) continue;
    const outArr = outBySource.get(e.source) || [];
    outArr.push(e);
    outBySource.set(e.source, outArr);

    const inArr = inByTarget.get(e.target) || [];
    inArr.push(e);
    inByTarget.set(e.target, inArr);
  }

  // Sort outgoing/incoming arrays spatially by target/source coordinate so ports never cross unnecessarily
  outBySource.forEach((arr) => {
    arr.sort((a, b) => {
      const ra = rectById.get(a.target)!;
      const rb = rectById.get(b.target)!;
      return direction === "TB"
        ? ra.x + ra.width / 2 - (rb.x + rb.width / 2)
        : ra.y + ra.height / 2 - (rb.y + rb.height / 2);
    });
  });
  inByTarget.forEach((arr) => {
    arr.sort((a, b) => {
      const ra = rectById.get(a.source)!;
      const rb = rectById.get(b.source)!;
      return direction === "TB"
        ? ra.x + ra.width / 2 - (rb.x + rb.width / 2)
        : ra.y + ra.height / 2 - (rb.y + rb.height / 2);
    });
  });

  const placedLabelRects: BoxRect[] = [];
  let corridorSlotCounter = 0;

  for (let edgeIdx = 0; edgeIdx < edges.length; edgeIdx++) {
    const edge = edges[edgeIdx];
    const src = rectById.get(edge.source);
    const dst = rectById.get(edge.target);
    if (!src || !dst || edge.source === edge.target) continue;

    const obstacles = allRects.filter((r) => r !== src && r !== dst);
    const outList = outBySource.get(edge.source) || [edge];
    const inList = inByTarget.get(edge.target) || [edge];
    const outIdx = Math.max(0, outList.findIndex((e) => e.id === edge.id));
    const inIdx = Math.max(0, inList.findIndex((e) => e.id === edge.id));

    const outSpread = (outIdx - (outList.length - 1) / 2) * 18;
    const inSpread = (inIdx - (inList.length - 1) / 2) * 18;

    let bestPoints: Array<{ x: number; y: number }>;

    if (direction === "TB") {
      const sx = src.x + src.width / 2 + outSpread;
      const sy = src.y + src.height;
      const tx = dst.x + dst.width / 2 + inSpread;
      const ty = dst.y;
      const laneOffset = ((outIdx % 3) - 1) * 10;

      // Backward/cyclic edge (target at or above source in vertical flow): route cleanly around side corridor
      if (ty <= sy + 6) {
        const leaveY = sy + 20 + (outIdx % 3) * 8;
        const arriveY = ty - 22 - (inIdx % 3) * 8;
        const rightCorridor = Math.max(...allRects.map((r) => r.x + r.width)) + 34 + (outIdx % 2) * 16;
        const leftCorridor = Math.min(...allRects.map((r) => r.x)) - 34 - (outIdx % 2) * 16;
        const centerSpan = Math.abs(src.x + src.width / 2 - (dst.x + dst.width / 2));

        // Pick closest unobstructed side bypass corridor (also checks inter-node gap for same-rank siblings)
        const cands: number[] = [];
        if (Math.abs(ty - sy) < Math.max(src.height, dst.height) + 40 && centerSpan >= 40) {
          cands.push((src.x + src.width / 2 + dst.x + dst.width / 2) / 2);
        }
        cands.push(rightCorridor, leftCorridor);

        let chosen: Array<{ x: number; y: number }> | null = null;
        let chosenCost = Infinity;
        for (const cX of cands) {
          const candidate = [
            { x: sx, y: sy },
            { x: sx, y: leaveY },
            { x: cX, y: leaveY },
            { x: cX, y: arriveY },
            { x: tx, y: arriveY },
            { x: tx, y: ty },
          ];
          if (polylineHitsObstacles(candidate, obstacles, 10).length === 0) {
            const cost = polylineLength(candidate);
            if (cost < chosenCost) {
              chosenCost = cost;
              chosen = candidate;
            }
          }
        }
        bestPoints = chosen || [
          { x: sx, y: sy },
          { x: sx, y: leaveY },
          { x: rightCorridor, y: leaveY },
          { x: rightCorridor, y: arriveY },
          { x: tx, y: arriveY },
          { x: tx, y: ty },
        ];
      } else {
        const midY = (sy + ty) / 2 + laneOffset;
        const directPoints =
          Math.abs(sx - tx) < 2 && ty > sy
            ? [
                { x: sx, y: sy },
                { x: tx, y: ty },
              ]
            : [
                { x: sx, y: sy },
                { x: sx, y: midY },
                { x: tx, y: midY },
                { x: tx, y: ty },
              ];

        const hits = polylineHitsObstacles(directPoints, obstacles, 12);
        if (hits.length === 0) {
          bestPoints = directPoints;
        } else {
          // Generate clear vertical bypass corridors around all obstacles and inter-node gaps
          const corridorCandidates = new Set<number>();
          const corridorShift = ((corridorSlotCounter++ % 3) - 1) * 10;
          for (const obs of obstacles) {
            corridorCandidates.add(obs.x - 24 + corridorShift);
            corridorCandidates.add(obs.x + obs.width + 24 + corridorShift);
          }
          const sortedObs = [...obstacles].sort((a, b) => a.x - b.x);
          for (let k = 0; k < sortedObs.length - 1; k++) {
            const leftEnd = sortedObs[k].x + sortedObs[k].width;
            const rightStart = sortedObs[k + 1].x;
            if (rightStart - leftEnd >= 28) {
              corridorCandidates.add((leftEnd + rightStart) / 2 + corridorShift);
            }
          }

          const leaveY = Math.min(ty - 24, sy + 22 + (outIdx % 3) * 8);
          const arriveY = Math.max(leaveY + 12, ty - 22 - (inIdx % 3) * 8);
          let chosen: Array<{ x: number; y: number }> | null = null;
          let chosenCost = Infinity;

          for (const cX of Array.from(corridorCandidates)) {
            const candidate = [
              { x: sx, y: sy },
              { x: sx, y: leaveY },
              { x: cX, y: leaveY },
              { x: cX, y: arriveY },
              { x: tx, y: arriveY },
              { x: tx, y: ty },
            ];
            if (polylineHitsObstacles(candidate, obstacles, 10).length === 0) {
              const cost = polylineLength(candidate);
              if (cost < chosenCost) {
                chosenCost = cost;
                chosen = candidate;
              }
            }
          }
          bestPoints = chosen || directPoints;
        }
      }
    } else {
      // Horizontal Left -> Right routing
      const sx = src.x + src.width;
      const sy = src.y + src.height / 2 + outSpread;
      const tx = dst.x;
      const ty = dst.y + dst.height / 2 + inSpread;
      const laneOffset = ((outIdx % 3) - 1) * 10;

      if (tx <= sx + 6) {
        const leaveX = sx + 22 + (outIdx % 3) * 8;
        const arriveX = tx - 22 - (inIdx % 3) * 8;
        const bottomCorridor = Math.max(...allRects.map((r) => r.y + r.height)) + 34 + (outIdx % 2) * 16;
        const topCorridor = Math.min(...allRects.map((r) => r.y)) - 34 - (outIdx % 2) * 16;
        bestPoints = [
          { x: sx, y: sy },
          { x: leaveX, y: sy },
          { x: leaveX, y: Math.abs(sy - topCorridor) < Math.abs(sy - bottomCorridor) ? topCorridor : bottomCorridor },
          { x: arriveX, y: Math.abs(sy - topCorridor) < Math.abs(sy - bottomCorridor) ? topCorridor : bottomCorridor },
          { x: arriveX, y: ty },
          { x: tx, y: ty },
        ];
      } else {
        const midX = (sx + tx) / 2 + laneOffset;
        const directPoints =
          Math.abs(sy - ty) < 2 && tx > sx
            ? [
                { x: sx, y: sy },
                { x: tx, y: ty },
              ]
            : [
                { x: sx, y: sy },
                { x: midX, y: sy },
                { x: midX, y: ty },
                { x: tx, y: ty },
              ];

        const hits = polylineHitsObstacles(directPoints, obstacles, 12);
        if (hits.length === 0) {
          bestPoints = directPoints;
        } else {
          const corridorCandidates = new Set<number>();
          const corridorShift = ((corridorSlotCounter++ % 3) - 1) * 10;
          for (const obs of obstacles) {
            corridorCandidates.add(obs.y - 24 + corridorShift);
            corridorCandidates.add(obs.y + obs.height + 24 + corridorShift);
          }
          const sortedObs = [...obstacles].sort((a, b) => a.y - b.y);
          for (let k = 0; k < sortedObs.length - 1; k++) {
            const topEnd = sortedObs[k].y + sortedObs[k].height;
            const bottomStart = sortedObs[k + 1].y;
            if (bottomStart - topEnd >= 28) {
              corridorCandidates.add((topEnd + bottomStart) / 2 + corridorShift);
            }
          }

          const leaveX = Math.min(tx - 24, sx + 22 + (outIdx % 3) * 8);
          const arriveX = Math.max(leaveX + 12, tx - 22 - (inIdx % 3) * 8);
          let chosen: Array<{ x: number; y: number }> | null = null;
          let chosenCost = Infinity;

          for (const cY of Array.from(corridorCandidates)) {
            const candidate = [
              { x: sx, y: sy },
              { x: leaveX, y: sy },
              { x: leaveX, y: cY },
              { x: arriveX, y: cY },
              { x: arriveX, y: ty },
              { x: tx, y: ty },
            ];
            if (polylineHitsObstacles(candidate, obstacles, 10).length === 0) {
              const cost = polylineLength(candidate);
              if (cost < chosenCost) {
                chosenCost = cost;
                chosen = candidate;
              }
            }
          }
          bestPoints = chosen || directPoints;
        }
      }
    }

    const rawLabel = (edge.label || "").trim();
    let labelX = bestPoints[Math.floor(bestPoints.length / 2)].x;
    let labelY = bestPoints[Math.floor(bestPoints.length / 2)].y;
    let labelRect: BoxRect | undefined;

    if (rawLabel) {
      const clear = selectClearLabelPoint(
        (t) => samplePolylinePoint(bestPoints, t),
        rawLabel,
        allRects,
        placedLabelRects
      );
      if (clear) {
        labelX = clear.x;
        labelY = clear.y;
        labelRect = clear.rect;
        placedLabelRects.push(clear.rect);
      }
    }

    routed.set(edge.id, {
      id: edge.id,
      pathD: pointsToRoundedSvgPath(bestPoints, 10),
      points: bestPoints,
      labelText: rawLabel || undefined,
      labelX: Math.round(labelX * 10) / 10,
      labelY: Math.round(labelY * 10) / 10,
      labelRect,
    });
  }

  return routed;
}
