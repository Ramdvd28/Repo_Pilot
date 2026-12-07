import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { createRequire } from "node:module";
import path from "node:path";

const require = createRequire(import.meta.url);
const React = require("react");
const ReactDOMServer = require("react-dom/server");

const markdownModulePath = process.env.MARKDOWN_RENDERER_MODULE_PATH;
const securityCardModulePath = process.env.SECURITY_CARD_MODULE_PATH;

if (!markdownModulePath || !securityCardModulePath) {
  throw new Error(
    "MARKDOWN_RENDERER_MODULE_PATH and SECURITY_CARD_MODULE_PATH must be set (run tests via `npm test`)."
  );
}

const { MarkdownRenderer, sanitizeHref, sanitizeImageSrc } = require(
  path.resolve(markdownModulePath)
);
const { SecurityFindingCard } = require(path.resolve(securityCardModulePath));

function renderMarkdown(props) {
  return ReactDOMServer.renderToStaticMarkup(
    React.createElement(MarkdownRenderer, props)
  );
}

describe("MarkdownRenderer AI remediation formatting & syntax highlighting", () => {
  it("renders bold headings, lists, inline code, and syntax-highlighted JavaScript blocks", () => {
    const content = [
      "### Remediation Steps",
      "",
      "**Vulnerable Pattern:** Using `eval(userInput)` executes arbitrary code.",
      "",
      "```javascript",
      "const safeResult = JSON.parse(userInput);",
      "return safeResult;",
      "```",
      "",
      "- Validate schema inputs",
      "- Never call `eval`",
    ].join("\n");

    const html = renderMarkdown({ content, compact: true });

    assert.match(html, /<h3[^>]*>Remediation Steps<\/h3>/);
    assert.match(html, /<strong[^>]*>Vulnerable Pattern:<\/strong>/);
    assert.ok(!html.includes("**Vulnerable Pattern:**"));
    assert.ok(!html.includes("```javascript"));
    assert.match(html, /<code[^>]*>eval\(userInput\)<\/code>/);
    assert.match(html, /<ul[^>]*>/);
    assert.match(html, /JSON/);
    assert.match(html, /parse/);
  });

  it("renders GFM tables, KaTeX math, HTTPS external links, and clickable internal citations", () => {
    const content = [
      "See `src/markupsafe/__init__.py` lines 45–47 and [Pallets Docs](https://palletsprojects.com).",
      "",
      "| Check | Status |",
      "|---|---|",
      "| Sanitization | Enabled |",
      "",
      "Inline math $E = mc^2$.",
    ].join("\n");

    const html = renderMarkdown({
      content,
      compact: true,
      repoId: "repo-1",
      sources: [
        {
          file_path: "src/markupsafe/__init__.py",
          start_line: 1,
          end_line: 60,
          language: "python",
        },
      ],
    });

    assert.match(
      html,
      /<a[^>]*href="\/repo\/repo-1\/files\?path=src%2Fmarkupsafe%2F__init__\.py&amp;start=45&amp;end=47"[^>]*><code[^>]*>src\/markupsafe\/__init__\.py<\/code> lines 45–47<\/a>/
    );
    assert.match(
      html,
      /<a[^>]*href="https:\/\/palletsprojects\.com\/?"[^>]*target="_blank"[^>]*rel="noopener noreferrer"[^>]*>Pallets Docs<\/a>/
    );
    assert.match(html, /<table[^>]*>/);
    assert.match(html, /<th[^>]*>Check<\/th>/);
    assert.match(html, /<td[^>]*>Sanitization<\/td>/);
    assert.match(html, /class="katex"/);
  });
});

describe("MarkdownRenderer XSS, unsafe HTML, and dangerous URL protection", () => {
  it("sanitizes href and img src URL helpers strictly", () => {
    assert.equal(sanitizeHref("/repo/123/files?path=a.py"), "/repo/123/files?path=a.py");
    assert.equal(sanitizeHref("https://example.com/docs"), "https://example.com/docs");
    assert.equal(sanitizeHref("javascript:alert(1)"), null);
    assert.equal(sanitizeHref("DATA:text/html,<script>alert(1)</script>"), null);
    assert.equal(sanitizeHref("vbscript:msgbox(1)"), null);
    assert.equal(sanitizeHref("//evil.example.com/phish"), null);

    assert.equal(sanitizeImageSrc("https://example.com/badge.png"), "https://example.com/badge.png");
    assert.equal(sanitizeImageSrc("http://example.com/badge.png"), null);
    assert.equal(sanitizeImageSrc("javascript:alert(1)"), null);
    assert.equal(sanitizeImageSrc("data:image/svg+xml,<svg onload=alert(1)>"), null);
    assert.equal(sanitizeImageSrc("//evil.example.com/img.png"), null);
  });

  it("blocks script tags, event handlers, raw HTML, and dangerous link/image URLs", () => {
    const content = [
      "<script>alert('xss')</script>",
      "",
      '<img src="x" onerror="alert(1)" />',
      "",
      '<svg onload="alert(1)"></svg>',
      "",
      '<iframe src="https://evil.example.com"></iframe>',
      "",
      "[Click XSS](javascript:alert(1))",
      "",
      "[Data XSS](data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==)",
      "",
      "![Bad Image](javascript:alert(1))",
      "",
      "![Bad HTTP Image](http://insecure.example.com/a.png)",
      "",
      "![Good Image](https://example.com/safe.png)",
    ].join("\n");

    const html = renderMarkdown({ content });

    assert.doesNotMatch(html, /<script\b/i);
    assert.doesNotMatch(html, /<iframe\b/i);
    assert.doesNotMatch(html, /<svg\b/i);
    assert.doesNotMatch(html, /\sonerror=/i);
    assert.doesNotMatch(html, /\sonload=/i);
    assert.doesNotMatch(html, /href="javascript:/i);
    assert.doesNotMatch(html, /href="data:/i);
    assert.doesNotMatch(html, /src="javascript:/i);
    assert.doesNotMatch(html, /src="http:\/\//i);
    assert.match(html, /<span[^>]*title="Blocked unsafe link"[^>]*>Click XSS<\/span>/);
    assert.match(html, /<img[^>]*src="https:\/\/example\.com\/safe\.png"/);
  });
});

describe("SecurityFindingCard Markdown integration", () => {
  it("renders AI remediation explanation through MarkdownRenderer instead of plain text", () => {
    const html = ReactDOMServer.renderToStaticMarkup(
      React.createElement(SecurityFindingCard, {
        defaultExpanded: true,
        finding: {
          id: "f-1",
          rule_id: "BANDIT-B102-UNSAFE-EXEC-EVAL",
          tool_name: "Built-in Static Rules",
          severity: "critical",
          file_path: "src/app.js",
          line_number: 12,
          description: "Use of eval() can allow arbitrary code execution.",
          ai_explanation:
            "**Issue:** Calling `eval()` executes untrusted input.\n\n```javascript\nJSON.parse(payload);\n```",
        },
      })
    );

    assert.match(html, /class="markdown-body /);
    assert.match(html, /<strong[^>]*>Issue:<\/strong>/);
    assert.ok(!html.includes("**Issue:**"));
    assert.ok(!html.includes("```javascript"));
    assert.match(html, /JSON/);
  });
});
