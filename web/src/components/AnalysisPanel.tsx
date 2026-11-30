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
  succeeded: "已结束",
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
};
const EVIDENCE_LABEL = {
  current: "当前",
  superseded_version: "PDF 已换版",
  superseded_parse: "PDF 已重新解析",
  missing: "来源已不可用",
};

const active = (run: Run) => run.status === "queued" || run.status === "running";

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
            {data.analysis?.phase === "in_flight" && " · 等待模型结果"}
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
        </>
      )}
    </div>
  );
}

export function AnalysisPanel({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const url = `/projects/${projectId}/agent-executions`;
  const runs = useResource(
    () => api<Run[]>(`${url}?automatic=true&limit=8`),
    url,
    (items) => items.some(active),
  );
  const actor = useResource(() => api<{ id: string }>("/auth/me"), "analysis-actor");
  const [selected, setSelected] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const current = selected ?? runs.data?.[0]?.id ?? null;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!question.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      const run = await sendJson<{ execution: Run }>(`${url}/analysis`, "POST", {
        question: question.trim(),
        automatic: true,
      });
      setSelected(run.execution.id);
      setQuestion("");
      await runs.reload();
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
          <button type="submit" disabled={busy || !question.trim()}>开始后台分析</button>
        </form>
      )}
      {error && <ErrorNotice error={error} />}
      {runs.loading && <Loading />}
      {runs.error && <ErrorNotice error={runs.error} onRetry={runs.reload} />}
      {runs.data?.length ? (
        <label>
          最近的分析
          <select value={current ?? ""} onChange={(event) => setSelected(event.target.value)}>
            {runs.data.map((run) => (
              <option key={run.id} value={run.id}>{formatTime(run.created_at)} · {STATUS[run.status]}</option>
            ))}
          </select>
        </label>
      ) : runs.data && <p className="muted small">还没有后台分析。</p>}
      {current && <RunDetail key={current} url={`${url}/${current}`} projectId={projectId} ownerId={actor.data?.id} canWrite={canWrite} onChanged={runs.reload} />}
    </section>
  );
}
