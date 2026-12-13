import type { ArchEdge, ArchNode } from "../types/repo";
import { buildFileCitationUrl } from "./citations";

export interface NodeConnection {
  edgeId: string;
  label: string;
  node: ArchNode;
}

export interface NodeConnections {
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
 * Keeps the selected node synchronized when the user changes category filters.
 * Preserves the current selection if it remains visible; otherwise selects the
 * first node in the newly filtered category (or null if empty).
 */
export function syncSelectionWithCategory(
  nodes: ArchNode[],
  activeCategory: string,
  currentSelected: ArchNode | null
): ArchNode | null {
  const filtered = filterArchitectureNodes(nodes, activeCategory);
  if (filtered.length === 0) return null;

  if (currentSelected) {
    const stillVisible = filtered.find((n) => n.id === currentSelected.id);
    if (stillVisible) return stillVisible;
  }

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
