"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api } from "@/lib/api";
import type { TrendBucket, TrendLabel, TrendTimeline } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const DIMENSION_LABELS = { method: "方法", dataset: "数据集", innovation: "创新" } as const;
const STALE_LABELS = {
  superseded_version: "来源 PDF 已换版",
  superseded_parse: "来源 PDF 已重新解析",
  missing: "来源已不可用",
} as const;
const APPEARANCE_PREVIEW = 6;

function keyOf(year: number | null): string {
  return year === null ? "unknown" : String(year);
}

function bucketTitle(bucket: TrendBucket): string {
  return bucket.year === null ? "年份未知" : `${bucket.year} 年`;
}

function AppearanceLine({ label, items }: {
  label: string;
  items: { text: string; year: number }[];
}) {
  if (!items.length) return null;
  const shown = items.slice(0, APPEARANCE_PREVIEW);
  return (
    <p className="muted small" data-testid={`trend-first-${label === "方法首次出现" ? "method" : "dataset"}`}>
      {label}：{shown.map((item) => `${item.text}（${item.year}）`).join("；")}
      {items.length > shown.length && `；还有 ${items.length - shown.length} 项`}
    </p>
  );
}

function LabelTag({ projectId, paperId, label }: {
  projectId: string;
  paperId: string;
  label: TrendLabel;
}) {
  return (
    <span className="trend-tag" data-testid={`trend-${label.dimension}`}>
      <span className="muted">{DIMENSION_LABELS[label.dimension]}：</span>
      {label.text}
      {label.truncated && <span className="muted">…</span>}
      {label.source?.status === "current" && (
        <Link href={`/projects/${projectId}/papers/${paperId}?block=${label.source.block_id}`}>
          第 {label.source.page_no} 页
        </Link>
      )}
      {label.source && label.source.status !== "current" && (
        <span className="muted small">{STALE_LABELS[label.source.status]}</span>
      )}
    </span>
  );
}

export function MatrixTrend({ projectId }: { projectId: string }) {
  const data = useResource(
    () => api<TrendTimeline>(`/projects/${projectId}/literature-matrix/timeline`),
    projectId,
  );
  const [selected, setSelected] = useState<string | null>(null);
  const timeline = data.data;
  const knownYears = timeline?.buckets.filter((bucket) => bucket.year !== null) ?? [];
  const maxCount = Math.max(1, ...knownYears.map((bucket) => bucket.count));

  useEffect(() => {
    if (selected === null) return;
    document.getElementById(`trend-bucket-${selected}`)?.scrollIntoView({
      behavior: "smooth",
      block: "nearest",
    });
  }, [selected]);

  return (
    <section className="stack" aria-label="趋势时间线" data-testid="matrix-trend">
      <div className="row-between">
        <h3>趋势时间线</h3>
        {selected !== null && (
          <button type="button" onClick={() => setSelected(null)}>显示全部年份</button>
        )}
      </div>
      <p className="muted small">
        按文献发表年份汇总，标签只取矩阵里已填写的方法、数据集和创新单元格，不推断趋势。
      </p>
      {data.loading && <Loading />}
      {data.error && <ErrorNotice error={data.error} onRetry={data.reload} />}
      {timeline?.truncated && (
        <p className="notice warn" role="status">
          项目共有 {timeline.total_papers} 篇文献，时间线只统计最早的{" "}
          {timeline.included_papers} 篇（上限 {timeline.limit} 篇）。
        </p>
      )}
      {timeline?.empty_reason === "no_years" && (
        <p className="empty" role="status">矩阵里还没有带年份的文献</p>
      )}
      {timeline?.empty_reason === "no_papers" && (
        <p className="empty" role="status">矩阵里还没有文献</p>
      )}
      {!!knownYears.length && (
        <>
          <div className="trend-axis" role="group" aria-label="年份分布">
            {timeline?.buckets.map((bucket) => {
              const key = keyOf(bucket.year);
              const isKnown = bucket.year !== null;
              const height = isKnown ? Math.max(6, Math.round((bucket.count / maxCount) * 64)) : 0;
              return (
                <button
                  key={key}
                  type="button"
                  className={`trend-year${selected === key ? " selected" : ""}`}
                  aria-pressed={selected === key}
                  data-testid="trend-year"
                  data-year={bucket.year ?? "unknown"}
                  onClick={() => setSelected(selected === key ? null : key)}
                >
                  <span className="trend-count">{bucket.count}</span>
                  {isKnown && <span className="trend-bar" style={{ height }} aria-hidden="true" />}
                  <span>{bucket.year ?? "未知年份"}</span>
                </button>
              );
            })}
          </div>
          <AppearanceLine label="方法首次出现" items={timeline?.first_appearances.method ?? []} />
          <AppearanceLine label="数据集首次出现" items={timeline?.first_appearances.dataset ?? []} />
        </>
      )}
      {timeline && !!timeline.buckets.length && (
        <div className="stack">
          {timeline.buckets.map((bucket) => {
            const key = keyOf(bucket.year);
            return (
              <details
                key={key}
                id={`trend-bucket-${key}`}
                className={selected === key ? "trend-bucket selected" : "trend-bucket"}
                open={selected === key}
                data-testid="trend-bucket"
                data-year={bucket.year ?? "unknown"}
              >
                <summary>{bucketTitle(bucket)}（{bucket.count}）</summary>
                <ul className="list">
                  {bucket.papers.map((paper) => (
                    <li key={paper.paper_id} className="list-item" data-testid="trend-paper">
                      <div className="row-between">
                        <Link href={`/projects/${projectId}/papers/${paper.paper_id}`}>
                          {paper.title ?? "未命名文献"}
                        </Link>
                        <span className="muted small">
                          {[paper.venue, paper.year === null ? "年份未知" : `${paper.year} 年`]
                            .filter(Boolean)
                            .join(" · ")}
                        </span>
                      </div>
                      {paper.labels.length ? (
                        <div className="row">
                          {paper.labels.map((label) => (
                            <LabelTag
                              key={label.dimension}
                              projectId={projectId}
                              paperId={paper.paper_id}
                              label={label}
                            />
                          ))}
                        </div>
                      ) : (
                        <p className="muted small">矩阵里还没有方法、数据集或创新内容。</p>
                      )}
                    </li>
                  ))}
                </ul>
              </details>
            );
          })}
        </div>
      )}
    </section>
  );
}
