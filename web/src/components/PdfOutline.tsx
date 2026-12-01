"use client";

import { useLayoutEffect, useRef, useState } from "react";

type PdfDocument = import("pdfjs-dist").PDFDocumentProxy;
type OutlineItem = NonNullable<Awaited<ReturnType<PdfDocument["getOutline"]>>>[number];

export type ReaderOutline = {
  url: string;
  document: PdfDocument;
  items: OutlineItem[];
  failed?: boolean;
};

const MAX_ITEMS = 300;
const MAX_DEPTH = 12;

async function resolvePage(document: PdfDocument, dest: OutlineItem["dest"]): Promise<number> {
  const resolved = typeof dest === "string" ? await document.getDestination(dest) : dest;
  const target: unknown = resolved?.[0];
  let index: number;
  if (typeof target === "number") {
    index = target;
  } else if (target && typeof target === "object" && "num" in target && "gen" in target &&
    typeof target.num === "number" && typeof target.gen === "number") {
    index = await document.getPageIndex({ num: target.num, gen: target.gen });
  } else {
    throw new Error("Invalid outline destination");
  }
  if (!Number.isInteger(index) || index < 0 || index >= document.numPages) {
    throw new Error("Outline page out of range");
  }
  return index + 1;
}

export function PdfOutline({ outline, onPage }: { outline: ReaderOutline; onPage: (page: number) => void }) {
  const [failed, setFailed] = useState(false);
  const request = useRef(0);

  useLayoutEffect(() => () => { request.current += 1; }, [outline]);

  async function jump(dest: OutlineItem["dest"]) {
    const id = ++request.current;
    setFailed(false);
    try {
      const page = await resolvePage(outline.document, dest);
      if (request.current === id) onPage(page);
    } catch {
      if (request.current === id) setFailed(true);
    }
  }

  if (outline.failed) return <p className="notice warn small" role="status">无法读取 PDF 目录。</p>;
  if (!outline.items.length) return null;

  let remaining = MAX_ITEMS;
  let truncated = false;

  function tree(items: OutlineItem[], depth: number) {
    const nodes = [];
    for (const [index, item] of items.entries()) {
      if (remaining === 0 || depth === MAX_DEPTH) {
        truncated = true;
        break;
      }
      remaining -= 1;
      nodes.push(
        <li key={index}>
          {item.dest !== null && !item.url
            ? <button type="button" onClick={() => void jump(item.dest)}>{item.title}</button>
            : <span className="muted">{item.title}</span>}
          {!!item.items.length && tree(item.items as OutlineItem[], depth + 1)}
        </li>,
      );
    }
    return nodes.length ? <ul>{nodes}</ul> : null;
  }

  const entries = tree(outline.items, 0);
  return (
    <details className="pdf-outline" open>
      <summary>PDF 目录</summary>
      <nav aria-label="PDF 目录">{entries}</nav>
      {truncated && <p className="small muted">目录超出显示上限。</p>}
      {failed && <p className="notice warn small" role="alert">此目录项无法定位到当前 PDF 页面。</p>}
    </details>
  );
}
