import { getViewportForBounds, type Node, type Rect } from "@xyflow/react";
import type { ArchEdge, ArchNode } from "../types/repo";
import {
  DEFAULT_NODE_HEIGHT,
  DEFAULT_NODE_WIDTH,
  measureNodeCardSize,
  routeArchitectureEdges,
  type BoxRect,
  type LayoutDirection,
  type LayoutedArchNode,
  type RoutedEdgeGeometry,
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

const SVG_CATEGORY_PALETTE: Record<
  string,
  { border: string; badgeBg: string; badgeText: string; badgeBorder: string }
> = {
  core: {
    border: "#06b6d4",
    badgeBg: "#083344",
    badgeText: "#67e8f9",
    badgeBorder: "#0891b2",
  },
  frontend: {
    border: "#0284c7",
    badgeBg: "#0c4a6e",
    badgeText: "#7dd3fc",
    badgeBorder: "#0369a1",
  },
  backend: {
    border: "#4f46e5",
    badgeBg: "#1e1b4b",
    badgeText: "#a5b4fc",
    badgeBorder: "#4338ca",
  },
  database: {
    border: "#059669",
    badgeBg: "#064e3b",
    badgeText: "#6ee7b7",
    badgeBorder: "#047857",
  },
  ai: {
    border: "#7c3aed",
    badgeBg: "#2e1065",
    badgeText: "#c4b5fd",
    badgeBorder: "#6d28d9",
  },
  external: {
    border: "#d97706",
    badgeBg: "#451a03",
    badgeText: "#fcd34d",
    badgeBorder: "#b45309",
  },
  package: {
    border: "#14b8a6",
    badgeBg: "#042f2e",
    badgeText: "#5eead4",
    badgeBorder: "#0f766e",
  },
  module: {
    border: "#475569",
    badgeBg: "#1e293b",
    badgeText: "#cbd5e1",
    badgeBorder: "#475569",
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

export function resolveExportNodeRect(node: Node): BoxRect {
  const anyNode = node as Node & {
    layoutWidth?: number;
    layoutHeight?: number;
    initialWidth?: number;
    initialHeight?: number;
    data?: { archNode?: ArchNode };
  };

  const archNode = anyNode.data?.archNode;
  const dynamicMeta = archNode ? measureNodeCardSize(archNode) : null;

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
    dynamicMeta?.width ??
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
    dynamicMeta?.height ??
    DEFAULT_NODE_HEIGHT;

  return {
    x: Number.isFinite(node.position?.x) ? node.position.x : 0,
    y: Number.isFinite(node.position?.y) ? node.position.y : 0,
    width,
    height,
  };
}

export function computeGraphBoundsFromNodes(
  nodes: Node[],
  routes?: RoutedEdgeGeometry[]
): Rect | null {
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

  if (routes) {
    for (const route of routes) {
      for (const pt of route.points) {
        minX = Math.min(minX, pt.x - 16);
        minY = Math.min(minY, pt.y - 16);
        maxX = Math.max(maxX, pt.x + 16);
        maxY = Math.max(maxY, pt.y + 16);
      }
      if (route.labelRect) {
        minX = Math.min(minX, route.labelRect.x);
        minY = Math.min(minY, route.labelRect.y);
        maxX = Math.max(maxX, route.labelRect.x + route.labelRect.width);
        maxY = Math.max(maxY, route.labelRect.y + route.labelRect.height);
      }
    }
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

  const padding = 72;
  const width = Math.max(880, Math.ceil(bounds.width + padding * 2));
  const height = Math.max(540, Math.ceil(bounds.height + padding * 2));
  const viewport = getViewportForBounds(
    bounds,
    width,
    height,
    0.2,
    1.15,
    "68px"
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

function toLayoutedArchNodes(nodes: Node[]): LayoutedArchNode[] {
  return nodes.map((n) => {
    const anyNode = n as Node & {
      layoutWidth?: number;
      layoutHeight?: number;
      data?: { archNode?: ArchNode };
    };
    const r = resolveExportNodeRect(n);
    const archNode: ArchNode = anyNode.data?.archNode || {
      id: n.id,
      type: n.type || "customNode",
      position: { x: r.x, y: r.y },
      data: {
        label: n.id,
        category: "module",
        description: "",
        technologies: [],
        files: [],
      },
    };
    const meta = measureNodeCardSize(archNode);
    return {
      ...archNode,
      position: { x: r.x, y: r.y },
      layoutWidth: r.width,
      layoutHeight: r.height,
      layoutMeta: meta,
    };
  });
}

export interface RenderedDiagramDocument {
  svg: string;
  width: number;
  height: number;
}

/**
 * Generates a compact, self-contained pure-vector SVG diagram representing the
 * complete unselected architecture graph with obstacle-aware connection routes,
 * opaque readable edge labels, and unwrapped complete component/tech labels.
 * Used as the single shared representation for both SVG and PNG exports.
 */
export function buildArchitectureSvg({
  nodes,
  edges,
  repoName,
  direction = "TB",
  routedEdges,
}: {
  nodes: Node[];
  edges: ArchEdge[];
  repoName: string;
  direction?: LayoutDirection;
  routedEdges?: Map<string, RoutedEdgeGeometry>;
}): RenderedDiagramDocument {
  if (!nodes || nodes.length === 0) {
    throw new Error("Cannot export an empty architecture diagram.");
  }

  const layoutedNodes = toLayoutedArchNodes(nodes);
  const routes =
    routedEdges || routeArchitectureEdges(layoutedNodes, edges, direction);

  const bounds = computeGraphBoundsFromNodes(nodes, Array.from(routes.values()));
  if (!bounds) {
    throw new Error("Cannot export an empty architecture diagram.");
  }

  const paddingX = 68;
  const paddingTop = 76;
  const paddingBottom = 64;
  const width = Math.max(880, Math.ceil(bounds.width + paddingX * 2));
  const height = Math.max(540, Math.ceil(bounds.height + paddingTop + paddingBottom));

  const extraX = Math.max(0, (width - (bounds.width + paddingX * 2)) / 2);
  const extraY = Math.max(0, (height - (bounds.height + paddingTop + paddingBottom)) / 2);
  const offsetX = Math.round(paddingX + extraX - bounds.x);
  const offsetY = Math.round(paddingTop + extraY - bounds.y);

  const edgeSvgParts: string[] = [];
  const labelSvgParts: string[] = [];

  for (const edge of edges) {
    const route = routes.get(edge.id);
    if (!route || !route.pathD) continue;
    const relType = edge.relationship_type || "verified";
    const dashAttr =
      relType === "type_only"
        ? ' stroke-dasharray="3 4"'
        : relType === "configuration"
          ? ' stroke-dasharray="8 4 2 4"'
          : relType === "development"
            ? ' stroke-dasharray="4 4"'
            : relType === "inferred"
              ? ' stroke-dasharray="6 4"'
              : "";
    const edgeColor =
      relType === "type_only"
        ? "#38bdf8"
        : relType === "configuration"
          ? "#a78bfa"
          : relType === "development"
            ? "#64748b"
            : "#94a3b8";

    edgeSvgParts.push(
      `<path d="${escapeXml(
        route.pathD
      )}" fill="none" stroke="${edgeColor}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"${dashAttr} marker-end="url(#arch-arrow)" />`
    );

    if (route.labelText) {
      const displayLabel = route.labelText;
      const pillW = Math.max(52, Math.round(displayLabel.length * 6.3 + 18));
      const pillH = 22;
      labelSvgParts.push(
        `<g transform="translate(${route.labelX.toFixed(1)}, ${route.labelY.toFixed(1)})">` +
          `<rect x="${(-pillW / 2).toFixed(1)}" y="${(-pillH / 2).toFixed(
            1
          )}" width="${pillW}" height="${pillH}" rx="5" fill="#020617" fill-opacity="1" stroke="#334155" stroke-width="1.1" />` +
          `<text x="0" y="3.5" text-anchor="middle" fill="#e2e8f0" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10.5" font-weight="500">${escapeXml(
            displayLabel
          )}</text>` +
          `</g>`
      );
    }
  }

  const nodeSvgParts: string[] = [];
  for (const node of layoutedNodes) {
    const r = {
      x: node.position.x,
      y: node.position.y,
      width: node.layoutWidth,
      height: node.layoutHeight,
    };
    const meta = node.layoutMeta;
    const category = (node.data.category || "module").toLowerCase();
    const palette = SVG_CATEGORY_PALETTE[category] || SVG_CATEGORY_PALETTE.module;
    const fileCount = (node.data.files || []).length;

    const catText = category.toUpperCase();
    const badgeW = Math.max(50, Math.round(catText.length * 6.6 + 16));
    const badgeX = r.width - badgeW - 12;

    const titleMarkup = meta.titleLines
      .map(
        (line, idx) =>
          `<text x="14" y="${27 + idx * 17}" fill="#f8fafc" font-family="Inter, system-ui, -apple-system, sans-serif" font-size="12.5" font-weight="700">${escapeXml(
            line
          )}</text>`
      )
      .join("");

    const pathMarkup = meta.packagePath
      ? `<text x="14" y="${Math.round(28 + meta.titleLines.length * 17)}" fill="#94a3b8" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10">${escapeXml(
          meta.packagePath
        )}</text>`
      : "";

    const chipParts: string[] = [];
    const techStartY = Math.round(
      14 + Math.max(24, meta.titleLines.length * 17) + (meta.packagePath ? 18 : 0) + 12
    );

    if (meta.techRows.length > 0) {
      meta.techRows.forEach((row, rowIdx) => {
        let chipX = 14;
        const chipY = techStartY + rowIdx * 26;
        for (const tech of row) {
          const cw = Math.max(42, Math.round(tech.length * 6.3 + 16));
          chipParts.push(
            `<rect x="${chipX}" y="${chipY}" width="${cw}" height="20" rx="5" fill="#1e293b" stroke="#334155" stroke-width="1" />` +
              `<text x="${chipX + 8}" y="${chipY + 13.5}" fill="#e2e8f0" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10">${escapeXml(
                tech
              )}</text>`
          );
          chipX += cw + 6;
        }
      });
    } else {
      const fallbackText =
        fileCount > 0
          ? `${fileCount} source file${fileCount === 1 ? "" : "s"}`
          : "Detected node";
      chipParts.push(
        `<text x="14" y="${r.height - 16}" fill="#94a3b8" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="10">${escapeXml(
          fallbackText
        )}</text>`
      );
    }

    nodeSvgParts.push(
      `<g transform="translate(${Math.round(r.x)}, ${Math.round(r.y)})">` +
        `<rect width="${Math.round(r.width)}" height="${Math.round(
          r.height
        )}" rx="12" fill="#0f172a" stroke="${palette.border}" stroke-opacity="0.85" stroke-width="1.6" />` +
        `<rect x="${badgeX}" y="12" width="${badgeW}" height="18" rx="4" fill="${palette.badgeBg}" stroke="${palette.badgeBorder}" stroke-width="1" />` +
        `<text x="${badgeX + badgeW / 2}" y="24.5" text-anchor="middle" fill="${
          palette.badgeText
        }" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="9" font-weight="600">${escapeXml(
          catText
        )}</text>` +
        titleMarkup +
        pathMarkup +
        chipParts.join("") +
        `</g>`
    );
  }

  const svg =
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">` +
    `<defs>` +
    `<marker id="arch-arrow" viewBox="0 0 12 12" refX="10" refY="6" markerWidth="8" markerHeight="8" orient="auto">` +
    `<path d="M 1 1.5 L 11 6 L 1 10.5 z" fill="#cbd5e1" />` +
    `</marker>` +
    `</defs>` +
    `<rect width="${width}" height="${height}" fill="#030712" />` +
    `<text x="24" y="28" fill="#94a3b8" font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="12" font-weight="600">${escapeXml(
      `${repoName || "Repository"} — System Architecture`
    )}</text>` +
    `<g transform="translate(${offsetX}, ${offsetY})">` +
    edgeSvgParts.join("") +
    nodeSvgParts.join("") +
    labelSvgParts.join("") +
    `</g>` +
    `</svg>`;

  return { svg, width, height };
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

async function rasterizeSvgToPngBlob(
  svgMarkup: string,
  width: number,
  height: number
): Promise<Blob> {
  const maxDim = Math.max(width, height);
  const scale = maxDim <= 2000 ? 2 : maxDim <= 3000 ? 1.5 : 1;
  const svgBlob = new Blob([svgMarkup], { type: "image/svg+xml;charset=utf-8" });
  const svgUrl = URL.createObjectURL(svgBlob);

  try {
    const img = new Image();
    await new Promise<void>((resolve, reject) => {
      img.onload = () => resolve();
      img.onerror = () =>
        reject(new Error("Failed to rasterize architecture SVG into PNG image."));
      img.src = svgUrl;
    });

    const canvas = document.createElement("canvas");
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      throw new Error("2D canvas context is unavailable for PNG export.");
    }

    ctx.fillStyle = "#030712";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.scale(scale, scale);
    ctx.drawImage(img, 0, 0, width, height);

    const pngBlob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob(resolve, "image/png")
    );
    if (!pngBlob) {
      throw new Error("Browser failed to encode PNG diagram image.");
    }
    return pngBlob;
  } finally {
    URL.revokeObjectURL(svgUrl);
  }
}

export async function exportFlowDiagram({
  nodes,
  edges,
  repoName,
  direction = "TB",
  routedEdges,
  format,
}: {
  nodes: Node[];
  edges: ArchEdge[];
  repoName: string;
  direction?: LayoutDirection;
  routedEdges?: Map<string, RoutedEdgeGeometry>;
  format: ExportFormat;
}): Promise<string> {
  const filename = sanitizeExportFilename(repoName, format);
  const doc = buildArchitectureSvg({
    nodes,
    edges,
    repoName,
    direction,
    routedEdges,
  });

  if (format === "svg") {
    const blob = new Blob([doc.svg], { type: "image/svg+xml;charset=utf-8" });
    triggerBlobDownload(blob, filename);
    return filename;
  }

  const pngBlob = await rasterizeSvgToPngBlob(doc.svg, doc.width, doc.height);
  triggerBlobDownload(pngBlob, filename);
  return filename;
}
