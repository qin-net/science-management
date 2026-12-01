"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";

import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { useResource } from "@/lib/useResource";

type Run = {
  id: string;
  created_by: string;
  created_at: string;
  step_budget: number;
  status: "queued" | "running" | "cancelled" | "succeeded" | "failed";
};

type Detail = {
  execution: Run;
  analysis: {
    phase: "ready" | "in_flight" | "terminal";
    step: number;
    reason: string | null;
    external_in_flight: boolean;
    external_status: string | null;
    external_leads: { source: "crossref"; title: string; doi: string | null; year: number | null }[];
  } | null;
  evidence: {
    id: string;
    paper_id: string;
    block_id: string;
    page_no: number;
    status: "current" | "superseded_version" | "superseded_parse" | "missing";
  }[];
  artifacts: { id: string; version_no: number }[];
};

const STATUS = {
  queued: "排队中",
  running: "分析中",
  succeeded: "已完成",
  failed: "分析失败",
  cancelled: "已取消",
};
const REASONS: Record<string, string> = {
  no_readable_papers: "项目中没有已解析的可读文献。",
  insufficient_evidence: "材料不足，没有生成结论。",
  source_changed: "分析期间文献有变更，请发起新的分析。",
  model_outcome_unknown: "模型请求结果未知，未自动补发。",
  model_not_configured: "服务器没有配置模型。",
  model_rate_limited: "已达到模型调用额度。",
  project_archived: "项目已归档。",
  report_published: "报告已保存。",
  user_cancelled: "已取消；不会发布后续结果。",
  step_limit: "已用完分析轮次。",
  invalid_external_decision: "模型请求了未授权或不可用的公开搜索。",
  access_changed: "分析期间权限或项目状态发生变化。",
};
const EXTERNAL_STATUS: Record<string, string> = {
  pending: "等待 Crossref 结果",
  results: "已获取 Crossref 阅读线索",
  no_match: "Crossref 未找到匹配的文献",
  search_rate_limited: "已达到搜索额度，未发送公开检索",
  outcome_unknown: "公开检索结果未知，未重新发送",
  cancelled: "公开检索结果已停止接收",
};
const EVIDENCE_LABEL = {
  current: "当前",
  superseded_version: "PDF 已换版",
  superseded_parse: "PDF 已重新解析",
  missing: "来源已不可用",
};

const active = (run: Run) => run.status === "queued" || run.status === "running";
const PAGE_SIZE = 8;

function RunDetail({
  url,
  projectId,
  ownerId,
  canWrite,
  onChanged,
}: {
  url: string;
  projectId: string;
  ownerId: string | undefined;
  canWrite: boolean;
  onChanged: () => Promise<void>;
}) {
  const detail = useResource(() => api<Detail>(url), url, (data) => active(data.execution));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const data = detail.data;

  async function cancel() {
    setBusy(true);
    setError(null);
    try {
      await sendJson(`${url}/cancel`, "POST");
      await Promise.all([detail.reload(), onChanged()]);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack" data-testid="analysis-detail">
      {detail.loading && <Loading />}
      {detail.error && <ErrorNotice error={detail.error} onRetry={detail.reload} />}
      {error && <ErrorNotice error={error} />}
      {data && (
        <>
          <div role="status">
            {STATUS[data.execution.status]} · 已预留 {data.analysis?.step ?? 0} /{" "}
            {data.execution.step_budget} 轮
            {data.analysis?.phase === "in_flight" && !data.analysis.external_in_flight && " · 等待模型结果"}
            {data.analysis?.external_status && ` · ${EXTERNAL_STATUS[data.analysis.external_status] ?? "公开检索未能完成"}`}
          </div>
          {data.analysis?.reason && (
            <p className="muted small">{REASONS[data.analysis.reason] ?? `原因：${data.analysis.reason}`}</p>
          )}
          {canWrite && ownerId === data.execution.created_by && active(data.execution) && (
            <button type="button" disabled={busy} onClick={() => void cancel()}>
              取消分析
            </button>
          )}
          {data.artifacts.map((item) => (
            <a key={item.id} href={`/api/v1${url}/artifacts/${item.id}/file`}>
              下载分析报告（版本 {item.version_no}）
            </a>
          ))}
          {!!data.evidence.length && (
            <ul className="list" aria-label="报告出处">
              {data.evidence.map((item) => (
                <li key={item.id} className="list-item">
                  {item.status === "current" ? (
                    <Link href={`/projects/${projectId}/papers/${item.paper_id}?block=${item.block_id}`}>
                      在阅读器定位第 {item.page_no} 页
                    </Link>
                  ) : (
                    <span>第 {item.page_no} 页 · {EVIDENCE_LABEL[item.status]}</span>
                  )}
                  <code className="muted small">{item.id}</code>
                </li>
              ))}
            </ul>
          )}
          {!!data.analysis?.external_leads.length && (
            <section aria-label="公开阅读线索" className="stack">
              <h3>公开阅读线索（不作为报告证据）</h3>
              <ul className="list">
                {data.analysis.external_leads.map((lead, index) => (
                  <li key={index} className="list-item">
                    <span>{lead.title || "无标题"}</span>
                    <span className="muted small">Crossref{lead.year ? ` · ${lead.year}` : ""}{lead.doi ? ` · DOI ${lead.doi}` : ""}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </div>
  );
}

export function AnalysisPanel({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const url = `/projects/${projectId}/agent-executions`;
  const [offset, setOffset] = useState(0);
  // The list API returns a bare array; fetch one extra row to know whether an older page exists.
  const runs = useResource(
    () => api<Run[]>(`${url}?automatic=true&offset=${offset}&limit=${PAGE_SIZE + 1}`),
    `${url}:${offset}`,
    (items) => items.slice(0, PAGE_SIZE).some(active),
  );
  const actor = useResource(() => api<{ id: string }>("/auth/me"), "analysis-actor");
  const [selected, setSelected] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [enablePublicSearch, setEnablePublicSearch] = useState(false);
  const [publicKeywords, setPublicKeywords] = useState("");
  const canSubmit = !!question.trim() && (!enablePublicSearch || !!publicKeywords.trim());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const page = Math.floor(offset / PAGE_SIZE) + 1;
  const pageRuns = runs.data?.slice(0, PAGE_SIZE) ?? [];
  const hasMore = (runs.data?.length ?? 0) > PAGE_SIZE;
  const current = pageRuns.some((run) => run.id === selected) ? selected : pageRuns[0]?.id ?? null;

  function changePage(next: number) {
    setSelected(null);
    setOffset(next);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSubmit || busy) return;
    setBusy(true);
    setError(null);
    try {
      const run = await sendJson<{ execution: Run }>(`${url}/analysis`, "POST", {
        question: question.trim(),
        automatic: true,
        ...(enablePublicSearch && { public_keywords: publicKeywords.trim() }),
      });
      setSelected(run.execution.id);
      setQuestion("");
      setPublicKeywords("");
      setEnablePublicSearch(false);
      if (offset) setOffset(0);
      else await runs.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel stack" aria-label="项目文献分析">
      <h2>项目文献分析</h2>
      {canWrite && (
        <form className="stack" onSubmit={submit}>
          <label>
            研究问题
            <textarea value={question} maxLength={1000} required onChange={(event) => setQuestion(event.target.value)} />
          </label>
          <p className="muted small">分析会将项目内相关 PDF 摘录发给已配置的模型服务。取消不能撤销已发调用或其费用。</p>
          <label>
            <input type="checkbox" checked={enablePublicSearch} onChange={(event) => setEnablePublicSearch(event.target.checked)} />
            允许公开文献检索
          </label>
          {enablePublicSearch && (
            <label>
              可公开关键词
              <input value={publicKeywords} maxLength={120} required onChange={(event) => setPublicKeywords(event.target.value)} />
              <span className="muted small">只有这里填写的关键词会发给 Crossref，请勿输入未公开内容。结果仅是阅读线索。</span>
            </label>
          )}
          <button type="submit" disabled={busy || !canSubmit}>开始后台分析</button>
        </form>
      )}
      {error && <ErrorNotice error={error} />}
      {runs.loading && <Loading />}
      {runs.error && (
        <>
          <ErrorNotice error={runs.error} onRetry={runs.reload} />
          <p className="muted small">分析历史暂时无法读取；已保存的运行不会因此丢失。</p>
        </>
      )}
      {!runs.error && runs.data?.length === 0 && (
        <div className="empty" data-testid="analysis-empty">
          {canWrite
            ? "还没有后台分析。填写研究问题后即可开始，进度会在后台推进。"
            : "这个项目还没有后台分析记录。"}
        </div>
      )}
      {!!pageRuns.length && (
        <label>
          选择分析记录
          <select data-testid="analysis-history" value={current ?? ""} onChange={(event) => setSelected(event.target.value)}>
            {pageRuns.map((run) => (
              <option key={run.id} value={run.id}>{formatTime(run.created_at)} · {STATUS[run.status]}</option>
            ))}
          </select>
        </label>
      )}
      {(runs.data || runs.error) && (
        <nav className="row" aria-label="分析历史分页">
          <button type="button" disabled={runs.loading} onClick={() => void runs.reload()}>刷新分析历史</button>
          {offset > 0 && <button type="button" onClick={() => changePage(offset - PAGE_SIZE)}>上一页分析</button>}
          {(offset > 0 || hasMore) && (
            <span className="muted small" aria-live="polite">第 {page} 页</span>
          )}
          {hasMore && <button type="button" onClick={() => changePage(offset + PAGE_SIZE)}>下一页分析</button>}
        </nav>
      )}
      {current && <RunDetail key={current} url={`${url}/${current}`} projectId={projectId} ownerId={actor.data?.id} canWrite={canWrite} onChanged={runs.reload} />}
    </section>
  );
}
