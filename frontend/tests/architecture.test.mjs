import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { createRequire } from "node:module";
import path from "node:path";

const require = createRequire(import.meta.url);
const React = require("react");
const ReactDOMServer = require("react-dom/server");

const architectureModulePath = process.env.ARCHITECTURE_MODULE_PATH;
const layoutModulePath = process.env.ARCHITECTURE_LAYOUT_MODULE_PATH;
const exportModulePath = process.env.ARCHITECTURE_EXPORT_MODULE_PATH;
const treeModulePath = process.env.ARCHITECTURE_TREE_MODULE_PATH;

if (!architectureModulePath || !layoutModulePath || !exportModulePath || !treeModulePath) {
  throw new Error(
    "Architecture test module paths must be set (run tests via `npm test`)."
  );
}

const {
  buildArchitectureTree,
  collectExpandableTreeIds,
  dedupeDisplayTechnologies,
  filterArchitectureNodes,
  formatArchNodeLabel,
  getNodeConnections,
  getSafeArchitectureFileUrl,
  resolveCategoryForNodeSelection,
  syncSelectionWithCategory,
} = require(path.resolve(architectureModulePath));
const {
  computeDagreLayout,
  measureNodeCardSize,
  routeArchitectureEdges,
  selectClearLabelPoint,
} = require(path.resolve(layoutModulePath));
const {
  buildArchitectureSvg,
  computeExportViewportBox,
  computeGraphBoundsFromNodes,
  sanitizeExportFilename,
} = require(path.resolve(exportModulePath));
const { ArchitectureTreeView } = require(path.resolve(treeModulePath));

const SAMPLE_NODES = [
  {
    id: "node-entry",
    type: "customNode",
    data: {
      label: "NodeGoat (Application)",
      category: "core",
      description: "Entry application",
      technologies: ["JavaScript", "Express.js"],
      files: ["server.js", "package.json"],
    },
    position: { x: 350, y: 50 },
  },
  {
    id: "node-backend",
    type: "customNode",
    data: {
      label: "Backend / Server (Express.js)",
      category: "backend",
      description: "Express handlers",
      technologies: ["Express.js"],
      files: ["server.js", "app/routes/index.js"],
    },
    position: { x: 600, y: 210 },
  },
  {
    id: "node-db",
    type: "customNode",
    data: {
      label: "Data Store (MongoDB)",
      category: "database",
      description: "MongoDB DAO",
      technologies: ["MongoDB"],
      files: ["app/data/user-dao.js"],
    },
    position: { x: 600, y: 380 },
  },
  {
    id: "node-mod-app",
    type: "customNode",
    data: {
      label: "Module: app/",
      category: "module",
      description: "Application source directory",
      technologies: ["JavaScript"],
      files: ["app/routes/index.js"],
    },
    position: { x: 100, y: 530 },
  },
];

const SAMPLE_EDGES = [
  {
    id: "edge-entry-backend",
    source: "node-entry",
    target: "node-backend",
    label: "runs server",
    relationship_type: "verified",
  },
  {
    id: "edge-node-backend-db",
    source: "node-backend",
    target: "node-db",
    label: "MongoDB",
    relationship_type: "verified",
  },
  {
    id: "edge-entry-app",
    source: "node-entry",
    target: "node-mod-app",
    label: "5 files",
    relationship_type: "verified",
  },
];

describe("architecture category filter synchronization", () => {
  it("preserves selection when still visible, otherwise selects first node in category", () => {
    // Explicit null selection stays null (never auto-selects a node after clearing)
    assert.equal(syncSelectionWithCategory(SAMPLE_NODES, "all", null), null);
    assert.equal(syncSelectionWithCategory(SAMPLE_NODES, "backend", null), null);

    const kept = syncSelectionWithCategory(SAMPLE_NODES, "backend", SAMPLE_NODES[1]);
    assert.equal(kept?.id, "node-backend");

    const updated = syncSelectionWithCategory(SAMPLE_NODES, "database", SAMPLE_NODES[0]);
    assert.equal(updated?.id, "node-db");

    const empty = syncSelectionWithCategory(SAMPLE_NODES, "ai", SAMPLE_NODES[0]);
    assert.equal(empty, null);

    assert.equal(filterArchitectureNodes(SAMPLE_NODES, "all").length, 4);
    assert.equal(filterArchitectureNodes(SAMPLE_NODES, "database").length, 1);
  });

  it("deduplicates equivalent Docker Compose DB technologies while keeping distinct techs", () => {
    assert.deepEqual(
      dedupeDisplayTechnologies(["MongoDB", "MongoDB (Docker Compose)", "Redis"]),
      ["MongoDB", "Redis"]
    );
    assert.deepEqual(
      dedupeDisplayTechnologies(["Express.js", "Node.js HTTP Server"]),
      ["Express.js", "Node.js HTTP Server"]
    );
    assert.equal(
      formatArchNodeLabel("Data Store (MongoDB, MongoDB (Docker Compose))"),
      "Data Store (MongoDB)"
    );
  });

  it("switches category filter to 'all' when inspecting a connected node outside active category", () => {
    assert.equal(resolveCategoryForNodeSelection(SAMPLE_NODES[2], "database"), "database");
    assert.equal(resolveCategoryForNodeSelection(SAMPLE_NODES[2], "backend"), "all");
    assert.equal(resolveCategoryForNodeSelection(SAMPLE_NODES[2], "all"), "all");
  });
});

describe("architecture connections & safe file deep linking", () => {
  it("computes incoming and outgoing connections accurately for a component", () => {
    const conns = getNodeConnections("node-backend", SAMPLE_NODES, SAMPLE_EDGES);
    assert.equal(conns.incoming.length, 1);
    assert.equal(conns.incoming[0].node.id, "node-entry");
    assert.equal(conns.incoming[0].label, "runs server");

    assert.equal(conns.outgoing.length, 1);
    assert.equal(conns.outgoing[0].node.id, "node-db");
    assert.equal(conns.outgoing[0].label, "MongoDB");
  });

  it("validates evidenced file paths and blocks traversal or external URLs", () => {
    assert.equal(
      getSafeArchitectureFileUrl("repo-1", "app/routes/index.js"),
      "/repo/repo-1/files?path=app%2Froutes%2Findex.js"
    );
    assert.equal(
      getSafeArchitectureFileUrl("repo-1", "./server.js"),
      "/repo/repo-1/files?path=server.js"
    );
    assert.equal(getSafeArchitectureFileUrl("repo-1", "../secrets.env"), null);
    assert.equal(getSafeArchitectureFileUrl("repo-1", "/etc/passwd"), null);
    assert.equal(getSafeArchitectureFileUrl("repo-1", "https://evil.com/file.js"), null);
  });
});

describe("Dagre layout & resilient graph edge handling", () => {
  it("computes finite coordinates in TB and LR layouts and filters broken/cyclic edges safely", () => {
    const cyclicAndInvalidEdges = [
      ...SAMPLE_EDGES,
      { id: "edge-cycle", source: "node-db", target: "node-entry", label: "cycle" },
      { id: "edge-self", source: "node-db", target: "node-db", label: "self" },
      { id: "edge-dangling", source: "node-backend", target: "node-missing", label: "dangling" },
    ];

    const tb = computeDagreLayout(SAMPLE_NODES, cyclicAndInvalidEdges, "TB");
    assert.equal(tb.nodes.length, 4);
    assert.equal(tb.edges.length, 4); // self & dangling excluded safely
    for (const node of tb.nodes) {
      assert.ok(Number.isFinite(node.position.x));
      assert.ok(Number.isFinite(node.position.y));
    }

    const lr = computeDagreLayout(SAMPLE_NODES, cyclicAndInvalidEdges, "LR");
    assert.equal(lr.nodes.length, 4);

    const empty = computeDagreLayout([], SAMPLE_EDGES, "TB");
    assert.deepEqual(empty, { nodes: [], edges: [] });
  });

  it("relocates edge labels away from intersecting node rectangles", () => {
    const blockingNode = { x: 420, y: 270, width: 260, height: 124 };
    const chosen = selectClearLabelPoint(
      (t) => ({ x: 300 + 400 * t, y: 150 + 360 * t }),
      "renders UI",
      [blockingNode],
      []
    );
    assert.ok(chosen !== null);
    // Midpoint (500, 330) lies inside blockingNode; chosen must move clear of it
    assert.ok(
      chosen.y + chosen.rect.height / 2 <= blockingNode.y ||
        chosen.y - chosen.rect.height / 2 >= blockingNode.y + blockingNode.height ||
        chosen.x + chosen.rect.width / 2 <= blockingNode.x ||
        chosen.x - chosen.rect.width / 2 >= blockingNode.x + blockingNode.width
    );
  });

  it("dynamically sizes cards for unwrapped labels & technologies and detours around obstacle nodes", () => {
    const richNode = {
      id: "node-backend",
      type: "customNode",
      position: { x: 0, y: 0 },
      data: {
        label: "Backend / Server (Express.js, Node.js HTTP Server)",
        category: "backend",
        description: "Backend server",
        technologies: ["Express.js", "Node.js HTTP Server"],
        files: ["server.js"],
      },
    };
    const meta = measureNodeCardSize(richNode);
    assert.equal(meta.titleLines.join(" "), "Backend / Server (Express.js, Node.js HTTP Server)");
    assert.ok(!meta.titleLines.some((l) => l.includes("…") || l.includes("...")));
    assert.deepEqual(meta.technologies, ["Express.js", "Node.js HTTP Server"]);

    // Verify obstacle-aware bypass around an intermediate blocking node directly in the path
    const layoutNodes = [
      {
        id: "src",
        type: "customNode",
        position: { x: 200, y: 20 },
        layoutWidth: 280,
        layoutHeight: 114,
        layoutMeta: meta,
        data: richNode.data,
      },
      {
        id: "blocker",
        type: "customNode",
        position: { x: 200, y: 240 },
        layoutWidth: 280,
        layoutHeight: 120,
        layoutMeta: meta,
        data: richNode.data,
      },
      {
        id: "dst",
        type: "customNode",
        position: { x: 200, y: 460 },
        layoutWidth: 280,
        layoutHeight: 114,
        layoutMeta: meta,
        data: richNode.data,
      },
    ];
    const routes = routeArchitectureEdges(
      layoutNodes,
      [{ id: "e-bypass", source: "src", target: "dst", label: "renders UI", relationship_type: "verified" }],
      "TB"
    );
    const bypass = routes.get("e-bypass");
    assert.ok(bypass !== undefined);
    // Bypass route must include corridor points outside blocker x=[200..480]
    assert.ok(bypass.points.some((pt) => pt.x < 200 || pt.x > 480));
  });
});

describe("deterministic Tree View & SSR component rendering", () => {
  it("builds groups without duplicating nodes across multi-parent or cyclic edges", () => {
    const multiParentEdges = [
      ...SAMPLE_EDGES,
      { id: "edge-mod-db", source: "node-mod-app", target: "node-db", label: "queries" },
      { id: "edge-db-back", source: "node-db", target: "node-backend", label: "cycle" },
    ];

    const groups = buildArchitectureTree(SAMPLE_NODES, SAMPLE_NODES, multiParentEdges);
    assert.deepEqual(
      groups.map((g) => g.id),
      ["group-core", "group-layers", "group-modules"]
    );

    const expandableIds = collectExpandableTreeIds(groups);
    // 3 groups + 4 unique nodes = 7
    assert.equal(expandableIds.length, 7);

    assert.deepEqual(buildArchitectureTree([], SAMPLE_NODES, SAMPLE_EDGES), []);
  });

  it("renders ArchitectureTreeView with Expand All / Collapse All and shared selection state", () => {
    const html = ReactDOMServer.renderToStaticMarkup(
      React.createElement(ArchitectureTreeView, {
        visibleNodes: SAMPLE_NODES,
        allNodes: SAMPLE_NODES,
        edges: SAMPLE_EDGES,
        selectedNodeId: "node-backend",
        onSelectNode: () => {},
      })
    );

    assert.match(html, /Expand All/);
    assert.match(html, /Collapse All/);
    assert.match(html, /Core Application/);
    assert.match(html, /Evidenced Architecture Layers/);
    assert.match(html, /Production Modules/);
    assert.match(html, /Inspecting/);
    assert.match(html, /Express\.js/);
  });
});

describe("architecture diagram export helpers", () => {
  it("sanitizes filenames and computes bounded export viewports cleanly", () => {
    assert.equal(sanitizeExportFilename("OWASP/NodeGoat", "png"), "owasp-nodegoat-architecture.png");
    assert.equal(sanitizeExportFilename("  FastAPI  ", "svg"), "fastapi-architecture.svg");
    assert.equal(sanitizeExportFilename("///", "png"), "repository-architecture.png");

    const empty = computeExportViewportBox([]);
    assert.equal(empty, null);

    // Explicit measured dimensions case
    const rfNodes = SAMPLE_NODES.map((n) => ({
      ...n,
      width: 260,
      height: 120,
      measured: { width: 260, height: 120 },
    }));
    const box = computeExportViewportBox(rfNodes);
    assert.ok(box !== null);
    assert.ok(box.width >= 880);
    assert.ok(box.height >= 540);
    assert.ok(Number.isFinite(box.zoom));
  });

  it("includes explicit/fallback node dimensions when measured dims are absent (prevents cropping)", () => {
    // Spread 7 nodes across a realistic Dagre grid without React Flow `measured` property
    const layout = computeDagreLayout(SAMPLE_NODES, SAMPLE_EDGES, "TB");
    const rfNodesNoMeasured = layout.nodes.map((n) => ({
      id: n.id,
      position: n.position,
      initialWidth: n.layoutWidth,
      initialHeight: n.layoutHeight,
      data: { archNode: n },
    }));

    const boundsWithExplicit = computeGraphBoundsFromNodes(rfNodesNoMeasured);
    const maxNodeRight = Math.max(...layout.nodes.map((n) => n.position.x + n.layoutWidth));
    const minNodeLeft = Math.min(...layout.nodes.map((n) => n.position.x));
    const maxNodeBottom = Math.max(...layout.nodes.map((n) => n.position.y + n.layoutHeight));
    const minNodeTop = Math.min(...layout.nodes.map((n) => n.position.y));

    assert.equal(boundsWithExplicit.x, minNodeLeft);
    assert.equal(boundsWithExplicit.y, minNodeTop);
    assert.equal(boundsWithExplicit.width, maxNodeRight - minNodeLeft);
    assert.equal(boundsWithExplicit.height, maxNodeBottom - minNodeTop);

    const box = computeExportViewportBox(rfNodesNoMeasured);
    assert.ok(box.width >= boundsWithExplicit.width + 144);
    assert.ok(box.height >= boundsWithExplicit.height + 144);

    // Fallback even when both measured and initialWidth are omitted
    const minimalNodes = layout.nodes.map((n) => ({
      id: n.id,
      position: n.position,
      data: { archNode: n },
    }));
    const fallbackBounds = computeGraphBoundsFromNodes(minimalNodes);
    assert.ok(fallbackBounds.width >= maxNodeRight - minNodeLeft);
    assert.ok(fallbackBounds.height >= (maxNodeBottom - minNodeTop) - 12);

    // Compact pure-vector SVG generation includes complete unwrapped labels and full tech names
    const doc = buildArchitectureSvg({
      nodes: rfNodesNoMeasured,
      edges: layout.edges,
      repoName: "OWASP/NodeGoat",
    });
    assert.ok(doc.svg.startsWith("<svg "));
    assert.ok(!doc.svg.includes("<foreignObject"));
    assert.ok(doc.svg.length < 50000);
    assert.match(doc.svg, /OWASP\/NodeGoat/);
    assert.match(doc.svg, /Data Store/);
    assert.match(doc.svg, /\(MongoDB\)/);
    assert.match(doc.svg, /Backend \/ Server/);
    assert.match(doc.svg, /Express\.js/);
    assert.match(doc.svg, /Module: app\//);
    assert.match(doc.svg, /runs server/);
  });

  it("renders workspace packages, package paths, and distinct edge relationship styles safely", () => {
    const pkgNodes = [
      {
        id: "node-pkg-client",
        type: "customNode",
        position: { x: 40, y: 40 },
        data: {
          label: "@acme/client",
          category: "package",
          description: "tRPC client package",
          package_name: "@acme/client",
          package_path: "packages/client",
          entrypoint: "packages/client/src/index.ts",
          dependencies: ["@acme/server", "@trpc/client"],
          technologies: ["TypeScript", "tRPC Client"],
          files: ["packages/client/src/index.ts"],
        },
      },
      {
        id: "node-pkg-server",
        type: "customNode",
        position: { x: 420, y: 40 },
        data: {
          label: "@acme/server",
          category: "package",
          description: "tRPC server package",
          package_name: "@acme/server",
          package_path: "packages/server",
          entrypoint: "packages/server/src/index.ts",
          dependencies: ["@trpc/server"],
          technologies: ["TypeScript", "tRPC Server"],
          files: ["packages/server/src/index.ts"],
        },
      },
    ];
    const pkgEdges = [
      {
        id: "edge-client-server",
        source: "node-pkg-client",
        target: "node-pkg-server",
        label: "type-only import",
        relationship_type: "type_only",
      },
      {
        id: "edge-server-client-cycle",
        source: "node-pkg-server",
        target: "node-pkg-client",
        label: "runtime import",
        relationship_type: "runtime",
      },
    ];

    const groups = buildArchitectureTree(pkgNodes, pkgNodes, pkgEdges);
    assert.deepEqual(groups.map((g) => g.id), ["group-packages"]);

    const layout = computeDagreLayout(pkgNodes, pkgEdges, "TB");
    const routes = routeArchitectureEdges(layout.nodes, layout.edges, "TB");
    assert.equal(routes.size, 2);

    const svgDoc = buildArchitectureSvg({
      nodes: layout.nodes.map((n) => ({
        id: n.id,
        position: n.position,
        initialWidth: n.layoutWidth,
        initialHeight: n.layoutHeight,
        data: { archNode: n },
      })),
      edges: layout.edges,
      repoName: "trpc/examples-npm-monorepo",
      routedEdges: routes,
    });
    assert.match(svgDoc.svg, /@acme\/client/);
    assert.match(svgDoc.svg, /packages\/client/);
    assert.match(svgDoc.svg, /stroke-dasharray="3 4"/);
    assert.match(svgDoc.svg, /type-only import/);
  });
});
