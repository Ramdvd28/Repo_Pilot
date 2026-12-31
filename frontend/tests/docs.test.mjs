import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { createRequire } from "node:module";
import path from "node:path";

const require = createRequire(import.meta.url);
const React = require("react");
const ReactDOMServer = require("react-dom/server");

const docsModulePath = process.env.DOCS_MODULE_PATH;
const markdownModulePath = process.env.MARKDOWN_RENDERER_MODULE_PATH;

if (!docsModulePath || !markdownModulePath) {
  throw new Error(
    "DOCS_MODULE_PATH and MARKDOWN_RENDERER_MODULE_PATH must be set (run via `npm test`)."
  );
}

const {
  slugifyHeading,
  resolveTocSections,
  buildValidatedDocSources,
  prepareReadmeExportContent,
} = require(path.resolve(docsModulePath));
const { MarkdownRenderer } = require(path.resolve(markdownModulePath));

function renderMarkdown(props) {
  return ReactDOMServer.renderToStaticMarkup(
    React.createElement(MarkdownRenderer, props)
  );
}

describe("Documentation Generator v2 TOC, citations, and Markdown export", () => {
  it("extracts TOC sections while skipping fenced code blocks and generates matching heading IDs", () => {
    const md = [
      "# MarkupSafe — Technical Documentation",
      "",
      "## Overview",
      "",
      "Escaping helper in `src/markupsafe/__init__.py` (lines 1-60).",
      "",
      "```markdown",
      "## Fake Heading Inside Code Block",
      "```",
      "",
      "## Public API Reference",
      "",
      "### Class Markup",
      "",
      "## Overview",
    ].join("\n");

    const sections = resolveTocSections(md, []);
    assert.deepEqual(sections, [
      { id: "overview", title: "Overview" },
      { id: "public-api-reference", title: "Public API Reference" },
      { id: "overview-2", title: "Overview" },
    ]);

    const html = renderMarkdown({
      content: md,
      repoId: "repo-ms",
      sources: [
        {
          file_path: "src/markupsafe/__init__.py",
          start_line: 1,
          end_line: 60,
          language: "python",
        },
      ],
    });

    assert.match(html, /<h2 id="overview"/);
    assert.match(html, /<h2 id="public-api-reference"/);
    assert.match(html, /<h2 id="overview-2"/);
    assert.doesNotMatch(html, /id="fake-heading-inside-code-block"/);
    assert.match(
      html,
      /<a[^>]*href="\/repo\/repo-ms\/files\?path=src%2Fmarkupsafe%2F__init__\.py&amp;start=1&amp;end=60"/
    );
  });

  it("validates source deep links and rejects unsafe paths", () => {
    const validated = buildValidatedDocSources("repo-1", [
      {
        file_path: "src/markupsafe/__init__.py",
        start_line: 190,
        end_line: 205,
        symbol_name: "Markup.unescape",
      },
      {
        file_path: "src/markupsafe/__init__.py",
        start_line: 190,
        end_line: 205,
        symbol_name: "Markup.unescape",
      },
      {
        file_path: "../secrets.txt",
        start_line: 1,
        end_line: 10,
      },
      {
        file_path: "https://evil.example.com/a.py",
        start_line: 1,
        end_line: 5,
      },
    ]);

    assert.equal(validated.length, 1);
    assert.equal(
      validated[0].url,
      "/repo/repo-1/files?path=src%2Fmarkupsafe%2F__init__.py&start=190&end=205"
    );
    assert.equal(validated[0].label, "src/markupsafe/__init__.py (lines 190–205)");
  });

  it("prepares portable README.md with GitHub commit-SHA or branch links without fabricating SHAs", () => {
    const sources = [
      {
        file_path: "src/markupsafe/__init__.py",
        start_line: 188,
        end_line: 197,
        symbol_name: "Markup.unescape",
      },
      {
        file_path: "pyproject.toml",
        start_line: 19,
        end_line: 19,
        symbol_name: "requires-python",
      },
    ];
    const md = [
      "# MarkupSafe",
      "",
      "Method `src/markupsafe/__init__.py` (lines 188-197) and fake `src/ghost.py` (lines 1-5).",
      "",
      "Also `pyproject.toml` (line 19) and internal [`Markup.unescape`](/repo/r1/files?path=src%2Fmarkupsafe%2F__init__.py&start=188&end=197).",
      "",
      "```python",
      "# Keep `src/markupsafe/__init__.py` (lines 188-197) literal inside code blocks",
      "```",
    ].join("\n");

    const commitSha = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678";
    const withSha = prepareReadmeExportContent(md, {
      owner: "pallets",
      name: "markupsafe",
      defaultBranch: "main",
      commitSha,
      sources,
    });

    assert.ok(
      withSha.includes(
        `https://github.com/pallets/markupsafe/blob/${commitSha}/src/markupsafe/__init__.py#L188-L197`
      )
    );
    assert.ok(
      withSha.includes(
        `https://github.com/pallets/markupsafe/blob/${commitSha}/pyproject.toml#L19`
      )
    );
    // Unverified citation stays plain text; code block untouched; no /repo/r1/files left
    assert.ok(!withSha.includes("github.com/pallets/markupsafe/blob/main/src/ghost.py"));
    assert.ok(!withSha.includes("/repo/r1/files"));
    assert.ok(
      withSha.includes("# Keep `src/markupsafe/__init__.py` (lines 188-197) literal inside code blocks")
    );

    // Invalid commit SHA falls back cleanly to defaultBranch (never fabricates SHA)
    const fallbackBranch = prepareReadmeExportContent(md, {
      owner: "pallets",
      name: "markupsafe",
      defaultBranch: "main",
      commitSha: "deadbeef", // invalid short/indexed hash
      sources,
    });
    assert.ok(
      fallbackBranch.includes(
        "https://github.com/pallets/markupsafe/blob/main/src/markupsafe/__init__.py#L188-L197"
      )
    );
    assert.ok(!fallbackBranch.includes("deadbeef"));

    // Plain call preserves normalization
    const plain = prepareReadmeExportContent("# Title\r\n\r\nBody text\r\n");
    assert.equal(plain, "# Title\n\nBody text\n");
    assert.equal(slugifyHeading("Installation & Requirements"), "installation-requirements");
  });

  it("links generic entrypoint paths without unrelated symbol line ranges and strips unresolved placeholders in exports", () => {
    const sources = [
      {
        evidence_id: "E1",
        fact_type: "entrypoint",
        file_path: "src/markupsafe/__init__.py",
        start_line: 1,
        end_line: 389,
        symbol_name: "entrypoint",
      },
      {
        evidence_id: "E22",
        fact_type: "class",
        file_path: "src/markupsafe/__init__.py",
        start_line: 84,
        end_line: 339,
        symbol_name: "Markup",
      },
    ];

    const md = [
      "# MarkupSafe",
      "",
      "- **Entrypoint:** `src/markupsafe/__init__.py` (package) [E22, E56, E57, E58]",
      "- Class `Markup` is implemented in `src/markupsafe/__init__.py` (lines 84-339).",
      "",
      "```python",
      "# Literal inside fenced code block remains intact: [E22, E56]",
      "```",
    ].join("\n");

    // 1. In-app MarkdownRenderer: generic entrypoint links cleanly to file without ?start=84&end=339
    const html = renderMarkdown({
      content: md,
      repoId: "repo-ms",
      sources,
    });
    assert.match(
      html,
      /href="\/repo\/repo-ms\/files\?path=src%2Fmarkupsafe%2F__init__\.py"/
    );
    assert.match(
      html,
      /href="\/repo\/repo-ms\/files\?path=src%2Fmarkupsafe%2F__init__\.py&amp;start=84&amp;end=339"/
    );

    // 2. Source References sidebar: generic entrypoint omits "(line 1)"
    const sidebar = buildValidatedDocSources("repo-ms", sources);
    assert.equal(sidebar[0].url, "/repo/repo-ms/files?path=src%2Fmarkupsafe%2F__init__.py");
    assert.equal(sidebar[0].label, "src/markupsafe/__init__.py");
    assert.equal(
      sidebar[1].url,
      "/repo/repo-ms/files?path=src%2Fmarkupsafe%2F__init__.py&start=84&end=339"
    );

    // 3. Portable README export strips leftover [E#] placeholders outside code blocks and emits clean GitHub URLs
    const exported = prepareReadmeExportContent(md, {
      owner: "pallets",
      name: "markupsafe",
      defaultBranch: "main",
      sources,
    });
    assert.ok(!exported.includes("[E22, E56, E57, E58]"));
    assert.ok(exported.includes("# Literal inside fenced code block remains intact: [E22, E56]"));
    assert.ok(
      exported.includes(
        "https://github.com/pallets/markupsafe/blob/main/src/markupsafe/__init__.py)"
      )
    );
    assert.ok(
      exported.includes(
        "https://github.com/pallets/markupsafe/blob/main/src/markupsafe/__init__.py#L84-L339)"
      )
    );
  });

  it("omits arbitrary line numbers on bare doc filenames and collapses duplicate adjacent links in README export", () => {
    const sources = [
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
      {
        evidence_id: "E4",
        fact_type: "doc_section",
        file_path: "README.md",
        start_line: 14,
        end_line: 33,
      },
    ];

    const md = [
      "# MarkupSafe",
      "",
      "Options in `pyproject.toml` target tests `pyproject.toml` (lines 66-74).",
      "",
      "*(Source: `README.md` `README.md` (lines 14-33))*",
    ].join("\n");

    const exported = prepareReadmeExportContent(md, {
      owner: "pallets",
      name: "markupsafe",
      defaultBranch: "main",
      sources,
    });

    // Bare `pyproject.toml` links without #L19
    assert.ok(
      exported.includes(
        "[`pyproject.toml`](https://github.com/pallets/markupsafe/blob/main/pyproject.toml)"
      )
    );
    assert.ok(!exported.includes("#L19"));
    // Explicit citation retains #L66-L74
    assert.ok(
      exported.includes(
        "[`pyproject.toml` (lines 66-74)](https://github.com/pallets/markupsafe/blob/main/pyproject.toml#L66-L74)"
      )
    );
    // Duplicate adjacent README.md collapses to one link
    assert.equal(
      (exported.match(/https:\/\/github\.com\/pallets\/markupsafe\/blob\/main\/README\.md/g) || []).length,
      1
    );
    assert.ok(
      exported.includes(
        "[`README.md` (lines 14-33)](https://github.com/pallets/markupsafe/blob/main/README.md#L14-L33)"
      )
    );
  });

  it("strips legacy backticked/ranged placeholders and internal prompt labels in UI rendering and README exports while preserving links and code", () => {
    const messy = [
      "# FastAPI",
      "",
      "Overview [Identity] (`fastapi/applications.py`) [\\u200bE1], [`E98`] and [`E110`-`E111`].",
      "Ranges [E27-E55], [E1–E4], and [E1, E3-E5] [TESTING_INSTALL_EXAMPLES] [MANIFESTS_AND_RUNTIME] [EXCERPTS] [implicit from repository].",
      "Keep [Official Site](https://fastapi.tiangolo.com) and `[project.dependencies]` intact.",
      "",
      "```python",
      "# Literal inside fenced code block:",
      "tokens = ['[`E98`]', '[E27-E55]', '[EXCERPTS]']",
      "```",
    ].join("\n");

    const html = renderMarkdown({
      content: messy,
      repoId: "repo-fa",
      stripInternalArtifacts: true,
      sources: [
        {
          fact_type: "class",
          file_path: "fastapi/applications.py",
          start_line: 54,
          end_line: 100,
        },
      ],
    });
    const htmlOutsideCode = html.replace(/<code[\s\S]*?<\/code>/g, "");
    assert.ok(!html.includes("[Identity]"));
    assert.ok(!html.includes("[TESTING_INSTALL_EXAMPLES]"));
    assert.ok(!html.includes("[MANIFESTS_AND_RUNTIME]"));
    assert.ok(!html.includes("[implicit from repository]"));
    assert.ok(!htmlOutsideCode.includes("E98"));
    assert.ok(!htmlOutsideCode.includes("E110"));
    assert.ok(!htmlOutsideCode.includes("E27-E55"));
    assert.ok(!htmlOutsideCode.includes("E3-E5"));
    assert.ok(html.includes("https://fastapi.tiangolo.com"));
    assert.ok(html.includes("[&#x27;[`E98`]&#x27;, &#x27;[E27-E55]&#x27;, &#x27;[EXCERPTS]&#x27;]") || html.includes("[E27-E55]"));

    const exported = prepareReadmeExportContent(messy, {
      owner: "fastapi",
      name: "fastapi",
      defaultBranch: "main",
      sources: [
        {
          fact_type: "class",
          file_path: "fastapi/applications.py",
          start_line: 54,
          end_line: 100,
        },
      ],
    });
    const exportNonCode = exported.replace(/```[\s\S]*?```/g, "");
    for (const bad of ["E98", "E110", "E27-E55", "E1–E4", "E3-E5", "TESTING_INSTALL_EXAMPLES", "MANIFESTS_AND_RUNTIME", "EXCERPTS", "[Identity]", "implicit from repository"]) {
      assert.ok(!exportNonCode.includes(bad), `Unexpected leaked token in export: ${bad}`);
    }
    assert.ok(exported.includes("[Official Site](https://fastapi.tiangolo.com)"));
    assert.ok(exported.includes("`[project.dependencies]`"));
    assert.ok(exported.includes("tokens = ['[`E98`]', '[E27-E55]', '[EXCERPTS]']"));
  });
});
