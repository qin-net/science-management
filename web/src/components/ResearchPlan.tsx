"use client";

import { type FormEvent, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { PapersPage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const FIELDS = [
  ["title", "方案标题", 200, true],
  ["method", "研究方法", 4000, true],
  ["validation", "验证标准", 4000, true],
  ["search_scope", "检索范围", 2000, false],
  ["unknowns", "未解决事项", 2000, false],
] as const;
const PAGE_SIZE = 10;
type Fields = Record<(typeof FIELDS)[number][0], string>;
type Hypothesis = { id: string; statement: string };
type Version = Fields & {
  version_no: number;
  question: string;
  question_version: number;
  hypotheses: (Hypothesis & { version: number; falsification: string })[];
  papers: {
    id: string;
    title: string | null;
    version_id: string | null;
    status: "current" | "superseded" | "missing" | "metadata_only";
  }[];
};
type Plan = { latest: Version | null; versions: { version_no: number }[]; has_more: boolean };
const EMPTY: Fields = { title: "", method: "", validation: "", search_scope: "", unknowns: "" };
const SOURCE_LABEL = { superseded: "PDF 已换版", missing: "来源已删除", metadata_only: "仅元数据" };

function PlanBody({ version, projectId }: { version: Version; projectId: string }) {
  return (
    <article className="stack">
      <h4>{version.title} · 第 {version.version_no} 版</h4>
      <p>原问题（修订 {version.question_version}）：{version.question}</p>
      {FIELDS.slice(1).map(([key, label]) => (
        <div key={key}><strong>{label}</strong><p style={{ whiteSpace: "pre-wrap" }}>{version[key] || "未记录"}</p></div>
      ))}
      <h5>采用的假设</h5>
      {version.hypotheses.length ? <ul>{version.hypotheses.map((item) => (
        <li key={item.id}>{item.statement}（修订 {item.version}） · 可证伪条件：{item.falsification}</li>
      ))}</ul> : <p>未关联假设。</p>}
      <h5>文献来源</h5>
      {version.papers.length ? <ul>{version.papers.map((paper) => (
        <li key={paper.id}>
          {paper.status === "current" ? (
            <a href={`/api/v1/projects/${projectId}/papers/${paper.id}/versions/${paper.version_id}/file`} target="_blank" rel="noreferrer">{paper.title ?? "未命名文献"}（打开原 PDF）</a>
          ) : <>{paper.title ?? "未命名文献"} · {SOURCE_LABEL[paper.status]}</>}
        </li>
      ))}</ul> : <p>未关联文献。</p>}
    </article>
  );
}

function PlanEditor({ url, projectId, latest, hypotheses, initialPaperIds, onClose, onSaved }: {
  url: string; projectId: string; latest: Version | null; hypotheses: Hypothesis[];
  initialPaperIds: string[]; onClose: () => void; onSaved: () => Promise<void>;
}) {
  const [fields, setFields] = useState<Fields>(latest ?? EMPTY);
  const [hypothesisIds, setHypothesisIds] = useState(latest?.hypotheses.map(({ id }) => id) ?? []);
  const [paperIds, setPaperIds] = useState(latest ? latest.papers.filter(({ status }) => status !== "missing").map(({ id }) => id) : initialPaperIds);
  const papers = useResource(() => api<PapersPage>(`/projects/${projectId}/papers?limit=200`), projectId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(url, "PUT", {
        ...Object.fromEntries(FIELDS.map(([key]) => [key, fields[key]])),
        expected_version: latest?.version_no ?? 0,
        hypothesis_ids: hypothesisIds,
        paper_ids: paperIds,
      });
      await onSaved();
    } catch (err) {
      setError(err as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={save} aria-label="编辑研究方案">
      {FIELDS.map(([key, label, max, required]) => (
        <label key={key}>{label}<textarea value={fields[key]} required={required} maxLength={max}
          onChange={(e) => setFields({ ...fields, [key]: e.target.value })} /></label>
      ))}
      {hypotheses.length > 0 && <label>方案采用的假设（最多十条）
        <select multiple value={hypothesisIds} onChange={(e) => setHypothesisIds(Array.from(e.target.selectedOptions, (option) => option.value))}>
          {hypotheses.map((item) => <option key={item.id} value={item.id}>{item.statement}</option>)}
        </select>
      </label>}
      {!!(papers.data?.items.length || paperIds.length) && <label>方案采用的文献（最多十篇）
        <select multiple value={paperIds} onChange={(e) => setPaperIds(Array.from(e.target.selectedOptions, (option) => option.value))}>
          {papers.data?.items.map((paper) => <option key={paper.id} value={paper.id}>{paper.title ?? "未命名文献"}</option>)}
          {paperIds.filter((id) => !papers.data?.items.some((paper) => paper.id === id)).map((id) => <option key={id} value={id}>{id}</option>)}
        </select>
      </label>}
      {papers.error && <ErrorNotice error={papers.error} onRetry={papers.reload} />}
      {error && <ErrorNotice error={error} />}
      {error?.status === 409 && <p>其他人已保存新版本；请取消编辑并刷新方案。</p>}
      <div className="row">
        <button type="submit" disabled={busy || paperIds.length > 10 || hypothesisIds.length > 10}>保存方案新版本</button>
        <button type="button" disabled={busy} onClick={onClose}>取消方案编辑</button>
      </div>
    </form>
  );
}

function HistoricalVersion({ url, number, projectId }: { url: string; number: number; projectId: string }) {
  const version = useResource(() => api<Version>(`${url}/versions/${number}`), `${url}:${number}`);
  return <>
    {version.loading && <Loading />}
    {version.error && <ErrorNotice error={version.error} onRetry={version.reload} />}
    {version.data && <PlanBody version={version.data} projectId={projectId} />}
  </>;
}

export function ResearchPlan({ projectId, questionId, canWrite, hypotheses, paperIds }: {
  projectId: string; questionId: string; canWrite: boolean; hypotheses: Hypothesis[]; paperIds: string[];
}) {
  const url = `/projects/${projectId}/research-questions/${questionId}/plan`;
  const [offset, setOffset] = useState(0);
  const plan = useResource(() => api<Plan>(`${url}?offset=${offset}`), `${url}:${offset}`);
  const [historical, setHistorical] = useState<number | null>(null);
  // Keep the revision that was visible when the editor opened, even if listing data reloads.
  const [editor, setEditor] = useState<{ base: Version | null } | null>(null);
  const data = plan.data;

  async function saved() {
    setEditor(null);
    setHistorical(null);
    if (offset) setOffset(0);
    else await plan.reload();
  }

  return (
    <section className="stack" aria-label="研究方案">
      {plan.loading && <Loading />}
      {plan.error && <ErrorNotice error={plan.error} onRetry={plan.reload} />}
      {editor ? (
        <PlanEditor url={url} projectId={projectId} latest={editor.base} hypotheses={hypotheses}
          initialPaperIds={paperIds} onSaved={saved} onClose={() => setEditor(null)} />
      ) : data && <>
        {data.latest ? <>
          <label>查看方案版本<select value={historical ?? "latest"} onChange={(e) => setHistorical(e.target.value === "latest" ? null : Number(e.target.value))}>
            <option value="latest">当前（第 {data.latest.version_no} 版）</option>
            {data.versions.filter((item) => item.version_no !== data.latest?.version_no).map(({ version_no }) => (
              <option key={version_no} value={version_no}>第 {version_no} 版</option>
            ))}
            {historical && !data.versions.some((item) => item.version_no === historical) && <option value={historical}>第 {historical} 版</option>}
          </select></label>
          {historical ? <HistoricalVersion key={historical} url={url} number={historical} projectId={projectId} /> : <PlanBody version={data.latest} projectId={projectId} />}
        </> : <p>尚未记录研究方案。</p>}
        <div className="row">
          {canWrite && <button type="button" onClick={() => setEditor({ base: data.latest })}>{data.latest ? "修订当前方案" : "新建研究方案"}</button>}
          <button type="button" onClick={() => void plan.reload()}>刷新方案</button>
          {offset > 0 && <button type="button" onClick={() => setOffset((n) => n - PAGE_SIZE)}>上一批版本</button>}
          {data.has_more && <button type="button" onClick={() => setOffset((n) => n + PAGE_SIZE)}>下一批版本</button>}
        </div>
      </>}
    </section>
  );
}
