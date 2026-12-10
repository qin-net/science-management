"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorNotice, formatTime } from "@/components/ui";
import { api, type ApiFailure } from "@/lib/api";
import type { DailyReport as DailyReportData, DailyReportSource } from "@/lib/types";

function sourceHref(source: DailyReportSource): string | null {
  if (!source.project_id) {
    return null;
  }
  if (source.object_type === "paper") {
    return `/projects/${source.project_id}/papers/${source.object_id}`;
  }
  if (source.object_type === "milestone") {
    return `/projects/${source.project_id}/planning#milestones`;
  }
  return `/projects/${source.project_id}`;
}

function sourceLabel(source: DailyReportSource): string {
  return source.title ? `${source.label} · ${source.title}` : source.label;
}

function SourceLinks({
  ids,
  sources,
}: {
  ids: string[];
  sources: Map<string, DailyReportSource>;
}) {
  const items = ids.map((id) => sources.get(id)).filter(Boolean) as DailyReportSource[];
  if (items.length === 0) {
    return null;
  }
  return (
    <span className="small" data-testid="daily-report-item-sources">
      {items.map((source) => {
        const href = sourceHref(source);
        return href ? (
          <Link
            key={source.id}
            href={href}
            className="muted"
            data-testid="daily-report-item-source"
          >
            [{source.label}]
          </Link>
        ) : (
          <span key={source.id} className="muted">
            [{source.label}]
          </span>
        );
      })}
    </span>
  );
}

export function DailyReport({ workspaceId }: { workspaceId: string }) {
  const [busy, setBusy] = useState(false);
  const [data, setData] = useState<DailyReportData | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function generate() {
    setBusy(true);
    setError(null);
    setData(null);
    try {
      setData(await api<DailyReportData>(`/workspaces/${workspaceId}/daily-report`));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const sources = new Map((data?.sources ?? []).map((source) => [source.id, source]));
  const report = data?.status === "completed" ? data.report : null;

  return (
    <section className="panel stack" aria-label="AI 科研日报" data-testid="daily-report">
      <div className="row-between">
        <h2>AI 科研日报</h2>
        <button
          data-testid="daily-report-generate"
          disabled={busy}
          onClick={() => void generate()}
        >
          {busy ? "生成中…" : data ? "重新生成" : "生成今日日报"}
        </button>
      </div>
      <p className="muted small" data-testid="daily-report-privacy">
        生成时，当天的项目事件摘要（类型、项目名、对象标题、操作者、时间）会发送给 Anthropic
        的模型服务。内容由模型生成，请对照来源核对。
      </p>
      {error && (
        <div data-testid="daily-report-error">
          <ErrorNotice error={error} onRetry={() => void generate()} />
        </div>
      )}
      {data?.status === "empty" && (
        <div className="empty" data-testid="daily-report-empty">
          今天没有活动，未生成日报。
        </div>
      )}
      {data?.status === "completed" && report && (
        <div className="stack" data-testid="daily-report-result">
          <div className="row-between">
            <strong data-testid="daily-report-date">{data.date}（UTC）</strong>
            <span className="muted small">生成于 {formatTime(data.generated_at)}</span>
          </div>
          {data.truncated && (
            <p className="notice info small" data-testid="daily-report-truncated">
              当天事件超过 200 条，只使用并列出前 200 条。
            </p>
          )}
          <p data-testid="daily-report-summary">{report.summary || "模型没有生成摘要。"}</p>
          {report.sections.map((section, index) => (
            <div className="stack" key={`${section.heading}-${index}`} data-testid="daily-report-section">
              <h3>{section.heading}</h3>
              <ul className="list">
                {section.items.map((item, itemIndex) => (
                  <li
                    className="list-item"
                    key={`${item.text}-${itemIndex}`}
                    data-testid="daily-report-item"
                  >
                    <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{item.text}</p>
                    <SourceLinks ids={item.source_ids} sources={sources} />
                  </li>
                ))}
              </ul>
            </div>
          ))}
          {(report.dropped_sources > 0 || report.dropped_items > 0) && (
            <p className="muted small" data-testid="daily-report-dropped">
              模型另引用了 {report.dropped_sources} 个不存在的来源，已丢弃；
              {report.dropped_items} 条内容没有真实来源，未显示。
            </p>
          )}
          {data.sources.length > 0 && (
            <div className="stack" data-testid="daily-report-sources">
              <h3>来源事件</h3>
              <ul className="list">
                {data.sources.map((source) => {
                  const href = sourceHref(source);
                  return (
                    <li className="small" key={source.id} data-testid="daily-report-source">
                      {href ? (
                        <Link href={href}>{sourceLabel(source)}</Link>
                      ) : (
                        <span>{sourceLabel(source)}</span>
                      )}{" "}
                      <span className="muted">
                        {source.project_name ?? "未知项目"} · {source.actor_name ?? "系统"} ·{" "}
                        {formatTime(source.created_at)}
                      </span>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
          <span className="muted small" data-testid="daily-report-meta">
            模型：{report.model}
            {report.usage.input_tokens !== null && ` · 输入 ${report.usage.input_tokens} token`}
            {report.usage.output_tokens !== null && ` · 输出 ${report.usage.output_tokens} token`}
          </span>
        </div>
      )}
    </section>
  );
}
