import { execFileSync, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");
const tmpOutDir = fs.mkdtempSync(path.join(os.tmpdir(), "repopilot-test-"));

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
      "--rootDir",
      frontendRoot,
      "--outDir",
      tmpOutDir,
      "--module",
      "commonjs",
      "--target",
      "es2020",
      "--esModuleInterop",
      "true",
      "--moduleResolution",
      "node",
      "--typeRoots",
      path.join(frontendRoot, "node_modules", "@types"),
      "--types",
      "node",
      "--strict",
      "true",
      "--skipLibCheck",
      "true",
    ],
    { stdio: "inherit" }
  );

  const compiledCitations = path.join(tmpOutDir, "lib", "citations.js");
  const result = spawnSync(
    process.execPath,
    ["--test", path.join(__dirname, "citations.test.mjs")],
    {
      stdio: "inherit",
      env: {
        ...process.env,
        CITATIONS_MODULE_PATH: compiledCitations,
      },
    }
  );

  process.exitCode = result.status ?? 1;
} finally {
  fs.rmSync(tmpOutDir, { recursive: true, force: true });
}
