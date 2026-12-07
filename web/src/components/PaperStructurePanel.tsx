"use client";

import { ErrorNotice, Loading } from "@/components/ui";
import { api } from "@/lib/api";
import type { PaperStructure, PaperStructureItem, Version } from "@/lib/types";
import { useResource } from "@/lib/useResource";

export function PaperStructurePanel({
  base,
  version,
  onLocate,
  onParse,
  offerPdfium,
}: {
  base: string;
  version: Version;
  onLocate: (item: PaperStructureItem) => void;
  onParse?: (parser: "docling" | "pdfium") => void;
  offerPdfium: boolean;
}) {
  const structure = useResource(
    () => api<PaperStructure>(`${base}/structure`),
    `${base}:${version.current_parse_job_id}`,
  );
  const data = structure.data;
  const current = data?.version_id === version.id && data.parse_job_id === version.current_parse_job_id;
  const showPdfium = offerPdfium || (data?.parser === "docling" && data.items.length === 0);
  let empty = "";
  if (data && current && data.items.length === 0) {
    if (data.parser === "docling") {
      empty = "此次 Docling 解析没有识别到可定位的章节或表格。";
    } else if (data.parser === "pdfium") {
      empty = "当前解析使用 PDFium，未从字号变化中识别到章节标题；原文和文本块照常可读。";
    } else {
      empty = "此版本暂无已发布的结构解析。原 PDF 仍可按页浏览。";
    }
    if (!data.docling_available && data.parser === "docling") {
      empty += " 此服务器未启用 Docling 结构识别。";
    }
  }

  return (
    <details className="pdf-outline" open data-testid="paper-structure">
      <summary>解析章节与表格</summary>
      {structure.loading && <Loading />}
      {structure.error && <ErrorNotice error={structure.error} onRetry={structure.reload} />}
      {data && !current && (
        <p className="muted small" role="status">解析结果已更新，请刷新阅读器。</p>
      )}
      {empty && <p className="muted small">{empty}</p>}
      {data && current && data.items.length > 0 && (
        <nav aria-label="解析章节与表格">
          <ul className="small">
            {data.items.map((item) => (
              <li key={item.id}>
                <button type="button" onClick={() => onLocate(item)}>
                  {item.title ?? "表格"} · 第 {item.page_no} 页{!item.bbox && " · 仅页级定位"}
                </button>
              </li>
            ))}
          </ul>
          {data.truncated && <p className="muted small">仅显示前 300 个结构项。</p>}
        </nav>
      )}
      {data && current && onParse && (data.docling_available || showPdfium) && (
        <div className="row">
          {data.docling_available && (
            <button type="button" onClick={() => onParse("docling")}>
              {data.parser === "docling" ? "重新识别章节与表格" : "使用 Docling 识别"}
            </button>
          )}
          {showPdfium && (
            <button type="button" onClick={() => onParse("pdfium")}>改用 PDFium 解析文本</button>
          )}
        </div>
      )}
    </details>
  );
}
