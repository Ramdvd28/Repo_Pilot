import { toPng } from "html-to-image";
import { getViewportForBounds, type Node, type Rect } from "@xyflow/react";
import type { ArchEdge } from "../types/repo";
import {
  DEFAULT_NODE_HEIGHT,
  DEFAULT_NODE_WIDTH,
  selectClearLabelPoint,
  type BoxRect,
} from "./architectureLayout";

export type ExportFormat = "png" | "svg";

export interface ExportViewportBox {
  width: number;
  height: number;
  x: number;
  y: number;
  zoom: number;
  bounds: Rect;
}

export interface RenderedEdgeGeometry {
  id: string;
  source: string;
  target: string;
  label?: string;
  relationshipType?: string;
  pathD?: string;
  labelX?: number;
  labelY?: number;
}

const SVG_CATEGORY_PALETTE: Record<
  string,
  { border: string; badgeBg: string; badgeText: string; badgeBorder: string; accent: string }
> = {
  core: {
    border: "#06b6d4",
    badgeBg: "#083344",
    badgeText: "#67e8f9",
    badgeBorder: "#0891b2",
    accent: "#22d3ee",
  },
  frontend: {
    border: "#0284c7",
    badgeBg: "#0c4a6e",
    badgeText: "#7dd3fc",
    badgeBorder: "#0369a1",
    accent: "#38bdf8",
  },
  backend: {
    border: "#4f46e5",
    badgeBg: "#1e1b4b",
    badgeText: "#a5b4fc",
    badgeBorder: "#4338ca",
    accent: "#818cf8",
  },
  database: {
    border: "#059669",
    badgeBg: "#064e3b",
    badgeText: "#6ee7b7",
    badgeBorder: "#047857",
    accent: "#34d399",
  },
  ai: {
    border: "#7c3aed",
    badgeBg: "#2e1065",
    badgeText: "#c4b5fd",
    badgeBorder: "#6d28d9",
    accent: "#a78bfa",
  },
  external: {
    border: "#d97706",
    badgeBg: "#451a03",
    badgeText: "#fcd34d",
    badgeBorder: "#b45309",
    accent: "#fbbf24",
  },
  module: {
    border: "#475569",
    badgeBg: "#1e293b",
    badgeText: "#cbd5e1",
    badgeBorder: "#475569",
    accent: "#94a3b8",
  },
};

export function sanitizeExportFilename(
  repoName: string,
  format: ExportFormat
): string {
  const clean = (repoName || "repository")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return `${clean || "repository"}-architecture.${format}`;
}

export function resolveExportNodeRect(node: Node): {
  x: number;
  y: number;
  width: number;
  height: number;
} {
  const anyNode = node as Node & {
    layoutWidth?: number;
    layoutHeight?: number;
    initialWidth?: number;
    initialHeight?: number;
    data?: { archNode?: { data?: { technologies?: string[]; label?: string } } };
  };

  const techs = anyNode.data?.archNode?.data?.technologies || [];
  const label = anyNode.data?.archNode?.data?.label || "";
  const estimatedHeight =
    techs.length > 0 ? (label.length > 26 ? 132 : 124) : DEFAULT_NODE_HEIGHT;

  const width =
    (typeof node.measured?.width === "number" && node.measured.width > 0
      ? node.measured.width
      : undefined) ??
    (typeof node.width === "number" && node.width > 0 ? node.width : undefined) ??
    (typeof anyNode.initialWidth === "number" && anyNode.initialWidth > 0
      ? anyNode.initialWidth
      : undefined) ??
    (typeof anyNode.layoutWidth === "number" && anyNode.layoutWidth > 0
      ? anyNode.layoutWidth
      : undefined) ??
    DEFAULT_NODE_WIDTH;

  const height =
    (typeof node.measured?.height === "number" && node.measured.height > 0
      ? node.measured.height
      : undefined) ??
    (typeof node.height === "number" && node.height > 0 ? node.height : undefined) ??
    (typeof anyNode.initialHeight === "number" && anyNode.initialHeight > 0
      ? anyNode.initialHeight
      : undefined) ??
    (typeof anyNode.layoutHeight === "number" && anyNode.layoutHeight > 0
      ? anyNode.layoutHeight
      : undefined) ??
    estimatedHeight;

  return {
    x: Number.isFinite(node.position?.x) ? node.position.x : 0,
    y: Number.isFinite(node.position?.y) ? node.position.y : 0,
    width,
    height,
  };
}

export function computeGraphBoundsFromNodes(nodes: Node[]): Rect | null {
  if (!nodes || nodes.length === 0) return null;

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;

  for (const node of nodes) {
    const r = resolveExportNodeRect(node);
    minX = Math.min(minX, r.x);
    minY = Math.min(minY, r.y);
    maxX = Math.max(maxX, r.x + r.width);
    maxY = Math.max(maxY, r.y + r.height);
  }

  return {
    x: minX,
    y: minY,
    width: Math.max(1, maxX - minX),
    height: Math.max(1, maxY - minY),
  };
}

export function computeExportViewportBox(nodes: Node[]): ExportViewportBox | null {
  const bounds = computeGraphBoundsFromNodes(nodes);
  if (!bounds) return null;

  const padding = 80;
  const width = Math.max(880, Math.ceil(bounds.width + padding * 2));
  const height = Math.max(540, Math.ceil(bounds.height + padding * 2));
  const viewport = getViewportForBounds(
    bounds,
    width,
    height,
    0.2,
    1.15,
    "76px"
  );

  return {
    width,
    height,
    x: viewport.x,
    y: viewport.y,
    zoom: viewport.zoom,
    bounds,
  };
}

function escapeXml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");
}

function wrapCardLabel(label: string, maxCharsPerLine: number = 20): string[] {
  const trimmed = (label || "Component").trim();
  if (trimmed.length <= maxCharsPerLine) return [trimmed];

  const words = trimmed.split(/\s+/);
  const lines: string[] = [];
  let current = "";

  for (const word of words) {
    const next = current ? `${current} ${word}` : word;
    if (next.length <= maxCharsPerLine) {
      current = next;
    } else if (!current) {
      lines.push(`${word.slice(0, maxCharsPerLine - 1)}…`);
      current = "";
    } else {
      lines.push(current);
      current = word;
    }
    if (lines.length === 2) break;
  }

  if (current && lines.length < 2) {
    lines.push(
      current.length > maxCharsPerLine
        ? `${current.slice(0, maxCharsPerLine - 1)}…`
        : current
    );
  } else if (lines.length === 2 && lines.join(" ").length < trimmed.length) {
    if (!lines[1].endsWith("…")) {
      lines[1] =
        lines[1].length >= maxCharsPerLine
          ? `${lines[1].slice(0, maxCharsPerLine - 1)}…`
          : `${lines[1]}…`;
    }
  }

  return lines;
}

function buildFallbackEdgeGeometry(
  sourceRect: { x: number; y: number; width: number; height: number },
  targetRect: { x: number; y: number; width: number; height: number }
): { pathD: string; labelX: number; labelY: number } {
  const sx = sourceRect.x + sourceRect.width / 2;
  const sy = sourceRect.y + sourceRect.height;
  const tx = targetRect.x + targetRect.width / 2;
  const ty = targetRect.y;

  // Use smooth cubic bezier matching React Flow default curve
  const cy1 = sy + Math.max(32, Math.abs(ty - sy) * 0.45);
  const cy2 = ty - Math.max(32, Math.abs(ty - sy) * 0.45);
  const pathD = `M ${sx} ${sy} C ${sx} ${cy1}, ${tx} ${cy2}, ${tx} ${ty}`;
  return {
    pathD,
    labelX: (sx + tx) / 2,
    labelY: (sy + ty) / 2,
  };
}

export interface DomEdgeSample {
  pathD?: string;
  sampleAt?: (t: number) => { x: number; y: number } | null;
}

function collectDomEdgeGeometries(
  containerElement: HTMLElement | null,
  edges: ArchEdge[]
): Map<string, DomEdgeSample> {
  const result = new Map<string, DomEdgeSample>();
  if (!containerElement) return result;

  for (const edge of edges) {
    const escapedId = edge.id.replace(/["\\]/g, "\\$&");
    const edgeEl = containerElement.querySelector(
      `.react-flow__edge[data-id="${escapedId}"]`
    );
    const pathEl = edgeEl?.querySelector(
      "path.react-flow__edge-path"
    ) as SVGPathElement | null;
    const pathD = pathEl?.getAttribute("d") || undefined;

    if (pathD) {
      result.set(edge.id, {
        pathD,
        sampleAt:
          pathEl && typeof pathEl.getTotalLength === "function"
            ? (t: number) => {
                try {
                  const len = pathEl.getTotalLength();
                  if (!Number.isFinite(len) || len <= 0) return null;
                  const pt = pathEl.getPointAtLength(len * t);
                  return { x: pt.x, y: pt.y };
                } catch {
                  return null;
                }
              }
            : undefined,
      });
    }
  }

  return result;
}

function sampleCubicBezierPoint(
  sx: number,
  sy: number,
  cx1: number,
  cy1: number,
  cx2: number,
  cy2: number,
  tx: number,
  ty: number,
  t: number
): { x: number; y: number } {
  const mt = 1 - t;
  const x =
    mt * mt * mt * sx +
    3 * mt * mt * t * cx1 +
    3 * mt * t * t * cx2 +
    t * t * t * tx;
  const y =
    mt * mt * mt * sy +
    3 * mt * mt * t * cy1 +
    3 * mt * t * t * cy2 +
    t * t * t * ty;
  return { x, y };
}

/**
 * Generates a compact, self-contained pure-vector SVG diagram containing all
 * graph nodes, directional edge curves, arrowheads, and labels without clipping.
 */
export function buildArchitectureSvg({
  nodes,
  edges,
  repoName,
  domEdges,
}: {
  nodes: Node[];
  edges: ArchEdge[];
  repoName: string;
  domEdges?: Map<string, DomEdgeSample>;
}): string {
  const bounds = computeGraphBoundsFromNodes(nodes);
  if (!bounds) {
    throw new Error("Cannot export an empty architecture diagram.");
  }

  const padding = 80;
  const rectById = new Map<string, BoxRect>();
  const allNodeRects: BoxRect[] = [];
  for (const n of nodes) {
    const r = resolveExportNodeRect(n);
    rectById.set(n.id, r);
    allNodeRects.push(r);
  }

  const width = Math.max(880, Math.ceil(bounds.width + padding * 2));
  const height = Math.max(540, Math.ceil(bounds.height + padding * 2));

  const extraX = Math.max(0, (width - (bounds.width + padding * 2)) / 2);
  const extraY = Math.max(0, (height - (bounds.height + padding * 2)) / 2);
  const offsetX = Math.round(padding + extraX - bounds.x);
  const offsetY = Math.round(padding + extraY - bounds.y);

  const edgeSvgParts: string[] = [];
  const labelSvgParts: string[] = [];
  const placedLabelRects: BoxRect[] = [];

  for (const edge of edges) {
    const src = rectById.get(edge.source);
    const dst = rectById.get(edge.target);
    if (!src || !dst) continue;

    const geom = domEdges?.get(edge.id);
    const fallback = buildFallbackEdgeGeometry(src, dst);
    const pathD = geom?.pathD || fallback.pathD;
    const isInferred = edge.relationship_type === "inferred";
    const stroke = "#64748b";

    edgeSvgParts.push(
      `<path d="${escapeXml(pathD)}" fill="none" stroke="${stroke}" stroke-width="1.75"${
        isInferred ? ' stroke-dasharray="5 4"' : ""
      } marker-end="url(#arch-arrow)" />`
    );

    const rawLabel = (edge.label || "").trim();
    if (rawLabel) {
      const displayLabel =
        rawLabel.length > 28 ? `${rawLabel.slice(0, 26)}…` : rawLabel;
      const sx = src.x + src.width / 2;
      const sy = src.y + src.height;
      const tx = dst.x + dst.width / 2;
      const ty = dst.y;
      const cy1 = sy + Math.max(32, Math.abs(ty - sy) * 0.45);
      const cy2 = ty - Math.max(32, Math.abs(ty - sy) * 0.45);

      const sampler =
        geom?.sampleAt ||
        ((t: number) => sampleCubicBezierPoint(sx, sy, sx, cy1, tx, cy2, tx, ty, t));

      const clear = selectClearLabelPoint(
        sampler,
        displayLabel,
        allNodeRects,
        placedLabelRects
      );
      const lx = clear?.x ?? fallback.labelX;
      const ly = clear?.y ?? fallback.labelY;
      if (clear?.rect) placedLabelRects.push(clear.rect);

      const pillW = Math.max(48, Math.round(displayLabel.length * 6.2 + 16));
      const pillH = 20;
      labelSvgParts.push(
        `<g transform="translate(${lx.toFixed(1)}, ${ly.toFixed(1)})">` +
          `<rect x="${(-pillW / 2).toFixed(1)}" y="${(-pillH / 2).toFixed(
            1
          )}" width="${pillW}" height="${pillH}" rx="4" fill="#020617" fill-opacity="0.92" stroke="#1e293b" stroke-width="1" />` +
          `<text x="0" y="3.5" text-anchor="middle" fill="#cbd5e1" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10">${escapeXml(
            displayLabel
          )}</text>` +
          `</g>`
      );
    }
  }

  const nodeSvgParts: string[] = [];
  for (const node of nodes) {
    const r = rectById.get(node.id)!;
    const archData = (
      node.data as {
        archNode?: {
          data?: {
            label?: string;
            category?: string;
            technologies?: string[];
            files?: string[];
          };
        };
      }
    )?.archNode?.data;

    const category = (archData?.category || "module").toLowerCase();
    const palette = SVG_CATEGORY_PALETTE[category] || SVG_CATEGORY_PALETTE.module;
    const label = archData?.label || node.id;
    const techs = archData?.technologies || [];
    const fileCount = (archData?.files || []).length;
    const titleLines = wrapCardLabel(label);

    const catText = category.toUpperCase();
    const badgeW = Math.max(46, Math.round(catText.length * 6.4 + 14));
    const badgeX = r.width - badgeW - 12;

    const titleMarkup = titleLines
      .map(
        (line, idx) =>
          `<text x="14" y="${28 + idx * 15}" fill="#f8fafc" font-family="Inter, system-ui, -apple-system, sans-serif" font-size="12.5" font-weight="700">${escapeXml(
            line
          )}</text>`
      )
      .join("");

    const chipParts: string[] = [];
    let chipX = 14;
    const chipY = r.height - 32;
    const maxChipRight = r.width - 14;

    if (techs.length > 0) {
      for (let i = 0; i < Math.min(3, techs.length); i++) {
        const rawTech = techs[i];
        const shortTech =
          rawTech.length > 14 ? `${rawTech.slice(0, 12)}…` : rawTech;
        const cw = Math.round(shortTech.length * 6.1 + 12);
        if (chipX + cw > maxChipRight - (techs.length > 3 ? 28 : 0)) break;
        chipParts.push(
          `<rect x="${chipX}" y="${chipY}" width="${cw}" height="20" rx="5" fill="#1e293b" stroke="#334155" stroke-width="1" />` +
            `<text x="${chipX + 6}" y="${chipY + 13.5}" fill="#cbd5e1" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="9.5">${escapeXml(
              shortTech
            )}</text>`
        );
        chipX += cw + 5;
      }
      if (techs.length > 3 && chipX + 26 <= maxChipRight) {
        chipParts.push(
          `<rect x="${chipX}" y="${chipY}" width="26" height="20" rx="5" fill="#1e293b" stroke="#334155" stroke-width="1" />` +
            `<text x="${chipX + 13}" y="${chipY + 13.5}" text-anchor="middle" fill="#67e8f9" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="9.5">+${
              techs.length - 3
            }</text>`
        );
      }
    } else {
      const fallbackText =
        fileCount > 0 ? `${fileCount} source file${fileCount === 1 ? "" : "s"}` : "Detected node";
      chipParts.push(
        `<text x="14" y="${r.height - 16}" fill="#64748b" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10">${escapeXml(
          fallbackText
        )}</text>`
      );
    }

    nodeSvgParts.push(
      `<g transform="translate(${Math.round(r.x)}, ${Math.round(r.y)})">` +
        `<rect width="${Math.round(r.width)}" height="${Math.round(
          r.height
        )}" rx="12" fill="#0f172a" stroke="${palette.border}" stroke-opacity="0.7" stroke-width="1.5" />` +
        `<rect x="${badgeX}" y="12" width="${badgeW}" height="18" rx="4" fill="${palette.badgeBg}" stroke="${palette.badgeBorder}" stroke-width="1" />` +
        `<text x="${badgeX + badgeW / 2}" y="24.5" text-anchor="middle" fill="${
          palette.badgeText
        }" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="9" font-weight="600">${escapeXml(
          catText
        )}</text>` +
        titleMarkup +
        chipParts.join("") +
        `</g>`
    );
  }

  return (
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">` +
    `<defs>` +
    `<marker id="arch-arrow" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">` +
    `<path d="M 0 1.5 L 9 5 L 0 8.5 z" fill="#64748b" />` +
    `</marker>` +
    `</defs>` +
    `<rect width="${width}" height="${height}" fill="#030712" />` +
    `<text x="20" y="24" fill="#64748b" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="11">${escapeXml(
      `${repoName || "Repository"} — Architecture Diagram`
    )}</text>` +
    `<g transform="translate(${offsetX}, ${offsetY})">` +
    edgeSvgParts.join("") +
    nodeSvgParts.join("") +
    labelSvgParts.join("") +
    `</g>` +
    `</svg>`
  );
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.setAttribute("download", filename);
  link.setAttribute("href", objectUrl);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
}

function dataUrlToBlob(dataUrl: string): Blob {
  const parts = dataUrl.split(",");
  const mimeMatch = parts[0].match(/:(.*?);/);
  const mime = mimeMatch ? mimeMatch[1] : "image/png";
  const byteString = atob(parts[1] || "");
  const buf = new Uint8Array(byteString.length);
  for (let i = 0; i < byteString.length; i++) {
    buf[i] = byteString.charCodeAt(i);
  }
  return new Blob([buf], { type: mime });
}

export async function exportFlowDiagram({
  containerElement,
  nodes,
  edges,
  repoName,
  format,
}: {
  containerElement: HTMLElement | null;
  nodes: Node[];
  edges: ArchEdge[];
  repoName: string;
  format: ExportFormat;
}): Promise<string> {
  if (!containerElement) {
    throw new Error("Visual Graph container is not ready for export.");
  }

  const filename = sanitizeExportFilename(repoName, format);

  if (format === "svg") {
    const domEdges = collectDomEdgeGeometries(containerElement, edges);
    const svgContent = buildArchitectureSvg({
      nodes,
      edges,
      repoName,
      domEdges,
    });
    const blob = new Blob([svgContent], {
      type: "image/svg+xml;charset=utf-8",
    });
    triggerBlobDownload(blob, filename);
    return filename;
  }

  const viewportElement = containerElement.querySelector(
    ".react-flow__viewport"
  ) as HTMLElement | null;

  if (!viewportElement) {
    throw new Error("React Flow viewport element could not be located.");
  }

  const box = computeExportViewportBox(nodes);
  if (!box) {
    throw new Error("Cannot export an empty architecture diagram.");
  }

  const pixelRatio = box.width > 2400 || box.height > 1800 ? 1.5 : 2;
  const dataUrl = await toPng(viewportElement, {
    backgroundColor: "#030712",
    width: box.width,
    height: box.height,
    pixelRatio,
    style: {
      width: `${box.width}px`,
      height: `${box.height}px`,
      transform: `translate(${box.x}px, ${box.y}px) scale(${box.zoom})`,
      transformOrigin: "0 0",
    },
  });

  triggerBlobDownload(dataUrlToBlob(dataUrl), filename);
  return filename;
}
