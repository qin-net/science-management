"use client";

import { useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api } from "@/lib/api";
import type { PaperFigure, PaperFigures } from "@/lib/types";
import { useResource } from "@/lib/useResource";

function FigureImage({ src, figure }: { src: string; figure: PaperFigure }) {
  const [failed, setFailed] = useState(false);
  if (failed) return <p className="muted small">裁图无法读取，请打开原页。</p>;
  // Fetch directly with the user's session. An image optimizer must not cache private figures.
  return (
    <img
      src={src}
      alt={`${figure.label} 原图`}
      loading="lazy"
      onError={() => setFailed(true)}
      style={{ display: "block", maxWidth: "100%" }}
    />
  );
}

export function FiguresPanel({
  base,
  onPage,
}: {
  base: string;
  onPage: (page: number) => void;
}) {
  const figures = useResource(() => api<PaperFigures>(`${base}/figures`), base);
  return (
    <section aria-label="原文图表">
      <h2>原文图表</h2>
      {figures.loading && <Loading />}
      {figures.error && <ErrorNotice error={figures.error} />}
      {figures.data && figures.data.items.length === 0 && (
        <p className="muted small">
          {!figures.data.parsed
            ? "等待文献解析。"
            : figures.data.extracted
              ? "这次解析没有检出图表。"
              : "这次解析没有提取图表。"}
        </p>
      )}
      {figures.data?.items.map((item) => (
        <figure key={item.id} style={{ margin: "1rem 0" }}>
          {item.has_image ? (
            <FigureImage src={`/api/v1${base}/figures/${item.id}/image`} figure={item} />
          ) : (
            <p className="muted small">仅识别到图表说明，未生成裁图。</p>
          )}
          <figcaption>{item.caption}</figcaption>
          <button type="button" onClick={() => onPage(item.page_no)}>
            查看原页（第 {item.page_no} 页）
          </button>
        </figure>
      ))}
    </section>
  );
}
