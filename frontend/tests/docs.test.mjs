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

  it("prepares clean normalized Markdown for README.md download", () => {
    const exported = prepareReadmeExportContent("# Title\r\n\r\nBody text\r\n");
    assert.equal(exported, "# Title\n\nBody text\n");
    assert.equal(slugifyHeading("Installation & Requirements"), "installation-requirements");
  });
});
