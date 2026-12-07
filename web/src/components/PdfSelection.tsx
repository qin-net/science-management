"use client";

import { type KeyboardEvent, type PointerEvent, useMemo, useRef, useState } from "react";

import type { GlyphGeometry, PdfBox } from "@/lib/types";

type Hit = { line: GlyphGeometry; offset: number };
type Drag = { start: Hit; pointer: number; x: number; y: number; touch: boolean };

export function rangeBounds(boxes: GlyphGeometry["boxes"], start: number, end: number): PdfBox | null {
  const ink = boxes.slice(start, end).filter((box) => box !== null);
  return ink.length
    ? [
        Math.min(...ink.map((box) => box[0])),
        Math.min(...ink.map((box) => box[1])),
        Math.max(...ink.map((box) => box[2])),
        Math.max(...ink.map((box) => box[3])),
      ]
    : null;
}

export function PdfHighlight({
  box,
  kind = "focus",
}: {
  box: PdfBox;
  kind?: "focus" | "annotation" | "preview";
}) {
  return (
    <div
      aria-hidden="true"
      className={`pdf-highlight pdf-highlight-${kind}`}
      data-testid={kind === "focus" ? "pdf-highlight" : `pdf-${kind}-highlight`}
      style={{
        left: `${box[0] * 100}%`,
        top: `${box[1] * 100}%`,
        width: `${(box[2] - box[0]) * 100}%`,
        height: `${(box[3] - box[1]) * 100}%`,
      }}
    />
  );
}

function hit(lines: GlyphGeometry[], event: PointerEvent<HTMLDivElement>): Hit | null {
  const rect = event.currentTarget.getBoundingClientRect();
  const x = event.clientX - rect.left;
  const y = event.clientY - rect.top;
  if (x < 0 || y < 0 || x > rect.width || y > rect.height) return null;
  let best: Hit | null = null;
  let distance = 5;
  for (const line of lines) {
    line.boxes.forEach((box, offset) => {
      if (box === null) return;
      const dx = Math.max(box[0] * rect.width - x, 0, x - box[2] * rect.width);
      const dy = Math.max(box[1] * rect.height - y, 0, y - box[3] * rect.height);
      const gap = Math.hypot(dx, dy);
      if (gap < distance) {
        distance = gap;
        best = { line, offset };
      }
    });
    if (distance === 0) break;
  }
  return best;
}

function selectedGlyphs(lines: GlyphGeometry[], start: Hit, end: Hit) {
  const startIndex = lines.indexOf(start.line);
  const endIndex = lines.indexOf(end.line);
  if (startIndex < 0 || endIndex < 0 || Math.abs(startIndex - endIndex) >= 16) return [];
  const reverse = startIndex > endIndex || (startIndex === endIndex && start.offset > end.offset);
  const first = reverse ? end : start;
  const last = reverse ? start : end;
  return lines.slice(Math.min(startIndex, endIndex), Math.max(startIndex, endIndex) + 1).map((line) => ({
    line,
    start: line === first.line ? first.offset : 0,
    end: line === last.line ? last.offset + 1 : line.boxes.length,
  }));
}

export function PdfSelection({
  lines,
  onSelect,
  onStart,
}: {
  lines: GlyphGeometry[];
  onStart: () => void;
  onSelect: (blockId: string, start: number, end: number, endBlockId: string) => void;
}) {
  const drag = useRef<Drag | null>(null);
  // Touch has no hover drag: a first tap marks the start and a second tap ends the selection.
  const touchAnchor = useRef<Hit | null>(null);
  // Keyboard selection uses the same Hit model as pointer selection.
  const keyboardCursor = useRef<Hit | null>(null);
  const keyboardAnchor = useRef<Hit | null>(null);
  const [preview, setPreview] = useState<{ id: string; box: PdfBox }[]>([]);

  const glyphHits = useMemo(
    () =>
      lines.flatMap((line) =>
        line.boxes.flatMap((box, offset) => (box === null ? [] : [{ line, offset }])),
      ),
    [lines],
  );

  function show(start: Hit, end: Hit) {
    const parts = selectedGlyphs(lines, start, end);
    setPreview(
      parts.flatMap(({ line, start: first, end: last }) => {
        const box = rangeBounds(line.boxes, first, last);
        return box ? [{ id: line.block_id, box }] : [];
      }),
    );
  }

  function reset() {
    drag.current = null;
    touchAnchor.current = null;
    keyboardAnchor.current = null;
    setPreview([]);
  }

  function finish(start: Hit, end: Hit) {
    const parts = selectedGlyphs(lines, start, end);
    const first = parts[0];
    const last = parts.at(-1);
    if (first && last) onSelect(first.line.block_id, first.start, last.end, last.line.block_id);
  }

  function moveCursor(event: KeyboardEvent<HTMLDivElement>): boolean {
    const current = keyboardCursor.current;
    if (!current || glyphHits.length === 0) return false;
    const index = glyphHits.findIndex(
      (candidate) => candidate.line === current.line && candidate.offset === current.offset,
    );
    let next: Hit | undefined;
    if (event.key === "ArrowRight") next = glyphHits[Math.min(glyphHits.length - 1, index + 1)];
    else if (event.key === "ArrowLeft") next = glyphHits[Math.max(0, index - 1)];
    else if (event.key === "Home") {
      next = glyphHits.find((candidate) => candidate.line === current.line);
    } else if (event.key === "End") {
      next = [...glyphHits].reverse().find((candidate) => candidate.line === current.line);
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      const lineIndex = lines.indexOf(current.line);
      const target = lines[lineIndex + (event.key === "ArrowDown" ? 1 : -1)];
      if (target) {
        let offset = Math.min(current.offset, Math.max(0, target.boxes.length - 1));
        while (offset > 0 && target.boxes[offset] === null) offset -= 1;
        next = { line: target, offset };
      }
    }
    if (!next) return false;
    keyboardCursor.current = next;
    show(keyboardAnchor.current ?? next, next);
    return true;
  }

  return (
    <div
      role="application"
      tabIndex={0}
      aria-label="PDF 文本选择：鼠标或触摸拖动；键盘方向键移动，空格开始或结束，Esc 取消"
      className="pdf-selection"
      data-testid="pdf-selection"
      onPointerDown={(event) => {
        if (!event.isPrimary) return;
        const start = hit(lines, event);
        if (!start) return;
        if (event.pointerType === "touch") {
          // No preventDefault/capture: a swipe must still scroll the page.
          drag.current = {
            start,
            pointer: event.pointerId,
            x: event.clientX,
            y: event.clientY,
            touch: true,
          };
          return;
        }
        if (event.button !== 0) return;
        event.preventDefault();
        onStart();
        event.currentTarget.setPointerCapture(event.pointerId);
        drag.current = {
          start,
          pointer: event.pointerId,
          x: event.clientX,
          y: event.clientY,
          touch: false,
        };
      }}
      onPointerMove={(event) => {
        const active = drag.current;
        if (!active || active.pointer !== event.pointerId || active.touch) return;
        const end = hit(lines, event);
        if (end) show(active.start, end);
        else setPreview([]);
      }}
      onPointerUp={(event) => {
        const active = drag.current;
        if (!active || active.pointer !== event.pointerId) return;
        drag.current = null;
        const moved = Math.hypot(event.clientX - active.x, event.clientY - active.y);
        const end = hit(lines, event) ?? active.start;
        if (active.touch) {
          if (moved >= 10) {
            // That was a scroll gesture, not a selection tap.
            touchAnchor.current = null;
            setPreview([]);
            return;
          }
          if (touchAnchor.current === null) {
            touchAnchor.current = end;
            onStart();
            show(end, end);
            return;
          }
          const start = touchAnchor.current;
          touchAnchor.current = null;
          setPreview([]);
          finish(start, end);
          return;
        }
        setPreview([]);
        if (moved < 4) return;
        finish(active.start, end);
      }}
      onPointerCancel={reset}
      onLostPointerCapture={() => {
        if (drag.current && !drag.current.touch) reset();
      }}
      onFocus={() => {
        if (keyboardCursor.current === null && glyphHits.length > 0) {
          keyboardCursor.current = glyphHits[0];
          show(glyphHits[0], glyphHits[0]);
        }
      }}
      onKeyDown={(event) => {
        if (["ArrowRight", "ArrowLeft", "ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) {
          if (moveCursor(event)) event.preventDefault();
          return;
        }
        if (event.key === " " || event.key === "Enter") {
          const cursor = keyboardCursor.current ?? glyphHits[0];
          if (!cursor) return;
          event.preventDefault();
          keyboardCursor.current = cursor;
          if (keyboardAnchor.current === null) {
            keyboardAnchor.current = cursor;
            onStart();
            show(cursor, cursor);
          } else {
            const start = keyboardAnchor.current;
            keyboardAnchor.current = null;
            setPreview([]);
            finish(start, cursor);
          }
          return;
        }
        if (event.key === "Escape") {
          event.preventDefault();
          reset();
        }
      }}
    >
      {preview.map(({ id, box }) => <PdfHighlight key={id} box={box} kind="preview" />)}
    </div>
  );
}
