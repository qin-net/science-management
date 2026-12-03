"use client";

import { type FormEvent, useState } from "react";

import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { SourceName, SourceReport } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const SOURCES = { arxiv: "arXiv", crossref: "Crossref", openalex: "OpenAlex", pubmed: "PubMed" };
const NAMES = Object.keys(SOURCES) as SourceName[];
const DEFAULT_SOURCES: SourceName[] = ["arxiv", "crossref", "openalex"];

type Paper = {
  title: string | null;
  doi: string | null;
  arxiv_id: string | null;
  year: number | null;
  sources: SourceName[];
  url: string | null;
};
type Snapshot = {
  id: string;
  created_at: string;
  complete: boolean;
  scope: { query: string; sources: SourceName[]; year_from: number | null; year_to: number | null; limit: number };
  sources: Partial<Record<SourceName, Pick<SourceReport, "status" | "count" | "cached" | "fetched_at">>>;
  results: Paper[];
  diff: { baseline_at: string; added: Paper[]; removed: Paper[] } | null;
};

type Watch = { id: string; scope: Snapshot["scope"]; latest: Pick<Snapshot, "id" | "complete" | "created_at"> | null };

function Papers({ rows }: { rows: Paper[] }) {
  if (!rows.length) return <p>无。</p>;
  return <ul>{rows.map((row, i) => <li key={`${row.doi ?? row.arxiv_id ?? "paper"}:${i}`}>
    {row.url ? <a href={row.url} target="_blank" rel="noreferrer">{row.title ?? "未命名文献"}</a> : row.title ?? "未命名文献"}
    {row.year && ` · ${row.year}`} · {row.sources.map((name) => SOURCES[name]).join(" / ")}
    {!row.doi && !row.arxiv_id && " · 无稳定标识，不参与比较"}
  </li>)}</ul>;
}

export function RadarPanel({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const url = `/projects/${projectId}/radar`;
  const snapshots = useResource(() => api<Snapshot[]>(url), url);
  const watches = useResource(() => api<Watch[]>(`${url}/watches`), `${url}/watches`);
  const [limit, setLimit] = useState(20);
  const [query, setQuery] = useState("");
  const [sources, setSources] = useState(DEFAULT_SOURCES);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const current = snapshots.data?.find((sample) => sample.id === selected) ?? snapshots.data?.[0];

  function useScope(scope: Snapshot["scope"]) {
    setQuery(scope.query);
    setSources(scope.sources);
    setFrom(scope.year_from?.toString() ?? "");
    setTo(scope.year_to?.toString() ?? "");
    setLimit(scope.limit);
  }

  async function perform(action: "sample" | "save" | "delete", watchId?: string) {
    if (busy || (action !== "delete" && (!query.trim() || !sources.length))) return;
    setBusy(true);
    setError(null);
    try {
      const payload = { query, sources, limit, year_from: from ? Number(from) : null,
        year_to: to ? Number(to) : null };
      if (action === "sample") {
        const sample = await sendJson<Snapshot>(url, "POST", payload);
        setSelected(sample.id);
        await snapshots.reload();
      } else if (action === "save") {
        await sendJson(`${url}/watches`, "POST", payload);
      } else if (watchId) {
        await sendJson(`${url}/watches/${watchId}`, "DELETE");
      }
      await watches.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  function capture(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const button = (event.nativeEvent as SubmitEvent).submitter;
    void perform(button?.getAttribute("value") === "watch" ? "save" : "sample");
  }

  return <section id="literature-radar" className="panel stack" aria-label="文献雷达">
    <h2>文献雷达</h2>
    <p>同一检索范围下比较两次完整采样；移出仅表示不在本次返回窗口。</p>
    {canWrite && <form className="stack" onSubmit={capture}>
      <label>雷达关键词<input required maxLength={300} value={query} onChange={(e) => setQuery(e.target.value)} /></label>
      <fieldset><legend>雷达来源</legend>{NAMES.map((name) => <label key={name}>
        <input type="checkbox" checked={sources.includes(name)} onChange={(e) => {
          setSources((old) => e.target.checked ? [...old, name] : old.filter((item) => item !== name));
        }} /> {SOURCES[name]}
      </label>)}
        {sources.includes("pubmed") && (
          <a href="https://www.ncbi.nlm.nih.gov/About/disclaimer.html" target="_blank"
            rel="noreferrer" className="small">NCBI 使用声明</a>
        )}
      </fieldset>
      <div className="row">
        <label>起始年份<input type="number" min={1500} value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label>结束年份<input type="number" min={1500} value={to} onChange={(e) => setTo(e.target.value)} /></label>
        <label>每源上限<input type="number" min={1} max={25} required value={limit || ""} onChange={(e) => setLimit(e.target.valueAsNumber || 0)} /></label>
      </div>
      <button type="submit" disabled={busy || !query.trim() || !sources.length}>{busy ? "正在处理" : "采集检索快照"}</button>
      <button type="submit" value="watch" disabled={busy || !query.trim() || !sources.length}>保存追踪范围</button>
    </form>}
    {watches.error && <ErrorNotice error={watches.error} onRetry={watches.reload} />}
    {!!watches.data?.length && <ul aria-label="已保存追踪范围">{watches.data.map((watch) => <li key={watch.id}>
      <span>{watch.scope.query} · {watch.scope.sources.map((name) => SOURCES[name]).join(" / ")}
        {watch.latest ? ` · 最近采样 ${formatTime(watch.latest.created_at)}（${watch.latest.complete ? "完整" : "不完整"}）` : " · 尚未采样"}</span>
      {canWrite && <>
        <button type="button" disabled={busy} onClick={() => useScope(watch.scope)}>加载追踪范围</button>
        <button type="button" disabled={busy} onClick={() => void perform("delete", watch.id)}>取消追踪</button>
      </>}
    </li>)}</ul>}
    {snapshots.loading && <Loading />}
    {snapshots.error && <ErrorNotice error={snapshots.error} onRetry={snapshots.reload} />}
    {error && <ErrorNotice error={error} />}
    {snapshots.data?.length === 0 && <p>尚无雷达快照。</p>}
    {current && <>
      <label>历史快照<select value={current.id} onChange={(e) => setSelected(e.target.value)}>
        {snapshots.data?.map((item) => <option key={item.id} value={item.id}>
          {formatTime(item.created_at)} · {item.scope.query} · {item.complete ? "完整" : "不完整"}
        </option>)}
      </select></label>
      <p>查询「{current.scope.query}」 · 年份 {current.scope.year_from ?? "不限"} 至 {current.scope.year_to ?? "不限"} · 每源最多 {current.scope.limit} 条</p>
      <ul>{current.scope.sources.map((name) => {
        const source = current.sources[name];
        return <li key={name}>{SOURCES[name]} · {source?.status === "ok" ? "成功" : source?.status ?? "无报告"} · {source?.count ?? 0} 条
          {source?.cached && "（缓存）"}{source?.fetched_at && ` · 拉取时间 ${formatTime(source.fetched_at)}`}</li>;
      })}</ul>
      {!current.complete ? <p>有来源未成功，本次不比较，也不替换完整基线。</p> : current.diff ? <>
        <p>基线：{formatTime(current.diff.baseline_at)}</p>
        <h3>本窗口新增（{current.diff.added.length}）</h3><Papers rows={current.diff.added} />
        <h3>本窗口移出（{current.diff.removed.length}）</h3><Papers rows={current.diff.removed} />
      </> : <p>这是此范围的基线，暂无差异。</p>}
      <details><summary>本次结果（{current.results.length}）</summary><Papers rows={current.results} /></details>
    </>}
  </section>;
}
