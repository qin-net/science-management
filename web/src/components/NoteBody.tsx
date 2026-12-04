"use client";

import {
  type ClipboardEvent,
  type KeyboardEvent,
  type ReactNode,
  useEffect,
  useRef,
  useState,
} from "react";

import type { NoteBodyFormat } from "@/lib/types";

const MAX_LENGTH = 20000;
const INLINE = /`([^`\n]+)`|(?<!\*)\*\*([^*\n]+)\*\*(?!\*)|(?<!\*)\*([^*\n]+)\*(?!\*)/g;
const HEADING = /^(#{1,6})\s+(.*)$/;
const BULLET = /^-\s+(.*)$/;

function inline(text: string): ReactNode[] {
  // This subset only produces fixed React elements. Unmatched markup stays in text nodes.
  const nodes: ReactNode[] = [];
  let position = 0;
  for (const match of text.matchAll(INLINE)) {
    const [token, code, bold, emphasis] = match;
    const offset = match.index;
    nodes.push(text.slice(position, offset));
    if (code !== undefined) {
      nodes.push(<code key={offset}>{code}</code>);
    } else if (bold !== undefined) {
      nodes.push(<strong key={offset}>{bold}</strong>);
    } else {
      nodes.push(<em key={offset}>{emphasis}</em>);
    }
    position = offset + token.length;
  }
  nodes.push(text.slice(position));
  return nodes;
}

function markdown(body: string): ReactNode[] {
  const blocks: { kind: "list" | "text" | "heading"; level?: number; lines: string[] }[] = [];
  for (const line of body.split("\n")) {
    const heading = HEADING.exec(line);
    const bullet = BULLET.exec(line);
    const kind = bullet ? "list" : heading ? "heading" : "text";
    const level = heading ? heading[1].length : undefined;
    const text = bullet ? bullet[1] : heading ? heading[2] : line;
    const previous = blocks.at(-1);
    if (previous?.kind === kind && previous.level === level) {
      previous.lines.push(text);
    } else {
      blocks.push({ kind, level, lines: [text] });
    }
  }
  return blocks.map(({ kind, level, lines }, index) => {
    if (kind === "list") {
      return (
        <ul key={index}>
          {lines.map((line, item) => <li key={item}>{inline(line)}</li>)}
        </ul>
      );
    }
    if (kind === "heading") {
      const Tag = (`h${Math.min(6, Math.max(1, level ?? 2))}` as "h1" | "h2" | "h3"
        | "h4" | "h5" | "h6");
      return <Tag key={index}>{inline(lines.join("\n"))}</Tag>;
    }
    return <div key={index}>{inline(lines.join("\n"))}</div>;
  });
}

export function NoteBody({
  body,
  format,
  testId,
}: {
  body: string;
  format: NoteBodyFormat;
  testId?: string;
}) {
  return (
    <div className="note-body" data-testid={testId}>
      {format === "markdown" ? markdown(body) : body}
    </div>
  );
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function inlineHtml(text: string): string {
  // Escape everything first, then wrap only the fixed subset. User HTML never becomes markup.
  let html = "";
  let position = 0;
  for (const match of text.matchAll(INLINE)) {
    const [token, code, bold, emphasis] = match;
    const offset = match.index;
    html += escapeHtml(text.slice(position, offset));
    if (code !== undefined) {
      html += `<code>${escapeHtml(code)}</code>`;
    } else if (bold !== undefined) {
      html += `<strong>${escapeHtml(bold)}</strong>`;
    } else {
      html += `<em>${escapeHtml(emphasis ?? "")}</em>`;
    }
    position = offset + token.length;
  }
  html += escapeHtml(text.slice(position));
  return html;
}

/** Convert stored Markdown into a safe editable DOM. Headings use `# ` lines. */
function markdownToHtml(body: string): string {
  const output: string[] = [];
  let items: string[] | null = null;
  const flush = () => {
    if (items) {
      output.push(`<ul>${items.map((item) => `<li>${item}</li>`).join("")}</ul>`);
      items = null;
    }
  };
  for (const line of body.split("\n")) {
    const bullet = BULLET.exec(line);
    if (bullet) {
      (items ??= []).push(inlineHtml(bullet[1]));
      continue;
    }
    flush();
    const heading = HEADING.exec(line);
    if (heading) {
      const level = Math.min(6, Math.max(1, heading[1].length));
      output.push(`<h${level}>${inlineHtml(heading[2])}</h${level}>`);
    } else if (line === "") {
      output.push("<div><br></div>");
    } else {
      output.push(`<div>${inlineHtml(line)}</div>`);
    }
  }
  flush();
  return output.join("");
}

function inlineMarkdown(node: Node): string {
  if (node.nodeType === Node.TEXT_NODE) {
    return node.nodeValue ?? "";
  }
  if (!(node instanceof HTMLElement)) {
    return "";
  }
  const inner = Array.from(node.childNodes).map(inlineMarkdown).join("");
  switch (node.tagName) {
    case "STRONG":
    case "B":
      return inner ? `**${inner}**` : "";
    case "EM":
    case "I":
      return inner ? `*${inner}*` : "";
    case "CODE":
      return inner ? `\`${inner}\`` : "";
    case "BR":
      return "\n";
    default:
      return inner;
  }
}

function blockMarkdown(node: Node): string[] {
  if (node.nodeType === Node.TEXT_NODE) {
    return [node.nodeValue ?? ""];
  }
  if (!(node instanceof HTMLElement)) {
    return [];
  }
  if (node.tagName === "UL" || node.tagName === "OL") {
    return Array.from(node.children)
      .filter((child) => child.tagName === "LI")
      .map((child) => `- ${inlineMarkdown(child).trim()}`);
  }
  const heading = /^H([1-6])$/.exec(node.tagName);
  if (heading) {
    return [`${"#".repeat(Number(heading[1]))} ${inlineMarkdown(node).trim()}`];
  }
  return inlineMarkdown(node).split("\n");
}

function htmlToMarkdown(root: HTMLElement): string {
  const lines: string[] = [];
  root.childNodes.forEach((node) => lines.push(...blockMarkdown(node)));
  return lines
    .join("\n")
    .replace(/ /g, " ")
    .replace(/\n{3,}/g, "\n\n")
    .trimEnd();
}

export function NoteBodyEditor({
  body,
  format,
  onBodyChange,
  onFormatChange,
  editing = false,
  disabled,
}: {
  body: string;
  format: NoteBodyFormat;
  onBodyChange: (body: string) => void;
  onFormatChange: (format: NoteBodyFormat) => void;
  editing?: boolean;
  disabled: boolean;
}) {
  const textarea = useRef<HTMLTextAreaElement>(null);
  const editor = useRef<HTMLDivElement>(null);
  const lastEmitted = useRef(body);
  const [mode, setMode] = useState<"rich" | "source">("rich");
  const label = editing ? "编辑笔记" : "笔记内容";

  // Keep the editable DOM in sync with the Markdown value without resetting the caret on every
  // keystroke: after input the serialized DOM already equals `body`, so nothing is rewritten.
  useEffect(() => {
    if (format !== "markdown" || mode !== "rich") {
      return;
    }
    const element = editor.current;
    if (!element) {
      return;
    }
    if (htmlToMarkdown(element) !== body) {
      element.innerHTML = markdownToHtml(body);
    }
    lastEmitted.current = body;
  }, [body, format, mode]);

  function commitRich() {
    const element = editor.current;
    if (!element) {
      return;
    }
    const next = htmlToMarkdown(element);
    if (next.length > MAX_LENGTH) {
      element.innerHTML = markdownToHtml(lastEmitted.current);
      return;
    }
    lastEmitted.current = next;
    onBodyChange(next);
  }

  function exec(command: string, value?: string) {
    if (disabled) {
      return;
    }
    editor.current?.focus();
    document.execCommand(command, false, value);
    commitRich();
  }

  function insertCode() {
    if (disabled) {
      return;
    }
    const selection = window.getSelection();
    if (!selection || selection.rangeCount === 0) {
      return;
    }
    const range = selection.getRangeAt(0);
    const selected = range.toString();
    const code = document.createElement("code");
    code.textContent = selected || "代码";
    range.deleteContents();
    range.insertNode(code);
    const after = document.createRange();
    if (selected) {
      after.setStartAfter(code);
    } else {
      after.selectNodeContents(code);
    }
    after.collapse(!selected);
    selection.removeAllRanges();
    selection.addRange(after);
    editor.current?.focus();
    commitRich();
  }

  function insertMarker(marker: "**" | "*" | "`" | "- ") {
    const input = textarea.current;
    if (!input) {
      return;
    }
    const end = input.selectionEnd;
    let start = input.selectionStart;
    const list = marker === "- ";
    if (list) {
      start = body.slice(0, start).lastIndexOf("\n") + 1;
    }
    const selected = body.slice(start, end);
    const replacement = list
      ? selected.split("\n").map((line) => `${marker}${line}`).join("\n")
      : selected
        ? selected.replace(/[^\n]+/g, (line) => `${marker}${line}${marker}`)
        : `${marker}${marker}`;
    const next = body.slice(0, start) + replacement + body.slice(end);
    if (next.length > MAX_LENGTH) {
      return;
    }
    onBodyChange(next);
    const cursor = selected ? start + replacement.length : start + marker.length;
    requestAnimationFrame(() => {
      if (textarea.current !== input) {
        return;
      }
      input.focus();
      input.setSelectionRange(cursor, cursor);
    });
  }

  function formatSelection(kind: "bold" | "italic" | "code" | "list" | "heading") {
    if (format !== "markdown") {
      return;
    }
    if (mode === "source") {
      if (kind === "heading") {
        const input = textarea.current;
        if (!input) {
          return;
        }
        const start = body.slice(0, input.selectionStart).lastIndexOf("\n") + 1;
        const end = body.indexOf("\n", input.selectionEnd);
        const lineEnd = end < 0 ? body.length : end;
        if (!body.slice(start, lineEnd).startsWith("## ")) {
          const next = `${body.slice(0, start)}## ${body.slice(start)}`;
          if (next.length <= MAX_LENGTH) {
            onBodyChange(next);
          }
        }
        return;
      }
      insertMarker(
        kind === "bold" ? "**" : kind === "italic" ? "*" : kind === "code" ? "`" : "- ",
      );
      return;
    }
    if (kind === "bold") {
      exec("bold");
    } else if (kind === "italic") {
      exec("italic");
    } else if (kind === "code") {
      insertCode();
    } else if (kind === "list") {
      exec("insertUnorderedList");
    } else {
      exec("formatBlock", "h2");
    }
  }

  function onRichKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (!(event.metaKey || event.ctrlKey)) {
      return;
    }
    const key = event.key.toLowerCase();
    if (key === "b" || key === "i") {
      event.preventDefault();
      exec(key === "b" ? "bold" : "italic");
    }
  }

  function onRichPaste(event: ClipboardEvent<HTMLDivElement>) {
    // Paste text only; pasted HTML must never become live markup or event attributes.
    event.preventDefault();
    const text = event.clipboardData.getData("text/plain");
    document.execCommand("insertText", false, text);
    commitRich();
  }

  return (
    <div className="stack">
      <label>
        笔记格式
        <select
          value={format}
          disabled={disabled}
          onChange={(event) =>
            onFormatChange(event.target.value === "markdown" ? "markdown" : "plain")
          }
        >
          <option value="plain">纯文本</option>
          <option value="markdown">Markdown</option>
        </select>
      </label>
      {format === "markdown" && (
        <>
          <div className="row" role="group" aria-label="笔记格式工具">
            <button
              type="button"
              disabled={disabled}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => formatSelection("bold")}
            >
              <strong>加粗</strong>
            </button>
            <button
              type="button"
              disabled={disabled}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => formatSelection("italic")}
            >
              <em>斜体</em>
            </button>
            <button
              type="button"
              disabled={disabled}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => formatSelection("code")}
            >
              代码
            </button>
            <button
              type="button"
              disabled={disabled}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => formatSelection("list")}
            >
              列表
            </button>
            <button
              type="button"
              disabled={disabled}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => formatSelection("heading")}
            >
              标题
            </button>
            <button
              type="button"
              data-testid="note-wysiwyg-mode"
              aria-pressed={mode === "rich"}
              disabled={disabled}
              onClick={() => setMode("rich")}
            >
              所见即所得
            </button>
            <button
              type="button"
              data-testid="note-source-mode"
              aria-pressed={mode === "source"}
              disabled={disabled}
              onClick={() => setMode("source")}
            >
              源码
            </button>
          </div>
          {mode === "rich" ? (
            <div className="stack">
              <span className="muted small">{label}（Markdown 所见即所得）</span>
              <div
                ref={editor}
                className="note-wysiwyg"
                contentEditable={!disabled}
                suppressContentEditableWarning
                role="textbox"
                aria-multiline="true"
                aria-label={label}
                aria-disabled={disabled}
                data-testid="note-wysiwyg"
                onInput={commitRich}
                onBlur={commitRich}
                onKeyDown={onRichKeyDown}
                onPaste={onRichPaste}
              />
            </div>
          ) : (
            <label>
              {label}（Markdown 源码）
              <textarea
                ref={textarea}
                name={editing ? undefined : "note"}
                value={body}
                maxLength={MAX_LENGTH}
                rows={editing ? 4 : 3}
                disabled={disabled}
                onChange={(event) => onBodyChange(event.target.value)}
              />
            </label>
          )}
        </>
      )}
      {format === "plain" && (
        <label>
          {label}
          <textarea
            ref={textarea}
            name={editing ? undefined : "note"}
            value={body}
            maxLength={MAX_LENGTH}
            rows={editing ? 4 : 3}
            disabled={disabled}
            onChange={(event) => onBodyChange(event.target.value)}
          />
        </label>
      )}
      {format === "markdown" && body.trim() && (
        <details>
          <summary>预览笔记</summary>
          <NoteBody body={body} format={format} />
        </details>
      )}
    </div>
  );
}
