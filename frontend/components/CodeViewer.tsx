"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Editor, { type OnMount } from "@monaco-editor/react";
import { Check, Copy, FileCode, Layers } from "lucide-react";
import { clampLineRange } from "@/lib/citations";

type MonacoEditorInstance = Parameters<OnMount>[0];
type MonacoNamespace = Parameters<OnMount>[1];
type DecorationsCollection = ReturnType<MonacoEditorInstance["createDecorationsCollection"]>;

interface CodeViewerProps {
  filePath: string;
  language?: string;
  content: string;
  readOnly?: boolean;
  startLine?: number | null;
  endLine?: number | null;
}

const MONACO_LANGUAGE_MAP: Record<string, string> = {
  Python: "python",
  TypeScript: "typescript",
  JavaScript: "javascript",
  Go: "go",
  Rust: "rust",
  Java: "java",
  "C++": "cpp",
  C: "c",
  "C#": "csharp",
  HTML: "html",
  CSS: "css",
  JSON: "json",
  Markdown: "markdown",
  SQL: "sql",
  Shell: "shell",
  YAML: "yaml",
  Dockerfile: "dockerfile",
};

export function CodeViewer({
  filePath,
  language,
  content,
  startLine,
  endLine,
}: CodeViewerProps) {
  const [copied, setCopied] = useState(false);
  const editorRef = useRef<MonacoEditorInstance | null>(null);
  const monacoRef = useRef<MonacoNamespace | null>(null);
  const decorationsRef = useRef<DecorationsCollection | null>(null);

  const monacoLang = (language && MONACO_LANGUAGE_MAP[language]) || "plaintext";
  const lineCount = content ? content.split("\n").length : 0;
  const clampedRange = clampLineRange(startLine, endLine, lineCount);

  const applyHighlightAndScroll = useCallback(() => {
    const editor = editorRef.current;
    const monaco = monacoRef.current;
    if (!editor || !monaco) return;

    decorationsRef.current?.clear();
    decorationsRef.current = null;

    const model = editor.getModel();
    const totalLines = model ? model.getLineCount() : lineCount;
    const range = clampLineRange(startLine, endLine, totalLines);
    if (!range) return;

    decorationsRef.current = editor.createDecorationsCollection([
      {
        range: new monaco.Range(range.startLine, 1, range.endLine, 1),
        options: {
          isWholeLine: true,
          className: "monaco-cited-line",
          linesDecorationsClassName: "monaco-cited-line-gutter",
        },
      },
    ]);

    editor.revealLineInCenter(range.startLine);
    editor.setPosition({ lineNumber: range.startLine, column: 1 });
  }, [startLine, endLine, lineCount]);

  const handleEditorMount: OnMount = useCallback(
    (editor, monaco) => {
      editorRef.current = editor;
      monacoRef.current = monaco;
      applyHighlightAndScroll();
    },
    [applyHighlightAndScroll]
  );

  useEffect(() => {
    applyHighlightAndScroll();
  }, [applyHighlightAndScroll, filePath, content]);

  useEffect(() => {
    return () => {
      decorationsRef.current?.clear();
      decorationsRef.current = null;
    };
  }, []);

  const handleCopy = () => {
    navigator.clipboard.writeText(content);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div className="flex flex-col h-full bg-surface/90 border border-border rounded-2xl overflow-hidden shadow-xl">
      {/* Header bar */}
      <div className="flex items-center justify-between px-4 py-3 bg-gray-900/90 border-b border-border/80 text-xs">
        <div className="flex items-center gap-2 text-gray-300 font-mono truncate">
          <FileCode className="w-4 h-4 text-cyan-400 shrink-0" />
          <span className="font-semibold text-white truncate">{filePath}</span>
        </div>

        <div className="flex items-center gap-3 shrink-0">
          {clampedRange && (
            <span className="px-2 py-0.5 rounded bg-cyan-500/15 border border-cyan-500/30 text-cyan-300 font-mono font-medium">
              {clampedRange.startLine === clampedRange.endLine
                ? `Line ${clampedRange.startLine}`
                : `Lines ${clampedRange.startLine}–${clampedRange.endLine}`}
            </span>
          )}
          {language && (
            <span className="px-2 py-0.5 rounded bg-blue-500/10 text-cyan-300 border border-cyan-500/20 font-mono font-medium">
              {language}
            </span>
          )}
          <span className="text-gray-500 font-mono">{lineCount} lines</span>
          <button
            onClick={handleCopy}
            className="p-1.5 rounded-lg bg-gray-800 hover:bg-gray-700 text-gray-300 hover:text-white transition-colors flex items-center gap-1 text-xs"
            title="Copy code"
          >
            {copied ? (
              <>
                <Check className="w-3.5 h-3.5 text-emerald-400" />
                <span className="text-emerald-400">Copied</span>
              </>
            ) : (
              <>
                <Copy className="w-3.5 h-3.5" />
                <span>Copy</span>
              </>
            )}
          </button>
        </div>
      </div>

      {/* Editor Body */}
      <div className="flex-1 min-h-[500px]">
        <Editor
          height="100%"
          language={monacoLang}
          value={content}
          theme="vs-dark"
          onMount={handleEditorMount}
          options={{
            readOnly: true,
            minimap: { enabled: true },
            fontSize: 13,
            lineNumbers: "on",
            scrollBeyondLastLine: false,
            wordWrap: "on",
            automaticLayout: true,
            padding: { top: 12, bottom: 12 },
            fontFamily: "Fira Code, Menlo, Monaco, 'Courier New', monospace",
          }}
        />
      </div>
    </div>
  );
}
