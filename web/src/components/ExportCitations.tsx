"use client";

import { useEffect, useMemo, useState } from "react";

import { ErrorNotice } from "@/components/ui";
import { ApiFailure, fetchFile } from "@/lib/api";
import { citationExportPath } from "@/lib/citationExport";
import type { Paper } from "@/lib/types";

const FORMATS = [
  { format: "bibtex", label: "导出 BibTeX", file: "references.bib" },
  { format: "ris", label: "导出 RIS", file: "references.ris" },
] as const;

const BIBLIOGRAPHIES = [
  { format: "apa", label: "APA 7" },
  { format: "gbt7714-2025", label: "GB/T 7714—2025（顺序编码）" },
  { format: "gbt7714-2015", label: "GB/T 7714—2015（顺序编码）" },
] as const;

export function ExportCitations({
  projectId,
  papers,
}: {
  projectId: string;
  papers: Paper[];
}) {
  const [style, setStyle] = useState<string>(BIBLIOGRAPHIES[0].format);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [skipped, setSkipped] = useState(0);
  // `null` means "every paper", so the export path omits paper_id by default.
  const [selection, setSelection] = useState<Set<string> | null>(null);
  const allIds = useMemo(() => papers.map((paper) => paper.id), [papers]);

  // Drop papers that no longer exist when the list is refreshed; new papers stay
  // selected through the `null` (all) default but are not added to a subset.
  useEffect(() => {
    setSelection((current) => {
      if (current === null) return null;
      const existing = new Set(allIds);
      const next = new Set([...current].filter((id) => existing.has(id)));
      return next.size === current.size ? current : next;
    });
  }, [allIds]);

  const selectedIds = allIds.filter((id) => selection === null || selection.has(id));
  const selectedCount = selectedIds.length;
  const allSelected = selectedCount === allIds.length;
  const canExport = allIds.length > 0 && selectedCount > 0;

  function toggle(id: string, checked: boolean) {
    setSelection((current) => {
      const next = new Set(current ?? allIds);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  async function download(format: string, file: string) {
    setBusy(true);
    setError(null);
    setSkipped(0);
    const ids = allIds.filter((id) => selection === null || selection.has(id));
    try {
      const { blob, headers } = await fetchFile(
        citationExportPath(projectId, format, ids, allIds),
      );
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = file;
      link.click();
      URL.revokeObjectURL(url);
      setSkipped(Number(headers.get("X-Export-Skipped") ?? 0) || 0);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack" data-testid="export-citations">
      <div className="row">
        {FORMATS.map(({ format, label, file }) => (
          <button
            key={format}
            type="button"
            data-testid={`export-${format}`}
            disabled={busy || !canExport}
            onClick={() => download(format, file)}
          >
            {label}
          </button>
        ))}
        {allIds.length === 0 && (
          <span className="muted small">没有可导出的内容</span>
        )}
        {allIds.length > 0 && selectedCount === 0 && (
          <span className="muted small">请至少选择一篇文献</span>
        )}
      </div>
      {allIds.length > 1 && (
        <fieldset
          className="stack"
          data-testid="export-paper-list"
          style={{ border: "none", margin: 0, minInlineSize: 0, minWidth: 0, padding: 0 }}
        >
          <legend className="muted small">选择要导出的文献</legend>
          <div className="row">
            <button
              type="button"
              data-testid="export-select-all"
              disabled={busy || allSelected}
              onClick={() => setSelection(null)}
            >
              全选
            </button>
            <button
              type="button"
              data-testid="export-select-none"
              disabled={busy || selectedCount === 0}
              onClick={() => setSelection(new Set())}
            >
              全不选
            </button>
            <span className="muted small" data-testid="export-selection-count">
              已选择 {selectedCount} / {allIds.length} 篇
            </span>
          </div>
          {papers.map((paper) => {
            const title = paper.title?.trim();
            return (
              <label
                key={paper.id}
                data-testid={`export-paper-row-${paper.id}`}
                style={{
                  alignItems: "flex-start",
                  display: "flex",
                  gap: 8,
                  minWidth: 0,
                }}
              >
                <input
                  type="checkbox"
                  data-testid={`export-paper-${paper.id}`}
                  checked={selection === null || selection.has(paper.id)}
                  disabled={busy}
                  onChange={(event) => toggle(paper.id, event.target.checked)}
                  style={{ flex: "0 0 auto", marginTop: 2 }}
                />
                <span style={{ minWidth: 0, overflowWrap: "anywhere" }}>
                  {title || "（标题未知）"}
                  {paper.year !== null && ` · ${paper.year}`}
                </span>
              </label>
            );
          })}
        </fieldset>
      )}
      {allIds.length > 0 && (
        <div className="row">
          <label htmlFor="bibliography-style">参考文献样式</label>
          <select
            id="bibliography-style"
            value={style}
            disabled={busy}
            onChange={(event) => setStyle(event.target.value)}
          >
            {BIBLIOGRAPHIES.map(({ format, label }) => (
              <option key={format} value={format}>{label}</option>
            ))}
          </select>
          <button
            type="button"
            data-testid="export-bibliography"
            disabled={busy || !canExport}
            onClick={() => download(style, `references-${style}.txt`)}
          >
            导出参考文献
          </button>
        </div>
      )}
      {skipped > 0 && (
        <span className="muted small" data-testid="export-skipped">
          有 {skipped} 篇文献没有标题，未导出
        </span>
      )}
      {error && <ErrorNotice error={error} />}
    </div>
  );
}
