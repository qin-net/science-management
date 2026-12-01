"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";

import { Manuscript } from "@/components/Manuscript";
import { ResearchPlan } from "@/components/ResearchPlan";
import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { PapersPage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

type QuestionStatus = "open" | "closed";
type HypothesisStatus = "draft" | "pending" | "dropped";
type Hypothesis = { id: string; statement: string; falsification: string; status: HypothesisStatus; version: number };
type ResearchQuestion = { id: string; question: string; scope: string; status: QuestionStatus; version: number; paper_ids: string[]; hypotheses: Hypothesis[] };
type Page = { items: ResearchQuestion[]; has_more: boolean };
const LIMIT = 10;
const Q_STATUS = { open: "开放", closed: "关闭" };
const H_STATUS = { draft: "草案", pending: "待验证", dropped: "不再跟进" };

function QuestionForm({ base, projectId, record, done }: {
  base: string; projectId: string; record?: ResearchQuestion; done: (saved: boolean) => Promise<void>;
}) {
  const [question, setQuestion] = useState(record?.question ?? "");
  const [scope, setScope] = useState(record?.scope ?? "");
  const [status, setStatus] = useState<QuestionStatus>(record?.status ?? "open");
  const [links, setLinks] = useState(record?.paper_ids ?? []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const papers = useResource(() => api<PapersPage>(`/projects/${projectId}/papers?limit=200`), projectId);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(record ? `${base}/${record.id}` : base, record ? "PUT" : "POST", {
        question: question.trim(), scope: scope.trim(), status, paper_ids: links,
        ...(record ? { expected_version: record.version } : {}),
      });
      await done(true);
    } catch (err) {
      setError(err as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={save} aria-label="编辑研究问题">
      <label>问题<textarea value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={500} required /></label>
      <label>范围<textarea value={scope} onChange={(e) => setScope(e.target.value)} maxLength={2000} /></label>
      <label>问题状态<select value={status} onChange={(e) => setStatus(e.target.value as QuestionStatus)}>
        <option value="open">开放</option><option value="closed">关闭</option>
      </select></label>
      {(papers.data?.items.length || links.length) ? (
        <label>关联文献（最多十篇）
          <select multiple value={links} onChange={(e) => setLinks(Array.from(e.target.selectedOptions, (o) => o.value))}>
            {papers.data?.items.map((p) => <option key={p.id} value={p.id}>{p.title ?? "未命名文献"}</option>)}
            {links.filter((id) => !papers.data?.items.some((p) => p.id === id)).map((id) => <option key={id} value={id}>{id}</option>)}
          </select>
        </label>
      ) : null}
      {papers.error && <ErrorNotice error={papers.error} onRetry={papers.reload} />}
      {error && <ErrorNotice error={error} />}
      {error?.status === 409 && <p>内容已变化；取消编辑后刷新再试。</p>}
      <div className="row">
        <button type="submit" disabled={busy || !question.trim() || links.length > 10}>保存研究问题</button>
        <button type="button" disabled={busy} onClick={() => void done(false)}>取消编辑</button>
      </div>
    </form>
  );
}

function HypothesisForm({ base, record, done }: { base: string; record?: Hypothesis; done: (saved: boolean) => Promise<void> }) {
  const [statement, setStatement] = useState(record?.statement ?? "");
  const [falsification, setFalsification] = useState(record?.falsification ?? "");
  const [status, setStatus] = useState<HypothesisStatus>(record?.status ?? "draft");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(record ? `${base}/${record.id}` : base, record ? "PUT" : "POST", {
        statement: statement.trim(), falsification: falsification.trim(), status,
        ...(record ? { expected_version: record.version } : {}),
      });
      await done(true);
    } catch (err) {
      setError(err as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={save} aria-label="编辑假设">
      <label>假设陈述<textarea value={statement} onChange={(e) => setStatement(e.target.value)} maxLength={1000} required /></label>
      <label>可证伪条件<textarea value={falsification} onChange={(e) => setFalsification(e.target.value)} maxLength={2000} required /></label>
      <label>假设状态<select value={status} onChange={(e) => setStatus(e.target.value as HypothesisStatus)}>
        <option value="draft">草案</option><option value="pending">待验证</option><option value="dropped">不再跟进</option>
      </select></label>
      {error && <ErrorNotice error={error} />}
      {error?.status === 409 && <p>内容已变化；取消编辑后刷新再试。</p>}
      <div className="row">
        <button type="submit" disabled={busy || !statement.trim() || !falsification.trim()}>保存假设</button>
        <button type="button" disabled={busy} onClick={() => void done(false)}>取消编辑</button>
      </div>
    </form>
  );
}

export function ResearchQuestions({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const url = `/projects/${projectId}/research-questions`;
  const [offset, setOffset] = useState(0);
  const [writingId, setWritingId] = useState<string | null>(null);
  const [planId, setPlanId] = useState<string | null>(null);
  const data = useResource(() => api<Page>(`${url}?offset=${offset}`), `${projectId}:${offset}`);
  type Editor = { kind: "question"; record?: ResearchQuestion } | { kind: "hypothesis"; question: ResearchQuestion; record?: Hypothesis };
  const [editor, setEditor] = useState<Editor | null>(null);

  async function done(saved: boolean) {
    if (saved) {
      if (editor?.kind === "question" && !editor.record && offset > 0) setOffset(0);
      else await data.reload();
    }
    setEditor(null);
  }

  return (
    <section className="panel stack" id="project-questions" aria-label="研究问题">
      <h2>研究问题</h2>
      {editor?.kind === "question" ? <QuestionForm base={url} projectId={projectId} record={editor.record} done={done} /> :
        editor?.kind === "hypothesis" ? <>
          <p>问题：{editor.question.question}</p>
          <HypothesisForm base={`${url}/${editor.question.id}/hypotheses`} record={editor.record} done={done} />
        </> : <>
          {data.loading && <Loading />}
          {data.error && <ErrorNotice error={data.error} onRetry={data.reload} />}
          {canWrite && <button type="button" onClick={() => setEditor({ kind: "question" })}>新建研究问题</button>}
          {data.data && !data.data.items.length && <p className="muted">没有研究问题。</p>}
          {data.data?.items.map((row) => (
            <article key={row.id} className="stack">
              <h3>{row.question}</h3>
              <p>{Q_STATUS[row.status]} · {row.scope || "尚未记录范围"}</p>
              {row.paper_ids.map((id, index) => <Link key={id} href={`/projects/${projectId}/papers/${id}`}>关联文献 {index + 1}</Link>)}
              {canWrite && <div className="row">
                <button type="button" onClick={() => setEditor({ kind: "question", record: row })}>编辑研究问题</button>
                <button type="button" onClick={() => setEditor({ kind: "hypothesis", question: row })}>添加假设</button>
              </div>}
              <button type="button" aria-expanded={planId === row.id} onClick={() => setPlanId(planId === row.id ? null : row.id)}>
                {planId === row.id ? "收起研究方案" : "查看研究方案"}
              </button>
              {planId === row.id && <ResearchPlan projectId={projectId} questionId={row.id} canWrite={canWrite} hypotheses={row.hypotheses} paperIds={row.paper_ids} />}
              <button type="button" aria-expanded={writingId === row.id}
                onClick={() => setWritingId(writingId === row.id ? null : row.id)}>
                {writingId === row.id ? "收起写作工作区" : "打开写作工作区"}
              </button>
              {writingId === row.id && <Manuscript projectId={projectId} questionId={row.id} canWrite={canWrite} />}
              {row.hypotheses.map((item) => <div className="list-item" key={item.id}>
                <p>{item.statement} · {H_STATUS[item.status]}</p>
                <p>可证伪条件：{item.falsification}</p>
                {canWrite && <button type="button" onClick={() => setEditor({ kind: "hypothesis", question: row, record: item })}>编辑假设</button>}
              </div>)}
            </article>
          ))}
          <div className="row">
            <button type="button" onClick={() => void data.reload()}>刷新研究问题</button>
            {offset > 0 && <button type="button" onClick={() => setOffset((n) => n - LIMIT)}>上一页问题</button>}
            {data.data?.has_more && <button type="button" onClick={() => setOffset((n) => n + LIMIT)}>下一页问题</button>}
          </div>
        </>}
    </section>
  );
}
