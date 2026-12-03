"use client";

import { type ReactNode, useRef } from "react";

import type { NoteBodyFormat } from "@/lib/types";

const MAX_LENGTH = 20000;

function inline(text: string): ReactNode[] {
  // This subset only produces fixed React elements. Unmatched markup stays in text nodes.
  const tokens = /`([^`\n]+)`|(?<!\*)\*\*([^*\n]+)\*\*(?!\*)|(?<!\*)\*([^*\n]+)\*(?!\*)/g;
  const nodes: ReactNode[] = [];
  let position = 0;
  for (const match of text.matchAll(tokens)) {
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
  const blocks: { list: boolean; lines: string[] }[] = [];
  for (const line of body.split("\n")) {
    const list = /^- \S/.test(line);
    const text = list ? line.slice(2) : line;
    const previous = blocks.at(-1);
    if (previous?.list === list) {
      previous.lines.push(text);
    } else {
      blocks.push({ list, lines: [text] });
    }
  }
  return blocks.map(({ list, lines }, index) =>
    list ? (
      <ul key={index}>
        {lines.map((line, item) => <li key={item}>{inline(line)}</li>)}
      </ul>
    ) : (
      <div key={index}>{inline(lines.join("\n"))}</div>
    ),
  );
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
  const label = editing ? "编辑笔记" : "笔记内容";

  function insert(marker: "**" | "*" | "`" | "- ") {
    const input = textarea.current;
    if (!input) return;
    const end = input.selectionEnd;
    let start = input.selectionStart;
    const list = marker === "- ";
    if (list) start = body.slice(0, start).lastIndexOf("\n") + 1;
    const selected = body.slice(start, end);
    const replacement = list
      ? selected.split("\n").map((line) => `${marker}${line}`).join("\n")
      : selected
        ? selected.replace(/[^\n]+/g, (line) => `${marker}${line}${marker}`)
        : `${marker}${marker}`;
    const next = body.slice(0, start) + replacement + body.slice(end);
    if (next.length > MAX_LENGTH) return;
    onBodyChange(next);
    const cursor = selected ? start + replacement.length : start + marker.length;
    requestAnimationFrame(() => {
      if (textarea.current !== input) return;
      input.focus();
      input.setSelectionRange(cursor, cursor);
    });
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
        <div className="row" role="group" aria-label="笔记格式工具">
          <button type="button" disabled={disabled} onClick={() => insert("**")}>
            <strong>加粗</strong>
          </button>
          <button type="button" disabled={disabled} onClick={() => insert("*")}>
            <em>斜体</em>
          </button>
          <button type="button" disabled={disabled} onClick={() => insert("`")}>代码</button>
          <button type="button" disabled={disabled} onClick={() => insert("- ")}>列表</button>
        </div>
      )}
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
      {format === "markdown" && body.trim() && (
        <details>
          <summary>预览笔记</summary>
          <NoteBody body={body} format={format} />
        </details>
      )}
    </div>
  );
}
