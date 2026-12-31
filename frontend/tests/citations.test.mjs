import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { createRequire } from "node:module";
import path from "node:path";

const require = createRequire(import.meta.url);
const citationsPath = process.env.CITATIONS_MODULE_PATH;
if (!citationsPath) {
  throw new Error(
    "CITATIONS_MODULE_PATH must be set (run tests via `npm test` / `node tests/run.mjs`)."
  );
}

const {
  buildFileCitationUrl,
  clampLineRange,
  findMatchingSource,
  isSafeRepoFilePath,
  linkifyInlineCitations,
  normalizeRepoPath,
  parseLineRange,
} = require(path.resolve(citationsPath));

const SAMPLE_SOURCES = [
  {
    file_path: "src/markupsafe/__init__.py",
    start_line: 10,
    end_line: 22,
    language: "python",
    symbol_name: "Markup",
    snippet: "class Markup(str): ...",
  },
  {
    file_path: "src/markupsafe/__init__.py",
    start_line: 24,
    end_line: 40,
    language: "python",
    symbol_name: "escape",
    snippet: "def escape(s): ...",
  },
  {
    file_path: "README.md",
    start_line: 1,
    end_line: 15,
    language: "markdown",
  },
];

describe("citation path safety and deep-link URL builder", () => {
  it("normalizes and validates safe repository file paths", () => {
    assert.equal(normalizeRepoPath("./src\\markupsafe\\__init__.py"), "src/markupsafe/__init__.py");
    assert.equal(isSafeRepoFilePath("src/markupsafe/__init__.py"), true);
    assert.equal(isSafeRepoFilePath("./README.md"), true);

    assert.equal(isSafeRepoFilePath("../secrets.env"), false);
    assert.equal(isSafeRepoFilePath("src/../../etc/passwd"), false);
    assert.equal(isSafeRepoFilePath("/etc/passwd"), false);
    assert.equal(isSafeRepoFilePath("https://example.com/file.py"), false);
    assert.equal(isSafeRepoFilePath("   "), false);
    assert.equal(isSafeRepoFilePath(null), false);
  });

  it("builds valid /repo/{id}/files deep-link URLs with encoded path and line range", () => {
    const url = buildFileCitationUrl("repo-123", "src/markupsafe/__init__.py", 24, 40);
    assert.equal(
      url,
      "/repo/repo-123/files?path=src%2Fmarkupsafe%2F__init__.py&start=24&end=40"
    );
  });

  it("returns null for invalid file paths when building URLs", () => {
    assert.equal(buildFileCitationUrl("repo-123", "../evil.py", 1, 5), null);
    assert.equal(buildFileCitationUrl("", "README.md", 1, 5), null);
  });
});

describe("line range parsing and clamping", () => {
  it("parses valid positive ranges and falls back cleanly", () => {
    assert.deepEqual(parseLineRange("24", "40"), { startLine: 24, endLine: 40 });
    assert.deepEqual(parseLineRange("24", null), { startLine: 24, endLine: 24 });
    assert.deepEqual(parseLineRange("50", "20"), { startLine: 50, endLine: 50 });
    assert.deepEqual(parseLineRange("invalid", null, 10, 22), {
      startLine: 10,
      endLine: 22,
    });
    assert.equal(parseLineRange("0", "5"), null);
    assert.equal(parseLineRange("-3", "5"), null);
  });

  it("clamps out-of-range line numbers cleanly to file bounds", () => {
    assert.deepEqual(clampLineRange(24, 40, 100), { startLine: 24, endLine: 40 });
    assert.deepEqual(clampLineRange(80, 999, 100), { startLine: 80, endLine: 100 });
    assert.deepEqual(clampLineRange(500, 600, 100), { startLine: 100, endLine: 100 });
    assert.equal(clampLineRange(1, 10, 0), null);
    assert.equal(clampLineRange(null, null, 100), null);
  });
});

describe("RAG source matching and inline markdown linkification", () => {
  it("selects the overlapping chunk when multiple chunks exist in the same file", () => {
    const first = findMatchingSource("src/markupsafe/__init__.py", SAMPLE_SOURCES, 12, 18);
    const second = findMatchingSource("src/markupsafe/__init__.py", SAMPLE_SOURCES, 28, 35);
    assert.equal(first?.symbol_name, "Markup");
    assert.equal(second?.symbol_name, "escape");
  });

  it("linkifies inline citations with en-dash, hyphen, or colon notation", () => {
    const input =
      "See src/markupsafe/__init__.py (lines 24–40) and `src/markupsafe/__init__.py`:10-22 for details.";
    const output = linkifyInlineCitations(input, "repo-1", SAMPLE_SOURCES);

    assert.match(
      output,
      /\[src\/markupsafe\/__init__\.py \(lines 24–40\)\]\(\/repo\/repo-1\/files\?path=src%2Fmarkupsafe%2F__init__\.py&start=24&end=40\)/
    );
    assert.match(
      output,
      /\[`src\/markupsafe\/__init__\.py`:10-22\]\(\/repo\/repo-1\/files\?path=src%2Fmarkupsafe%2F__init__\.py&start=10&end=22\)/
    );
  });

  it("supports multiple citations pointing to the same file with different line ranges", () => {
    const input =
      "Compare src/markupsafe/__init__.py (lines 10-22) with src/markupsafe/__init__.py (lines 24-40).";
    const output = linkifyInlineCitations(input, "repo-1", SAMPLE_SOURCES);

    assert.ok(output.includes("&start=10&end=22)"));
    assert.ok(output.includes("&start=24&end=40)"));
  });

  it("prioritizes explicit unparenthesized and comma/to/L line ranges over RAG chunk bounds", () => {
    const chunkSources = [
      {
        file_path: "src/markupsafe/__init__.py",
        start_line: 1,
        end_line: 60,
        language: "python",
        symbol_name: "Markup",
      },
    ];

    const formats = [
      {
        text: "See src/markupsafe/__init__.py lines 45–47 for details.",
        label: "src/markupsafe/__init__.py lines 45–47",
        start: 45,
        end: 47,
      },
      {
        text: "See src/markupsafe/__init__.py, lines 45–47 for details.",
        label: "src/markupsafe/__init__.py, lines 45–47",
        start: 45,
        end: 47,
      },
      {
        text: "See `src/markupsafe/__init__.py` lines 45–47 for details.",
        label: "`src/markupsafe/__init__.py` lines 45–47",
        start: 45,
        end: 47,
      },
      {
        text: "See src/markupsafe/__init__.py (lines 45–47) for details.",
        label: "src/markupsafe/__init__.py (lines 45–47)",
        start: 45,
        end: 47,
      },
      {
        text: "See src/markupsafe/__init__.py lines 45 to 47 for details.",
        label: "src/markupsafe/__init__.py lines 45 to 47",
        start: 45,
        end: 47,
      },
      {
        text: "See src/markupsafe/__init__.py:45-47 for details.",
        label: "src/markupsafe/__init__.py:45-47",
        start: 45,
        end: 47,
      },
      {
        text: "See src/markupsafe/__init__.py#L45-L47 for details.",
        label: "src/markupsafe/__init__.py#L45-L47",
        start: 45,
        end: 47,
      },
      {
        text: "See src/markupsafe/__init__.py L45 for details.",
        label: "src/markupsafe/__init__.py L45",
        start: 45,
        end: 45,
      },
    ];

    for (const fmt of formats) {
      const output = linkifyInlineCitations(fmt.text, "repo-1", chunkSources);
      const expectedUrl = `/repo/repo-1/files?path=src%2Fmarkupsafe%2F__init__.py&start=${fmt.start}&end=${fmt.end}`;
      assert.equal(output, `See [${fmt.label}](${expectedUrl}) for details.`);
      assert.ok(!output.includes("start=1&end=60"), `Unexpected fallback in: ${output}`);
    }

    // Bare path with no explicit line numbers should still use the chunk's 1–60 range
    const bareOutput = linkifyInlineCitations(
      "Check `src/markupsafe/__init__.py` for the implementation.",
      "repo-1",
      chunkSources
    );
    assert.equal(
      bareOutput,
      "Check [`src/markupsafe/__init__.py`](/repo/repo-1/files?path=src%2Fmarkupsafe%2F__init__.py&start=1&end=60) for the implementation."
    );
  });

  it("ignores unindexed/hallucinated file paths outside structured RAG sources", () => {
    const input = "Check src/missing/unknown.py (lines 1-10) and ../secrets.py (line 2).";
    const output = linkifyInlineCitations(input, "repo-1", SAMPLE_SOURCES);
    assert.equal(output, input);
  });

  it("preserves fenced code blocks, existing markdown links, and external URLs", () => {
    const input = [
      "Visit [External Docs](https://palletsprojects.com) or https://example.com/src/markupsafe/__init__.py.",
      "",
      "```python",
      "# src/markupsafe/__init__.py (lines 24-40)",
      "escape('hello')",
      "```",
      "",
      "Also see `README.md`.",
    ].join("\n");

    const output = linkifyInlineCitations(input, "repo-1", SAMPLE_SOURCES);
    assert.ok(output.includes("[External Docs](https://palletsprojects.com)"));
    assert.ok(output.includes("https://example.com/src/markupsafe/__init__.py."));
    assert.ok(output.includes("# src/markupsafe/__init__.py (lines 24-40)\nescape('hello')"));
    assert.ok(
      output.includes(
        "[`README.md`](/repo/repo-1/files?path=README.md&start=1&end=15)"
      )
    );
  });

  it("omits arbitrary line ranges for bare doc filenames while keeping explicit ranges and AI chat chunks", () => {
    const docSources = [
      {
        evidence_id: "E19",
        fact_type: "runtime_requirement",
        file_path: "pyproject.toml",
        start_line: 19,
        end_line: 19,
        symbol_name: "requires-python",
      },
      {
        evidence_id: "E23",
        fact_type: "manifest_config",
        file_path: "pyproject.toml",
        start_line: 66,
        end_line: 74,
        symbol_name: "[tool.pytest.ini_options]",
      },
    ];

    const input =
      "Configured in `pyproject.toml` targeting tests `pyproject.toml` (lines 66-74).";
    const output = linkifyInlineCitations(input, "repo-doc", docSources);

    // Bare `pyproject.toml` links cleanly without ?start=19&end=19
    assert.ok(
      output.includes("[`pyproject.toml`](/repo/repo-doc/files?path=pyproject.toml)")
    );
    assert.ok(!output.includes("start=19"));
    // Explicit citation retains exact verified line range
    assert.ok(
      output.includes(
        "[`pyproject.toml` (lines 66-74)](/repo/repo-doc/files?path=pyproject.toml&start=66&end=74)"
      )
    );

    // Adjacent duplicate `(`.pre-commit-config.yaml`) `.pre-commit-config.yaml` (lines 1-18)` collapses cleanly
    const dupInput =
      "Hooks (`.pre-commit-config.yaml`) `.pre-commit-config.yaml` (lines 1-18) and *(Source: `README.md` `README.md` (lines 14-33))*.";
    const dupSources = [
      {
        evidence_id: "E8",
        fact_type: "manifest_config",
        file_path: ".pre-commit-config.yaml",
        start_line: 1,
        end_line: 18,
      },
      {
        evidence_id: "E4",
        fact_type: "doc_section",
        file_path: "README.md",
        start_line: 14,
        end_line: 33,
      },
    ];
    const dupOut = linkifyInlineCitations(dupInput, "repo-doc", dupSources);
    assert.equal(
      (dupOut.match(/\.pre-commit-config\.yaml/g) || []).length,
      2 // label + URL param once
    );
    assert.equal(
      (dupOut.match(/README\.md/g) || []).length,
      2 // label + URL param once
    );
    assert.ok(dupOut.includes("&start=1&end=18)"));
    assert.ok(dupOut.includes("&start=14&end=33)"));
  });
});
