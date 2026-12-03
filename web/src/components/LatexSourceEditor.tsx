"use client";

import Editor, { loader } from "@monaco-editor/react";
import * as monaco from "monaco-editor/editor/editor.api";
import { useEffect, useRef, useState } from "react";

const LANGUAGE_ID = "latex";
const MARKER_OWNER = "researchos-latex";

export type LatexDiagnostic = {
  rule: string;
  severity: "error" | "warning";
  line: number;
  column: number;
  message: string;
};

/** Imperative surface the writing panel uses for the completion palettes. */
export type LatexEditorHandle = {
  insertText: (text: string) => void;
  reveal: (line: number, column: number) => void;
};

type Props = {
  value: string;
  onChange: (value: string) => void;
  diagnostics: LatexDiagnostic[];
  onReady: (handle: LatexEditorHandle | null) => void;
};

/**
 * Monaco does not ship a LaTeX grammar, so register a "latex" language id with a small,
 * deterministic Monarch tokenizer. It only colours the source; it never executes TeX.
 */
const LATEX_TOKENS: monaco.languages.IMonarchLanguage = {
  defaultToken: "",
  tokenPostfix: ".latex",
  tokenizer: {
    root: [
      [/%.*$/, "comment"],
      [
        /\\(begin|end)(\s*)(\{)([^}]*)(\})/,
        ["keyword", "", "delimiter.curly", "type.identifier", "delimiter.curly"],
      ],
      [/\\[a-zA-Z@]+/, "keyword"],
      [/\\[^a-zA-Z@]/, "string.escape"],
      [/\$\$/, { token: "string.math", next: "@displayMath" }],
      [/\$/, { token: "string.math", next: "@inlineMath" }],
      [/[{}]/, "delimiter.curly"],
      [/[[\]]/, "delimiter.square"],
      [/\d+(?:\.\d+)?/, "number"],
      [/[&~^_]/, "operator"],
      [/[A-Za-z]+/, ""],
      [/\s+/, "white"],
    ],
    inlineMath: [
      [/[^$]+/, "string.math"],
      [/\$/, { token: "string.math", next: "@pop" }],
    ],
    displayMath: [
      [/[^$]+/, "string.math"],
      [/\$\$/, { token: "string.math", next: "@pop" }],
    ],
  },
};

function registerLatexLanguage() {
  if (monaco.languages.getLanguages().some((language) => language.id === LANGUAGE_ID)) {
    return;
  }
  monaco.languages.register({
    id: LANGUAGE_ID,
    extensions: [".tex", ".latex", ".ltx"],
    aliases: ["LaTeX", "latex"],
  });
  monaco.languages.setLanguageConfiguration(LANGUAGE_ID, {
    comments: { lineComment: "%" },
    brackets: [
      ["{", "}"],
      ["[", "]"],
      ["(", ")"],
    ],
    autoClosingPairs: [
      { open: "{", close: "}" },
      { open: "[", close: "]" },
      { open: "(", close: ")" },
      { open: "$", close: "$" },
    ],
    surroundingPairs: [
      { open: "{", close: "}" },
      { open: "[", close: "]" },
      { open: "(", close: ")" },
      { open: "$", close: "$" },
    ],
  });
  monaco.languages.setMonarchTokensProvider(LANGUAGE_ID, LATEX_TOKENS);
}

function installLocalWorker() {
  if (typeof window === "undefined") {
    return;
  }
  const target = globalThis as typeof globalThis & {
    MonacoEnvironment?: { getWorker?: (workerId: string, label: string) => Worker };
  };
  if (target.MonacoEnvironment?.getWorker) {
    return;
  }
  target.MonacoEnvironment = {
    ...(target.MonacoEnvironment ?? {}),
    // Bundled next to the app: no CDN and no external asset path.
    getWorker: () =>
      new Worker(new URL("../lib/monaco.worker.ts", import.meta.url), { type: "module" }),
  };
}

// Use the locally installed Monaco build instead of the loader's default CDN. This module is
// imported with `ssr: false`, so these browser-only side effects never run on the server.
loader.config({ monaco });
registerLatexLanguage();
installLocalWorker();

function toMarker(
  model: monaco.editor.ITextModel,
  item: LatexDiagnostic,
): monaco.editor.IMarkerData {
  const line = Math.min(Math.max(1, item.line), model.getLineCount());
  const maxColumn = model.getLineMaxColumn(line);
  const column = Math.min(Math.max(1, item.column), maxColumn);
  return {
    severity:
      item.severity === "error" ? monaco.MarkerSeverity.Error : monaco.MarkerSeverity.Warning,
    message: item.message,
    code: item.rule,
    source: "ResearchOS LaTeX",
    startLineNumber: line,
    startColumn: column,
    endLineNumber: line,
    endColumn: Math.min(column + 1, maxColumn),
  };
}

export default function LatexSourceEditor({ value, onChange, diagnostics, onReady }: Props) {
  const editorRef = useRef<monaco.editor.IStandaloneCodeEditor | null>(null);
  const [mounted, setMounted] = useState(false);
  const onReadyRef = useRef(onReady);
  onReadyRef.current = onReady;

  function insertText(text: string) {
    const editor = editorRef.current;
    if (!editor) {
      return;
    }
    const selection = editor.getSelection() ?? new monaco.Selection(1, 1, 1, 1);
    editor.executeEdits(MARKER_OWNER, [{ range: selection, text, forceMoveMarkers: true }]);
    editor.pushUndoStop();
    editor.focus();
  }

  function reveal(line: number, column: number) {
    const editor = editorRef.current;
    const model = editor?.getModel();
    if (!editor || !model) {
      return;
    }
    const targetLine = Math.min(Math.max(1, line), model.getLineCount());
    const targetColumn = Math.min(Math.max(1, column), model.getLineMaxColumn(targetLine));
    const position = { lineNumber: targetLine, column: targetColumn };
    editor.revealPositionInCenter(position);
    editor.setPosition(position);
    editor.focus();
  }

  function handleMount(editor: monaco.editor.IStandaloneCodeEditor) {
    editorRef.current = editor;
    setMounted(true);
    onReadyRef.current({ insertText, reveal });
  }

  // The lint endpoint contract (1-based line/column + severity) maps directly onto markers.
  useEffect(() => {
    const model = editorRef.current?.getModel();
    if (!model || !mounted) {
      return;
    }
    monaco.editor.setModelMarkers(
      model,
      MARKER_OWNER,
      diagnostics.map((item) => toMarker(model, item)),
    );
  }, [diagnostics, mounted]);

  useEffect(
    () => () => {
      onReadyRef.current(null);
    },
    [],
  );

  return <Editor
    height={340}
    language={LANGUAGE_ID}
    theme="light"
    value={value}
    onChange={(next) => onChange(next ?? "")}
    onMount={handleMount}
    loading={<p className="muted small" data-testid="latex-editor-loading">正在加载 Monaco 编辑器…</p>}
    options={{
      ariaLabel: "LaTeX 源文件",
      automaticLayout: true,
      minimap: { enabled: false },
      fontSize: 13,
      lineNumbers: "on",
      wordWrap: "on",
      scrollBeyondLastLine: false,
      tabSize: 2,
      insertSpaces: true,
      renderWhitespace: "selection",
      fixedOverflowWidgets: true,
      quickSuggestions: false,
      suggestOnTriggerCharacters: false,
      wordBasedSuggestions: "off",
      unicodeHighlight: { ambiguousCharacters: false },
    }}
  />;
}
