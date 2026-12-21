import type { ArchEdge, ArchNode } from "../types/repo";
import { buildFileCitationUrl } from "./citations";

export interface NodeConnection {
  edgeId: string;
  label: string;
  relationshipType?: string | null;
  node: ArchNode;
}

export interface NodeConnections {
  incoming: NodeConnection[];
  outgoing: NodeConnection[];
}

export interface ArchitectureTreeGroup {
  id: string;
  title: string;
  subtitle: string;
  items: ArchitectureTreeItem[];
}

export interface ArchitectureTreeItem {
  node: ArchNode;
  incoming: NodeConnection[];
  outgoing: NodeConnection[];
}

export function filterArchitectureNodes(
  nodes: ArchNode[],
  activeCategory: string
): ArchNode[] {
  if (!activeCategory || activeCategory === "all") return nodes;
  return nodes.filter((node) => node.data.category === activeCategory);
}

/**
 * Deduplicates equivalent display technologies (for example merging legacy
 * cached `"MongoDB (Docker Compose)"` into `"MongoDB"`) while preserving
 * genuinely distinct technologies.
 */
export function dedupeDisplayTechnologies(technologies?: string[] | null): string[] {
  if (!technologies || technologies.length === 0) return [];
  const seen = new Set<string>();
  const out: string[] = [];

  for (const raw of technologies) {
    const cleaned = (raw || "")
      .replace(/^(MongoDB|PostgreSQL|MySQL|Redis)\s+\(Docker Compose\)$/i, "$1")
      .trim();
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      out.push(cleaned);
    }
  }
  return out;
}

/**
 * Formats a node label cleanly while collapsing legacy cached duplicate Docker
 * Compose parentheticals (e.g. "Data Store (MongoDB, MongoDB (Docker Compose))").
 */
export function formatArchNodeLabel(label: string): string {
  const src = label || "Component";
  const openIdx = src.indexOf(" (");
  if (openIdx === -1 || !src.endsWith(")")) return src;
  const prefix = src.slice(0, openIdx);
  const inner = src
    .slice(openIdx + 2, -1)
    .replace(/\s+\(Docker Compose\)/gi, "");
  const parts = inner.split(",").map((p) => p.trim()).filter(Boolean);
  const deduped = dedupeDisplayTechnologies(parts);
  return deduped.length > 0 ? `${prefix} (${deduped.join(", ")})` : prefix;
}

/**
 * Keeps the selected node synchronized when the user changes category filters.
 * Preserves an explicit empty (`null`) selection rather than forcing the first
 * node, keeps current selection when still visible, otherwise picks the first
 * node in the newly filtered category (or null if empty).
 */
export function syncSelectionWithCategory(
  nodes: ArchNode[],
  activeCategory: string,
  currentSelected: ArchNode | null
): ArchNode | null {
  if (!currentSelected) return null;
  const filtered = filterArchitectureNodes(nodes, activeCategory);
  if (filtered.length === 0) return null;

  const stillVisible = filtered.find((n) => n.id === currentSelected.id);
  if (stillVisible) return stillVisible;

  return filtered[0];
}

/**
 * Ensures inspecting a target node guarantees it is visible in the grid.
 * Preserves the current filter when matching, or switches to "all" otherwise.
 */
export function resolveCategoryForNodeSelection(
  targetNode: ArchNode,
  currentCategory: string
): string {
  if (!currentCategory || currentCategory === "all") return "all";
  if (targetNode.data.category === currentCategory) return currentCategory;
  return "all";
}

/**
 * Resolves incoming and outgoing graph edges for a given component node.
 */
export function getNodeConnections(
  nodeId: string,
  nodes: ArchNode[],
  edges: ArchEdge[]
): NodeConnections {
  const nodeMap = new Map<string, ArchNode>(nodes.map((n) => [n.id, n]));
  const incoming: NodeConnection[] = [];
  const outgoing: NodeConnection[] = [];

  for (const edge of edges) {
    const relationLabel = edge.label || "connects";
    if (edge.target === nodeId) {
      const sourceNode = nodeMap.get(edge.source);
      if (sourceNode) {
        incoming.push({
          edgeId: edge.id,
          label: relationLabel,
          relationshipType: edge.relationship_type,
          node: sourceNode,
        });
      }
    }
    if (edge.source === nodeId) {
      const targetNode = nodeMap.get(edge.target);
      if (targetNode) {
        outgoing.push({
          edgeId: edge.id,
          label: relationLabel,
          relationshipType: edge.relationship_type,
          node: targetNode,
        });
      }
    }
  }

  return { incoming, outgoing };
}

/**
 * Validates an evidenced architecture file path using citation path-safety checks
 * and returns a deep link to File Explorer (`/repo/{repoId}/files?path=...`).
 */
export function getSafeArchitectureFileUrl(
  repoId: string,
  filePath: string
): string | null {
  return buildFileCitationUrl(repoId, filePath);
}

/**
 * Builds a deterministic, cycle-safe structural hierarchy for Tree View.
 * Clearly separates structural groups (Core, Architectural Layers, Code Modules)
 * from runtime/dependency edges without fabricating parent-child relationships.
 */
export function buildArchitectureTree(
  visibleNodes: ArchNode[],
  allNodes: ArchNode[],
  allEdges: ArchEdge[]
): ArchitectureTreeGroup[] {
  if (visibleNodes.length === 0) return [];

  const seenNodeIds = new Set<string>();
  const toItem = (node: ArchNode): ArchitectureTreeItem | null => {
    if (seenNodeIds.has(node.id)) return null;
    seenNodeIds.add(node.id);
    const conns = getNodeConnections(node.id, allNodes, allEdges);
    return {
      node,
      incoming: conns.incoming,
      outgoing: conns.outgoing,
    };
  };

  const groupsSpec: Array<{
    id: string;
    title: string;
    subtitle: string;
    categories: Set<string>;
  }> = [
    {
      id: "group-core",
      title: "Core Application",
      subtitle: "Repository entry & primary runtime metadata",
      categories: new Set(["core"]),
    },
    {
      id: "group-packages",
      title: "Workspace Packages",
      subtitle: "Evidenced monorepo packages & shared configuration units",
      categories: new Set(["package"]),
    },
    {
      id: "group-layers",
      title: "Evidenced Architecture Layers",
      subtitle: "Frontend, backend, persistence, AI, and external integrations",
      categories: new Set(["frontend", "backend", "database", "ai", "external"]),
    },
    {
      id: "group-modules",
      title: "Production Modules",
      subtitle: "Top-level production source directories",
      categories: new Set(["module"]),
    },
  ];

  const groups: ArchitectureTreeGroup[] = [];
  for (const spec of groupsSpec) {
    const items: ArchitectureTreeItem[] = [];
    for (const node of visibleNodes) {
      if (spec.categories.has(node.data.category)) {
        const item = toItem(node);
        if (item) items.push(item);
      }
    }
    if (items.length > 0) {
      groups.push({
        id: spec.id,
        title: spec.title,
        subtitle: spec.subtitle,
        items,
      });
    }
  }

  // Fallback group for any unexpected future category so nodes are never silently dropped
  const ungrouped: ArchitectureTreeItem[] = [];
  for (const node of visibleNodes) {
    const item = toItem(node);
    if (item) ungrouped.push(item);
  }
  if (ungrouped.length > 0) {
    groups.push({
      id: "group-other",
      title: "Additional Components",
      subtitle: "Other detected architectural nodes",
      items: ungrouped,
    });
  }

  return groups;
}

export function collectExpandableTreeIds(groups: ArchitectureTreeGroup[]): string[] {
  const ids: string[] = [];
  for (const group of groups) {
    ids.push(group.id);
    for (const item of group.items) {
      ids.push(item.node.id);
    }
  }
  return ids;
}
