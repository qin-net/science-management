"use client";

import { type FormEvent, useState } from "react";

import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { SourceName, SourceReport } from "@/lib/types";
import { useResource } from "@/lib/useResource";

// EXTRA-03 views are local to this component (web/src/lib/types.ts is out of scope).
type RadarSource = SourceName | "github" | "zenodo" | "conference";
const SOURCES: Record<RadarSource, string> = {
  arxiv: "arXiv", crossref: "Crossref", openalex: "OpenAlex", pubmed: "PubMed", dblp: "DBLP",
  semantic_scholar: "Semantic Scholar", ieee: "IEEE Xplore", acm: "ACM Digital Library",
  github: "GitHub 代码", zenodo: "Zenodo 数据集", conference: "会议论文",
};
const NAMES = Object.keys(SOURCES) as RadarSource[];
const DEFAULT_SOURCES: RadarSource[] = ["arxiv", "crossref", "openalex"];
const NO_YEAR_SOURCES: RadarSource[] = ["dblp", "github", "zenodo"];

type Paper = {
  title: string | null;
  doi: string | null;
  arxiv_id: string | null;
  year: number | null;
  sources: RadarSource[];
  url: string | null;
};
type Snapshot = {
  id: string;
  created_at: string;
  complete: boolean;
  scope: { query: string; sources: RadarSource[]; year_from: number | null; year_to: number | null; limit: number };
  sources: Partial<Record<RadarSource, Pick<SourceReport, "status" | "count" | "cached" | "fetched_at">>>;
  results: Paper[];
  diff: { baseline_at: string; added: Paper[]; removed: Paper[] } | null;
  schedule?: { at: string };
};

type Zone = "UTC" | "Asia/Shanghai";
const RUN_STATUS = {
  running: "采样中",
  complete: "采样完整",
  incomplete: "来源不完整",
  rate_limited: "搜索额度已用完",
  failed: "采样失败",
  skipped: "已取消或无权采样",
  outcome_unknown: "结果未知，未重复采样",
};
type Subscription = {
  enabled: boolean;
  timezone: Zone;
  minute_of_day: number;
  next_run_at: string | null;
  last_scheduled_at: string | null;
  last_state: keyof typeof RUN_STATUS | null;
};
type Watch = {
  id: string;
  scope: Snapshot["scope"];
  latest: Pick<Snapshot, "id" | "complete" | "created_at"> | null;
  subscription: Subscription | null;
};

function localTime(minute: number) {
  return [Math.floor(minute / 60), minute % 60].map((value) => String(value).padStart(2, "0")).join(":");
}

function SubscriptionControls({ watch, endpoint, canWrite, reload }: {
  watch: Watch; endpoint: string; canWrite: boolean; reload: () => Promise<void>;
}) {
  const { subscription } = watch;
  const [editing, setEditing] = useState(false);
  const [timezone, setTimezone] = useState<Zone>("Asia/Shanghai");
  const [time, setTime] = useState("09:00");
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  function open() {
    setTimezone(subscription?.timezone ?? "Asia/Shanghai");
    setTime(localTime(subscription?.minute_of_day ?? 540));
    setConsent(false);
    setError(null);
    setEditing(true);
  }

  async function save(enabled: boolean) {
    setBusy(true);
    setError(null);
    try {
      const [hour, minute] = time.split(":").map(Number);
      await sendJson(endpoint, "PUT", {
        enabled,
        timezone: enabled ? timezone : subscription?.timezone ?? timezone,
        minute_of_day: enabled ? hour * 60 + minute : subscription?.minute_of_day ?? 540,
        allow_public_search: enabled && consent,
      });
      await reload();
      setEditing(false);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return <div className="stack">
    {subscription && <p>
      {subscription.enabled
        ? `每日 ${localTime(subscription.minute_of_day)}（${subscription.timezone === "UTC" ? "UTC" : "北京时间"}）`
        : "每日采样已暂停"}
      {subscription.next_run_at && ` · 下次 ${formatTime(subscription.next_run_at)}`}
      {subscription.last_state && ` · 上次定时采样：${RUN_STATUS[subscription.last_state]}`}
    </p>}
    {canWrite && (editing ? <form className="stack" onSubmit={(event) => {
      event.preventDefault();
      void save(true);
    }}>
      <div className="row">
        <label>采样时区<select value={timezone} onChange={(event) => setTimezone(event.target.value as Zone)}>
          <option value="Asia/Shanghai">北京时间</option><option value="UTC">UTC</option>
        </select></label>
        <label>每日采样时间<input type="time" required value={time}
          onChange={(event) => setTime(event.target.value)} /></label>
      </div>
      <label><input type="checkbox" checked={consent} onChange={(event) => setConsent(event.target.checked)} />
        确认此范围的关键词可以发送给所选公开来源
      </label>
      <div className="row">
        <button type="submit" disabled={busy || !consent}>保存每日采样</button>
        <button type="button" disabled={busy} onClick={() => setEditing(false)}>取消设置</button>
      </div>
    </form> : <div className="row">
      <button type="button" disabled={busy} onClick={open}>
        {subscription?.enabled ? "调整每日采样" : subscription ? "恢复每日采样" : "启用每日采样"}
      </button>
      {subscription?.enabled && <button type="button" disabled={busy} onClick={() => void save(false)}>
        暂停每日采样
      </button>}
    </div>)}
    {error && <ErrorNotice error={error} />}
  </div>;
}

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
  const [sources, setSources] = useState<RadarSource[]>(DEFAULT_SOURCES);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const noYearHasYears =
    sources.some((source) => NO_YEAR_SOURCES.includes(source)) && Boolean(from || to);
  const current = snapshots.data?.find((sample) => sample.id === selected) ?? snapshots.data?.[0];

  function useScope(scope: Snapshot["scope"]) {
    setQuery(scope.query);
    setSources(scope.sources);
    setFrom(scope.year_from?.toString() ?? "");
    setTo(scope.year_to?.toString() ?? "");
    setLimit(scope.limit);
  }

  async function perform(action: "sample" | "save" | "delete", watchId?: string) {
    if (busy || (action !== "delete" && (!query.trim() || !sources.length || noYearHasYears))) return;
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
    <button type="button" onClick={() => void Promise.all([snapshots.reload(), watches.reload()])}>
      刷新雷达
    </button>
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
        {sources.includes("semantic_scholar") && (
          <a href="https://api.semanticscholar.org/license/" target="_blank"
            rel="noreferrer" className="small">Semantic Scholar API 条款</a>
        )}
        {sources.includes("ieee") && (
          <a href="https://developer.ieee.org/docs/read/Metadata_API_details" target="_blank"
            rel="noreferrer" className="small">IEEE Xplore API 条款</a>
        )}
        {sources.includes("acm") && (
          <span className="muted small">ACM 记录来自 Crossref 的 10.1145 元数据。</span>
        )}
      </fieldset>
      {sources.some((source) => NO_YEAR_SOURCES.includes(source)) && (
        <p className="muted small" role="status">
          DBLP、GitHub 和 Zenodo 不支持年份范围。采样前请清除年份或取消选择这些来源。
        </p>
      )}
      <div className="row">
        <label>起始年份<input type="number" min={1500} value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label>结束年份<input type="number" min={1500} value={to} onChange={(e) => setTo(e.target.value)} /></label>
        <label>每源上限<input type="number" min={1} max={25} required value={limit || ""} onChange={(e) => setLimit(e.target.valueAsNumber || 0)} /></label>
      </div>
      <button type="submit" disabled={busy || !query.trim() || !sources.length || noYearHasYears}>
        {busy ? "正在处理" : "采集检索快照"}
      </button>
      <button type="submit" value="watch" disabled={busy || !query.trim() || !sources.length || noYearHasYears}>
        保存追踪范围
      </button>
    </form>}
    {watches.error && <ErrorNotice error={watches.error} onRetry={watches.reload} />}
    {!!watches.data?.length && <ul aria-label="已保存追踪范围">{watches.data.map((watch) => <li key={watch.id}>
      <span>{watch.scope.query} · {watch.scope.sources.map((name) => SOURCES[name]).join(" / ")}
        {watch.latest ? ` · 最近采样 ${formatTime(watch.latest.created_at)}（${watch.latest.complete ? "完整" : "不完整"}）` : " · 尚未采样"}</span>
      {canWrite && <>
        <button type="button" disabled={busy} onClick={() => useScope(watch.scope)}>加载追踪范围</button>
        <button type="button" disabled={busy} onClick={() => void perform("delete", watch.id)}>取消追踪</button>
      </>}
      <SubscriptionControls watch={watch} endpoint={`${url}/watches/${watch.id}/subscription`}
        canWrite={canWrite} reload={watches.reload} />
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
      <p>查询「{current.scope.query}」 · 年份 {current.scope.year_from ?? "不限"} 至 {current.scope.year_to ?? "不限"} · 每源最多 {current.scope.limit} 条
        {current.schedule && ` · 定时采样（计划 ${formatTime(current.schedule.at)}）`}
      </p>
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
