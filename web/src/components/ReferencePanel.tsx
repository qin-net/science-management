"use client";

import Link from "next/link";

import { ErrorNotice, Loading } from "@/components/ui";
import { api } from "@/lib/api";
import type {
  CitationOccurrence,
  Evidence,
  ReferenceAnalysis,
  ReferenceEntry,
  UnmatchedMarker,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const DOI_LABELS: Record<ReferenceEntry["doi_status"], string> = {
  missing: "DOI 未提供",
  unverified: "DOI 未核验",
  invalid_format: "DOI 格式无效",
};

const CONFIDENCE_LABELS: Record<"high" | "medium" | "low", string> = {
  high: "高",
  medium: "中",
  low: "低",
};

const REASONS: Record<UnmatchedMarker["reason"], string> = {
  no_matching_reference: "没有对应的参考文献条目",
  partial_numbers: "部分编号没有对应的条目",
  ambiguous: "同年同姓的条目不止一个，无法唯一匹配",
};

function evidenceHref(projectId: string, paperId: string, item: Evidence): string {
  return `/projects/${projectId}/papers/${paperId}?${new URLSearchParams({
    block: item.block_id,
    version: item.version_id,
    ...(item.range ? { start: String(item.range[0]), end: String(item.range[1]) } : {}),
  })}`;
}

function EvidenceLink({
  projectId,
  paperId,
  item,
  onLocate,
  label,
}: {
  projectId: string;
  paperId: string;
  item: Evidence;
  onLocate?: (evidence: Evidence) => boolean;
  label?: string;
}) {
  return (
    <Link
      data-testid="reference-evidence-link"
      onNavigate={(event) => {
        if (onLocate?.(item)) {
          event.preventDefault();
        }
      }}
      href={evidenceHref(projectId, paperId, item)}
    >
      {label ?? `第 ${item.page_no} 页 · 在阅读器中定位`}
    </Link>
  );
}

function ReferenceItem({
  entry,
  projectId,
  paperId,
  onLocate,
}: {
  entry: ReferenceEntry;
  projectId: string;
  paperId: string;
  onLocate?: (evidence: Evidence) => boolean;
}) {
  const first = entry.evidence[0] ?? null;
  return (
    <li className="list-item" data-testid="reference-entry">
      <div className="row">
        <span className="badge queued" data-testid="reference-label">
          {entry.label ?? `#${entry.index}`}
        </span>
        <span
          className={`badge ${entry.cited ? "succeeded" : ""}`}
          data-testid="reference-cited"
          data-cited={entry.cited}
        >
          {entry.cited ? "正文已引用" : "正文未引用"}
        </span>
        <span
          className={`badge ${entry.doi_status === "invalid_format" ? "failed" : "queued"}`}
          data-testid="reference-doi-status"
          data-status={entry.doi_status}
        >
          {DOI_LABELS[entry.doi_status]}
        </span>
        {entry.page_no !== null && (
          <span className="muted small">第 {entry.page_no} 页</span>
        )}
      </div>
      <p style={{ margin: 0 }}>
        <strong>{entry.title ?? "标题未识别"}</strong>
      </p>
      <p className="muted small" style={{ margin: 0 }}>
        {entry.authors.length > 0 ? entry.authors.join("、") : "作者未识别"}
        {entry.venue ? ` · ${entry.venue}` : ""}
        {entry.year !== null ? ` · ${entry.year}` : ""}
      </p>
      <p className="muted small" style={{ margin: 0 }}>
        {entry.doi ? `DOI：${entry.doi}` : "DOI：未提供"}
      </p>
      <blockquote
        style={{ margin: 0, whiteSpace: "pre-wrap" }}
        data-testid="reference-raw"
      >
        {entry.raw_text}
      </blockquote>
      {first && (
        <EvidenceLink
          projectId={projectId}
          paperId={paperId}
          item={first}
          onLocate={onLocate}
          label="在阅读器中定位该条"
        />
      )}
    </li>
  );
}

function CitationItem({
  citation,
  projectId,
  paperId,
  onLocate,
}: {
  citation: CitationOccurrence;
  projectId: string;
  paperId: string;
  onLocate?: (evidence: Evidence) => boolean;
}) {
  const evidence = citation.evidence[0] ?? null;
  return (
    <li className="list-item" data-testid="citation-occurrence">
      <div className="row">
        <span className="mono" data-testid="citation-marker">
          {citation.raw_marker}
        </span>
        <span className="muted small">
          {citation.style === "numeric" ? "编号引用" : "作者-年份引用"}
        </span>
        <span
          className={`badge ${citation.matched ? "succeeded" : "failed"}`}
          data-testid="citation-state"
          data-matched={citation.matched}
        >
          {citation.matched ? "已匹配" : "未匹配"}
        </span>
        {citation.confidence && (
          <span className="muted small" data-testid="citation-confidence">
            置信度 {CONFIDENCE_LABELS[citation.confidence]}
          </span>
        )}
        <span className="muted small">第 {citation.page_no} 页</span>
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        {citation.reference_labels.length > 0
          ? `对应 ${citation.reference_labels.join("、")}`
          : "没有对应的参考文献条目"}
        {citation.unresolved_numbers.length > 0
          ? ` · 未匹配编号 ${citation.unresolved_numbers.join("、")}`
          : ""}
      </p>
      {evidence && (
        <EvidenceLink
          projectId={projectId}
          paperId={paperId}
          item={evidence}
          onLocate={onLocate}
          label="在阅读器中定位该引文"
        />
      )}
    </li>
  );
}

export function ReferencePanel({
  projectId,
  paperId,
  versionId,
  onLocate,
}: {
  projectId: string;
  paperId: string;
  versionId: string;
  onLocate?: (evidence: Evidence) => boolean;
}) {
  const resource = useResource(
    () =>
      api<ReferenceAnalysis>(
        `/projects/${projectId}/papers/${paperId}/versions/${versionId}/references`,
      ),
    `${paperId}:${versionId}`,
  );
  const data = resource.data;

  return (
    <section className="stack" data-testid="references-panel" aria-labelledby="references-title">
      <h2 id="references-title">参考文献与正文引文</h2>
      <p className="muted small" data-testid="references-disclaimer">
        只读取当前 PDF 版本的解析文本。条目字段是保守的确定性抽取，原文始终逐字保留；
        DOI 只按原文标注格式，<strong>不会向外部服务核验</strong>。
      </p>

      {resource.loading && (
        <div data-testid="references-loading" role="status" aria-live="polite">
          <Loading label="正在识别参考文献与引文…" />
        </div>
      )}
      {resource.error && (
        <div data-testid="references-error">
          <ErrorNotice error={resource.error} onRetry={() => void resource.reload()} />
        </div>
      )}

      {data && (
        <>
          <p className="muted small" data-testid="references-meta">
            版本 v{data.version_no} ·{" "}
            {data.mode === "grobid" ? "GROBID TEI" : "解析文本启发式"}
            {data.grobid.status !== "used" && data.grobid.status !== "not_configured"
              ? `（${data.grobid.detail ?? data.grobid.status}）`
              : data.grobid.status === "not_configured"
                ? "（GROBID 未配置）"
                : ""}
          </p>

          <p className="muted small" data-testid="references-counts">
            参考文献 {data.counts.references} 条 · 正文引文 {data.counts.citations} 处 ·
            已匹配 {data.counts.matched_citations} · 未匹配{" "}
            {data.counts.unmatched_citations} · 未被引用{" "}
            {data.counts.uncited_references}
          </p>

          {data.references.length === 0 ? (
            <div className="empty" data-testid="references-empty" role="status">
              <strong>未识别到参考文献列表。</strong>
              <p style={{ margin: 0 }}>
                当前解析文本里没有参考文献标题或可切分的条目，不会虚构任何文献。
                {data.counts.citations > 0 &&
                  `正文中识别到 ${data.counts.citations} 处引用标记，但没有可匹配的条目。`}
              </p>
            </div>
          ) : (
            <>
              {data.truncated && (
                <p className="notice warn small" data-testid="references-truncated">
                  条目过多，只展示了限定数量的结果。
                </p>
              )}
              <h3>参考文献条目</h3>
              <ul className="list" data-testid="references-list">
                {data.references.map((entry) => (
                  <ReferenceItem
                    key={`${entry.index}:${entry.label ?? entry.number ?? "x"}`}
                    entry={entry}
                    projectId={projectId}
                    paperId={paperId}
                    onLocate={onLocate}
                  />
                ))}
              </ul>

              <h3>正文引用</h3>
              {data.citations.length === 0 ? (
                <div className="empty" data-testid="citations-empty">
                  正文中没有识别到 [1]、(Author, 2020) 这类引用标记。
                </div>
              ) : (
                <ul className="list" data-testid="citations-list">
                  {data.citations.map((citation, index) => (
                    <CitationItem
                      key={`${citation.raw_marker}:${citation.page_no}:${index}`}
                      citation={citation}
                      projectId={projectId}
                      paperId={paperId}
                      onLocate={onLocate}
                    />
                  ))}
                </ul>
              )}

              <h3>未匹配的引用标记</h3>
              {data.unmatched_markers.length === 0 ? (
                <div className="empty" data-testid="unmatched-empty">
                  所有识别到的正文引用都能对应到参考文献条目。
                </div>
              ) : (
                <ul className="list" data-testid="unmatched-markers">
                  {data.unmatched_markers.map((marker, index) => (
                    <li className="list-item" key={`${marker.raw_marker}:${index}`}>
                      <span className="mono">{marker.raw_marker}</span>{" "}
                      <span className="muted small">
                        第 {marker.page_no} 页 · {REASONS[marker.reason]}
                      </span>
                    </li>
                  ))}
                </ul>
              )}

              <h3>未被正文引用的条目</h3>
              {data.uncited_references.length === 0 ? (
                <div className="empty" data-testid="uncited-empty">
                  每条参考文献都在正文中被引用。
                </div>
              ) : (
                <p className="muted small" data-testid="uncited-references">
                  {data.uncited_references
                    .map((index) => {
                      const entry = data.references.find((item) => item.index === index);
                      return entry?.label ?? `#${index}`;
                    })
                    .join("、")}
                </p>
              )}
            </>
          )}

          {data.warnings.length > 0 && (
            <div className="stack" data-testid="references-warnings">
              {data.warnings.map((warning) => (
                <span className="notice warn small" key={warning}>
                  {warning}
                </span>
              ))}
            </div>
          )}
        </>
      )}
    </section>
  );
}
