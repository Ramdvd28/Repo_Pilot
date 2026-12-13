import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { createRequire } from "node:module";
import path from "node:path";

const require = createRequire(import.meta.url);
const architectureModulePath = process.env.ARCHITECTURE_MODULE_PATH;

if (!architectureModulePath) {
  throw new Error(
    "ARCHITECTURE_MODULE_PATH must be set (run tests via `npm test`)."
  );
}

const {
  filterArchitectureNodes,
  getNodeConnections,
  getSafeArchitectureFileUrl,
  resolveCategoryForNodeSelection,
  syncSelectionWithCategory,
} = require(path.resolve(architectureModulePath));

const SAMPLE_NODES = [
  {
    id: "node-entry",
    type: "customNode",
    data: {
      label: "NodeGoat Core Application",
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
];

const SAMPLE_EDGES = [
  {
    id: "edge-entry-backend",
    source: "node-entry",
    target: "node-backend",
    label: "runs server",
  },
  {
    id: "edge-node-backend-db",
    source: "node-backend",
    target: "node-db",
    label: "MongoDB",
  },
];

describe("architecture category filter synchronization", () => {
  it("preserves selection when still visible, otherwise selects first node in category", () => {
    const kept = syncSelectionWithCategory(
      SAMPLE_NODES,
      "backend",
      SAMPLE_NODES[1]
    );
    assert.equal(kept?.id, "node-backend");

    const updated = syncSelectionWithCategory(
      SAMPLE_NODES,
      "database",
      SAMPLE_NODES[0]
    );
    assert.equal(updated?.id, "node-db");

    const empty = syncSelectionWithCategory(SAMPLE_NODES, "ai", SAMPLE_NODES[0]);
    assert.equal(empty, null);

    assert.equal(filterArchitectureNodes(SAMPLE_NODES, "all").length, 3);
    assert.equal(filterArchitectureNodes(SAMPLE_NODES, "database").length, 1);
  });

  it("switches category filter to 'all' when inspecting a connected node outside active category", () => {
    assert.equal(
      resolveCategoryForNodeSelection(SAMPLE_NODES[2], "database"),
      "database"
    );
    assert.equal(
      resolveCategoryForNodeSelection(SAMPLE_NODES[2], "backend"),
      "all"
    );
    assert.equal(
      resolveCategoryForNodeSelection(SAMPLE_NODES[2], "all"),
      "all"
    );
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
    assert.equal(
      getSafeArchitectureFileUrl("repo-1", "https://evil.com/file.js"),
      null
    );
  });
});
