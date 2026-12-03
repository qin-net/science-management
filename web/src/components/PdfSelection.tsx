"use client";

import { type PointerEvent, useRef, useState } from "react";

import type { GlyphGeometry, PdfBox } from "@/lib/types";

type Hit = { line: GlyphGeometry; offset: number };
type Drag = { start: Hit; pointer: number; x: number; y: number };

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

function bounds(start: Hit, end: Hit): [number, number] {
  return [Math.min(start.offset, end.offset), Math.max(start.offset, end.offset) + 1];
}

export function PdfSelection({
  lines,
  onSelect,
  onStart,
}: {
  lines: GlyphGeometry[];
  onStart: () => void;
  onSelect: (blockId: string, start: number, end: number) => void;
}) {
  const drag = useRef<Drag | null>(null);
  const [preview, setPreview] = useState<PdfBox | null>(null);

  function reset() {
    drag.current = null;
    setPreview(null);
  }

  return (
    <div
      aria-hidden="true"
      className="pdf-selection"
      data-testid="pdf-selection"
      onPointerDown={(event) => {
        if (!event.isPrimary || event.pointerType === "touch" || event.button !== 0) return;
        const start = hit(lines, event);
        if (!start) return;
        event.preventDefault();
        onStart();
        event.currentTarget.setPointerCapture(event.pointerId);
        drag.current = { start, pointer: event.pointerId, x: event.clientX, y: event.clientY };
      }}
      onPointerMove={(event) => {
        const active = drag.current;
        if (!active || active.pointer !== event.pointerId) return;
        const end = hit([active.start.line], event);
        setPreview(end ? rangeBounds(active.start.line.boxes, ...bounds(active.start, end)) : null);
      }}
      onPointerUp={(event) => {
        const active = drag.current;
        if (!active || active.pointer !== event.pointerId) return;
        reset();
        if (Math.hypot(event.clientX - active.x, event.clientY - active.y) < 4) return;
        const end = hit(lines, event);
        if (end && end.line.block_id === active.start.line.block_id) {
          onSelect(end.line.block_id, ...bounds(active.start, end));
        }
      }}
      onPointerCancel={reset}
      onLostPointerCapture={reset}
    >
      {preview && <PdfHighlight box={preview} kind="preview" />}
    </div>
  );
}
