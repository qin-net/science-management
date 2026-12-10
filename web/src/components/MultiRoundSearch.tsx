"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";

import { ErrorNotice } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type {
  MultiRoundQuery,
  MultiRoundResponse,
  MultiRoundResult,
  MultiRoundSourceError,
  Paper,
  SourceName,
  SourceReport,
  SourceStatus,
} from "@/lib/types";

// EXTRA-03 views are local to this component (web/src/lib/types.ts is out of scope).
type LabSource = SourceName | "github" | "zenodo" | "conference";
const SOURCE_NAMES: Record<LabSource, string> = {
  arxiv: "arXiv",
  openalex: "OpenAlex",
  crossref: "Crossref",
  pubmed: "PubMed",
  dblp: "DBLP",
  semantic_scholar: "Semantic Scholar",
  ieee: "IEEE Xplore",
  acm: "ACM Digital Library",
  github: "GitHub 代码",
  zenodo: "Zenodo 数据集",
  conference: "会议论文",
};
const SOURCE_OPTIONS = Object.keys(SOURCE_NAMES) as LabSource[];
const DEFAULT_SOURCES: LabSource[] = ["arxiv", "openalex", "crossref"];

const STATUS_LABELS: Record<SourceStatus, string> = {
  ok: "正常",
  timeout: "超时",
  unavailable: "不可用",
  rate_limited: "被限流",
  quota_exhausted: "额度用完",
  cooling_down: "冷却中",
  throttled: "本地限速",
  bad_request: "请求被拒",
  bad_response: "响应不可用",
  unauthorized: "未授权",
};

const STOP_LABELS: Record<MultiRoundResponse["stop_reason"], string> = {
  max_rounds: "已达到最大轮数",
  no_new_results: "最后一轮没有新增文献",
  model_fallback: "模型不可用，已使用关键词回退",
};

const MODE_LABELS: Record<MultiRoundResponse["mode"], string> = {
  model: "模型展开子查询",
  keyword_fallback: "关键词回退",
};

// Third-party titles and abstracts are only rendered as text; links are followed only when they
// are plain http(s).
function httpUrl(value: string | null | undefined): string | null {
  if (!value) {
    return null;
  }
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}

function SourceReportRow({
  name,
  report,
}: {
  name: SourceName;
  report: SourceReport;
}) {
  return (
    <li
      className="row small"
      data-testid="multi-round-source"
      data-source={name}
      data-status={report.status}
    >
      <span className={`badge ${report.status === "ok" ? "succeeded" : "failed"}`}>
        {SOURCE_NAMES[name]}：{STATUS_LABELS[report.status]}
      </span>
      <span className="muted" data-testid="multi-round-source-message">
        {report.status === "ok"
          ? `返回 ${report.count} 条${report.cached ? "（缓存）" : ""}`
          : report.message ?? STATUS_LABELS[report.status]}
      </span>
    </li>
  );
}

function QueryItem({ query }: { query: MultiRoundQuery }) {
  const entries = Object.entries(query.sources) as [SourceName, SourceReport][];
  return (
    <li className="list-item" data-testid="multi-round-query">
      <strong data-testid="multi-round-query-text">{query.query}</strong>
      <span className="muted small">{query.rationale}</span>
      <span className="muted small" data-testid="multi-round-query-counts">
        本轮返回 {query.result_count} 条，新增 {query.new_count} 条
      </span>
      <ul className="list" aria-label={`${query.query} 的来源状态`}>
        {entries.map(([name, report]) => (
          <SourceReportRow key={name} name={name} report={report} />
        ))}
      </ul>
    </li>
  );
}

function SourceErrorList({ errors }: { errors: MultiRoundSourceError[] }) {
  return (
    <div className="notice warn" data-testid="multi-round-source-errors">
      <strong>部分来源没有返回结果</strong>
      <span className="muted">已显示成功的来源结果，失败原因不会被隐藏。</span>
      <ul className="list">
        {errors.map((error, index) => (
          <li className="small" key={`${error.round}-${error.query}-${error.source}-${index}`}>
            第 {error.round} 轮「{error.query}」{SOURCE_NAMES[error.source]}：
            {STATUS_LABELS[error.status]}
            {error.message ? `（${error.message}）` : ""}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ResultItem({
  result,
  projectId,
  imported,
  onImport,
}: {
  result: MultiRoundResult;
  projectId: string;
  imported: string | null;
  onImport: (result: MultiRoundResult) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const inProject = imported ?? result.in_project;
  const identifiable = Boolean(result.doi || result.arxiv_id);
  const links = [
    ["开放获取链接", httpUrl(result.open_access_url)],
    ["来源页面", httpUrl(result.landing_url)],
  ] as const;

  async function importIt() {
    setBusy(true);
    setError(null);
    try {
      await onImport(result);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="list-item" data-testid="multi-round-result">
      <strong data-testid="result-title">{result.title ?? "（标题未知）"}</strong>
      <span className="muted">
        {result.authors.length > 0 ? result.authors.join("，") : "作者未知"}
        {" · "}
        {result.year ?? "年份未知"}
        {" · "}
        {result.venue ?? "期刊/会议未知"}
      </span>
      <span className="muted small" data-testid="multi-round-identifiers">
        来源：{result.sources.map((name) => SOURCE_NAMES[name]).join("、")}
        {result.doi && ` · DOI ${result.doi}`}
        {result.arxiv_id && ` · arXiv ${result.arxiv_id}`}
      </span>
      <span className="muted small" data-testid="multi-round-provenance">
        出处：
        {result.provenance_queries
          .map(
            (item) =>
              `第${item.round}轮「${item.query}」${
                item.sources.map((name) => SOURCE_NAMES[name]).join("、") || "来源未注明"
              }`,
          )
          .join("；")}
      </span>
      <span className="muted small" data-testid="multi-round-why">
        {result.why}
      </span>
      {result.abstract ? (
        <details>
          <summary className="small">摘要</summary>
          <p className="small">{result.abstract}</p>
        </details>
      ) : null}
      <div className="row">
        {links.map(
          ([label, href]) =>
            href && (
              <a key={label} href={href} target="_blank" rel="noopener noreferrer">
                {label}
              </a>
            ),
        )}
        {inProject ? (
          <Link
            href={`/projects/${projectId}/papers/${inProject}`}
            data-testid="multi-round-in-project"
          >
            打开
          </Link>
        ) : (
          <button
            disabled={busy || !identifiable}
            onClick={() => void importIt()}
            title={identifiable ? undefined : "没有 DOI 或 arXiv ID，无法按标识导入"}
          >
            {busy ? "导入中…" : "导入"}
          </button>
        )}
      </div>
      {error && <ErrorNotice error={error} />}
    </li>
  );
}

export function MultiRoundSearch({ projectId }: { projectId: string }) {
  const [question, setQuestion] = useState("");
  const [maxRounds, setMaxRounds] = useState(2);
  const [maxResults, setMaxResults] = useState(20);
  const [sources, setSources] = useState<LabSource[]>(DEFAULT_SOURCES);
  const [busy, setBusy] = useState(false);
  const [response, setResponse] = useState<MultiRoundResponse | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [imported, setImported] = useState<Record<number, string>>({});
  const [lastBody, setLastBody] = useState<Record<string, unknown> | null>(null);

  async function run(body: Record<string, unknown>) {
    setBusy(true);
    setError(null);
    setResponse(null);
    setImported({});
    try {
      setResponse(
        await sendJson<MultiRoundResponse>(
          `/projects/${projectId}/papers/multi-round-search`,
          "POST",
          body,
        ),
      );
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = question.trim();
    if (!text || !sources.length) {
      return;
    }
    const body = {
      question: text,
      sources,
      language: "zh",
      max_rounds: maxRounds,
      max_results: maxResults,
    };
    setLastBody(body);
    await run(body);
  }

  async function importResult(index: number, result: MultiRoundResult) {
    const body = result.doi ? { doi: result.doi } : { arxiv_id: result.arxiv_id };
    try {
      const paper = await sendJson<Paper>(`/projects/${projectId}/papers/import`, "POST", body);
      setImported((current) => ({ ...current, [index]: paper.id }));
    } catch (failure) {
      const known =
        failure instanceof ApiFailure && failure.code === "duplicate_paper"
          ? failure.details.paper_id
          : null;
      if (typeof known === "string") {
        setImported((current) => ({ ...current, [index]: known }));
        return;
      }
      throw failure;
    }
  }

  return (
    <section className="panel" data-testid="multi-round-search">
      <h2>研究问题多轮检索</h2>
      <p className="muted small">
        服务端按研究问题分轮提出子查询，逐轮走现有来源检索，跨轮按 DOI / 外部标识去重，并保留每篇文献的查询出处。最多 4 轮、每轮最多 3 个子查询。
      </p>
      <form className="stack" onSubmit={(event) => void submit(event)}>
        <label>
          研究问题
          <textarea
            name="question"
            required
            rows={3}
            maxLength={500}
            disabled={busy}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
          />
        </label>
        <div className="row">
          <label style={{ width: 110 }}>
            最多轮数
            <input
              name="max_rounds"
              type="number"
              min={1}
              max={4}
              disabled={busy}
              value={maxRounds}
              onChange={(event) => setMaxRounds(Number(event.target.value))}
            />
          </label>
          <label style={{ width: 110 }}>
            结果上限
            <input
              name="max_results"
              type="number"
              min={1}
              max={50}
              disabled={busy}
              value={maxResults}
              onChange={(event) => setMaxResults(Number(event.target.value))}
            />
          </label>
          <button className="primary" disabled={busy || !sources.length}>
            {busy ? "检索中…" : "多轮检索"}
          </button>
        </div>
        <fieldset className="search-filters row">
          <legend>检索来源</legend>
          {SOURCE_OPTIONS.map((name) => (
            <label className="row" key={name}>
              <input
                type="checkbox"
                checked={sources.includes(name)}
                disabled={busy}
                onChange={(event) => {
                  const selected = event.target.checked;
                  setSources((current) =>
                    selected ? [...current, name] : current.filter((item) => item !== name),
                  );
                }}
              />
              {SOURCE_NAMES[name]}
            </label>
          ))}
        </fieldset>
      </form>
      {busy && (
        <p className="muted small" data-testid="multi-round-progress">
          正在按研究问题分轮检索…
        </p>
      )}
      {error && (
        <ErrorNotice
          error={error}
          onRetry={lastBody ? () => void run(lastBody) : undefined}
        />
      )}
      {response && (
        <div
          className="stack"
          data-testid="multi-round-response"
          data-mode={response.mode}
          data-stop={response.stop_reason}
        >
          <div className="row">
            <span className={`badge ${response.mode === "model" ? "succeeded" : "queued"}`}>
              {MODE_LABELS[response.mode]}
            </span>
            <span className="muted small" data-testid="multi-round-stop">
              停止原因：{STOP_LABELS[response.stop_reason]}
            </span>
            <span className="muted small" data-testid="multi-round-total-queries">
              {response.total_queries} 个子查询
              {response.truncated ? " · 结果已截断" : ""}
            </span>
            {response.fallback_reason && (
              <span className="muted small" data-testid="multi-round-fallback-reason">
                回退原因：{response.fallback_reason}
              </span>
            )}
          </div>
          {response.source_errors.length > 0 && <SourceErrorList errors={response.source_errors} />}
          {response.results.length === 0 && (
            <div className="empty" data-testid="multi-round-empty">
              没有找到文献。上方轮次和来源状态说明了实际发生了什么。
            </div>
          )}
          {response.rounds.map((round) => (
            <div className="stack" key={round.round} data-testid="multi-round-round">
              <h3 data-testid="multi-round-round-title">
                第 {round.round} 轮（新增 {round.new_count} 篇）
              </h3>
              <ul className="list">
                {round.queries.map((query, index) => (
                  <QueryItem key={`${query.query}-${index}`} query={query} />
                ))}
              </ul>
            </div>
          ))}
          {response.results.length > 0 && (
            <ul className="list">
              {response.results.map((result, index) => (
                <ResultItem
                  key={`${result.doi ?? ""}|${result.arxiv_id ?? ""}|${index}`}
                  result={result}
                  projectId={projectId}
                  imported={imported[index] ?? null}
                  onImport={(item) => importResult(index, item)}
                />
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
