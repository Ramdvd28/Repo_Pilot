import { execFileSync, spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");
const tmpOutDir = fs.mkdtempSync(path.join(frontendRoot, ".tmp-test-"));

try {
  const tscBin = path.join(
    frontendRoot,
    "node_modules",
    "typescript",
    "bin",
    "tsc"
  );

  execFileSync(
    process.execPath,
    [
      tscBin,
      path.join(frontendRoot, "lib", "citations.ts"),
      path.join(frontendRoot, "lib", "docs.ts"),
      path.join(frontendRoot, "lib", "architecture.ts"),
      path.join(frontendRoot, "lib", "architectureLayout.ts"),
      path.join(frontendRoot, "lib", "architectureExport.ts"),
      path.join(frontendRoot, "components", "ArchitectureTreeView.tsx"),
      path.join(frontendRoot, "components", "MarkdownRenderer.tsx"),
      path.join(frontendRoot, "components", "SecurityFindingCard.tsx"),
      "--rootDir",
      frontendRoot,
      "--outDir",
      tmpOutDir,
      "--module",
      "commonjs",
      "--target",
      "es2020",
      "--jsx",
      "react-jsx",
      "--esModuleInterop",
      "true",
      "--moduleResolution",
      "node",
      "--typeRoots",
      path.join(frontendRoot, "node_modules", "@types"),
      "--types",
      "node,react,react-dom",
      "--strict",
      "true",
      "--skipLibCheck",
      "true",
    ],
    { stdio: "inherit" }
  );

  const compiledCitations = path.join(tmpOutDir, "lib", "citations.js");
  const compiledDocs = path.join(tmpOutDir, "lib", "docs.js");
  const compiledArchitecture = path.join(tmpOutDir, "lib", "architecture.js");
  const compiledArchitectureLayout = path.join(
    tmpOutDir,
    "lib",
    "architectureLayout.js"
  );
  const compiledArchitectureExport = path.join(
    tmpOutDir,
    "lib",
    "architectureExport.js"
  );
  const compiledArchitectureTree = path.join(
    tmpOutDir,
    "components",
    "ArchitectureTreeView.js"
  );
  const compiledMarkdownRenderer = path.join(
    tmpOutDir,
    "components",
    "MarkdownRenderer.js"
  );
  const compiledSecurityCard = path.join(
    tmpOutDir,
    "components",
    "SecurityFindingCard.js"
  );
  const result = spawnSync(
    process.execPath,
    [
      "--test",
      path.join(__dirname, "citations.test.mjs"),
      path.join(__dirname, "architecture.test.mjs"),
      path.join(__dirname, "markdown.test.mjs"),
      path.join(__dirname, "docs.test.mjs"),
    ],
    {
      stdio: "inherit",
      env: {
        ...process.env,
        NODE_PATH: path.join(frontendRoot, "node_modules"),
        CITATIONS_MODULE_PATH: compiledCitations,
        DOCS_MODULE_PATH: compiledDocs,
        ARCHITECTURE_MODULE_PATH: compiledArchitecture,
        ARCHITECTURE_LAYOUT_MODULE_PATH: compiledArchitectureLayout,
        ARCHITECTURE_EXPORT_MODULE_PATH: compiledArchitectureExport,
        ARCHITECTURE_TREE_MODULE_PATH: compiledArchitectureTree,
        MARKDOWN_RENDERER_MODULE_PATH: compiledMarkdownRenderer,
        SECURITY_CARD_MODULE_PATH: compiledSecurityCard,
      },
    }
  );

  process.exitCode = result.status ?? 1;
} finally {
  fs.rmSync(tmpOutDir, { recursive: true, force: true });
}
