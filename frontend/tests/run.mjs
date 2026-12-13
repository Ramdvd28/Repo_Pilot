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
      path.join(frontendRoot, "lib", "architecture.ts"),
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
  const compiledArchitecture = path.join(tmpOutDir, "lib", "architecture.js");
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
    ],
    {
      stdio: "inherit",
      env: {
        ...process.env,
        NODE_PATH: path.join(frontendRoot, "node_modules"),
        CITATIONS_MODULE_PATH: compiledCitations,
        ARCHITECTURE_MODULE_PATH: compiledArchitecture,
        MARKDOWN_RENDERER_MODULE_PATH: compiledMarkdownRenderer,
        SECURITY_CARD_MODULE_PATH: compiledSecurityCard,
      },
    }
  );

  process.exitCode = result.status ?? 1;
} finally {
  fs.rmSync(tmpOutDir, { recursive: true, force: true });
}
