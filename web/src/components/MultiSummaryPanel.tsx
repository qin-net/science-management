"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";

import { AnswerView } from "@/components/AskPanel";
import { summaryToNote } from "@/components/SummaryPanel";
import { ErrorNotice, formatTime } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type { Answer, Paper } from "@/lib/types";

const MAX_PAPERS = 4;

type SummaryIdentity = { paper_id: string; paper_title: string | null };
type CompletedSummary = SummaryIdentity & {
  status: "completed";
  version_id: string;
  generated_at: string;
  cached: boolean;
  answer: Answer;
};
type SummaryItem = CompletedSummary | (SummaryIdentity & {
  status: "failed";
  error: { status: number; code: string; message: string; details: Record<string, unknown> };
});

function SummaryResult({ item, projectId, canSave, onSaved }: {
  item: CompletedSummary;
  projectId: string;
  canSave: boolean;
  onSaved: () => void;
}) {
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function save() {
    setSaving(true);
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/notes`, "POST", {
        body: summaryToNote(item.answer),
        paper_id: item.paper_id,
      });
      setSaved(true);
      onSaved();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="stack">
      <div className="row-between small">
        <span className="muted">
          {item.cached ? "已读取缓存 · " : ""}
          生成于 {formatTime(item.generated_at)}
        </span>
        <Link href={`/projects/${projectId}/papers/${item.paper_id}?version=${item.version_id}`}>
          打开原 PDF 版本
        </Link>
      </div>
      <AnswerView answer={item.answer} projectId={projectId} />
      {error && <ErrorNotice error={error} />}
      {canSave && item.answer.segments.length > 0 && (
        <div className="row">
          <button type="button" disabled={saved || saving} onClick={() => void save()}>
            {saved ? "已存为笔记" : saving ? "保存中…" : "存为笔记"}
          </button>
        </div>
      )}
    </div>
  );
}

export function MultiSummaryPanel({ projectId, papers, canSave, onSaved }: {
  projectId: string;
  papers: Paper[];
  canSave: boolean;
  onSaved: () => void;
}) {
  const [selected, setSelected] = useState<string[]>([]);
  const [language, setLanguage] = useState<"zh" | "en">("zh");
  const [batch, setBatch] = useState<{ items: SummaryItem[]; refresh: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const readable = papers.filter((paper) => paper.current_version?.current_parse_job_id);
  const available = readable.filter((paper) => !selected.includes(paper.id));
  const failed = batch?.items.filter((item) => item.status === "failed") ?? [];

  function resetResults() {
    setBatch(null);
    setError(null);
  }

  async function generate(ids: string[], refresh: boolean, onlyFailed = false) {
    setBusy(true);
    setError(null);
    try {
      const { items } = await sendJson<{ items: SummaryItem[] }>(
        `/projects/${projectId}/papers/summary`,
        "POST",
        { paper_ids: ids, language, refresh },
      );
      const updated = new Map(items.map((item) => [item.paper_id, item]));
      setBatch((current) => ({
        items: onlyFailed && current
          ? current.items.map((item) => updated.get(item.paper_id) ?? item)
          : items,
        refresh,
      }));
    } catch (failure) {
      const requestError = failure as ApiFailure;
      if ([401, 403, 404].includes(requestError.status)) setBatch(null);
      setError(requestError);
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (selected.length && !busy) void generate(selected, false);
  }

  return (
    <section className="panel" aria-labelledby="multi-summary-heading" data-testid="multi-summary">
      <h2 id="multi-summary-heading">多篇贡献总结</h2>
      <form className="stack" onSubmit={submit}>
        <p className="muted small">
          每次最多选 {MAX_PAPERS} 篇已解析文献。新生成会向配置的模型服务发送该篇的相关原文，并计入模型额度。
        </p>
        <div className="row">
          <label>
            添加文献
            <select
              value=""
              disabled={busy || selected.length === MAX_PAPERS || !available.length}
              onChange={(event) => {
                const id = event.target.value;
                if (!id) return;
                setSelected((current) => [...current, id]);
                resetResults();
              }}
            >
              <option value="" disabled>选择已解析文献</option>
              {available.map((paper) => (
                <option key={paper.id} value={paper.id}>{paper.title ?? "（标题未知）"}</option>
              ))}
            </select>
          </label>
          <label>
            总结语言
            <select
              value={language}
              disabled={busy}
              onChange={(event) => {
                setLanguage(event.target.value as "zh" | "en");
                resetResults();
              }}
            >
              <option value="zh">中文</option>
              <option value="en">English</option>
            </select>
          </label>
        </div>
        {selected.length > 0 && (
          <ol className="list" aria-label="已选文献（按选择顺序）">
            {selected.map((id, index) => {
              const paper = papers.find((candidate) => candidate.id === id);
              const title = paper ? paper.title ?? "（标题未知）" : "（文献已移除）";
              return (
                <li key={id} className="row-between">
                  <span>{index + 1}. {title}</span>
                  <button
                    type="button"
                    disabled={busy}
                    aria-label={`移除 ${title}`}
                    onClick={() => {
                      setSelected((current) => current.filter((candidate) => candidate !== id));
                      resetResults();
                    }}
                  >
                    移除
                  </button>
                </li>
              );
            })}
          </ol>
        )}
        <div className="row">
          <button className="primary" type="submit" disabled={busy || !selected.length}>
            {busy ? "正在总结…" : "生成贡献总结"}
          </button>
          {batch && (
            <button type="button" disabled={busy} onClick={() => void generate(selected, true)}>
              重新生成全部
            </button>
          )}
          {failed.length > 0 && (
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                void generate(failed.map((item) => item.paper_id), batch?.refresh ?? false, true);
              }}
            >
              只重试失败项（{failed.length}）
            </button>
          )}
        </div>
      </form>
      {error && <ErrorNotice error={error} />}
      {batch && (
        <ul className="list" aria-label="多篇总结结果">
          {batch.items.map((item) => (
            <li key={item.paper_id} className="list-item" data-testid="multi-summary-item">
              <h3>{item.paper_title ?? "（标题未知）"}</h3>
              {item.status === "completed" ? (
                <SummaryResult
                  key={new Date(item.generated_at).getTime()}
                  item={item}
                  projectId={projectId}
                  canSave={canSave}
                  onSaved={onSaved}
                />
              ) : (
                <ErrorNotice error={new ApiFailure(
                  item.error.status, item.error.code, item.error.message, item.error.details,
                )} />
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
