"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";

import { SearchPlans } from "@/components/SearchPlans";
import { ErrorNotice, formatTime } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type {
  Paper,
  SearchResponse,
  SearchResult,
  SourceName,
  SourceReport,
  SourceStatus,
} from "@/lib/types";

// EXTRA-03 adds three opt-in views. They are local to this component because
// web/src/lib/types.ts is outside this slice.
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
const NO_YEAR_SOURCES: LabSource[] = ["dblp", "github", "zenodo"];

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

const RANKING_NOTES: Record<SearchResponse["ranking_status"], string> = {
  semantic: "按语义相关性排序。原始余弦分数范围为 −1 至 1，被引次数分开呈现。",
  disabled: "语义模型未配置，已按各来源名次融合。",
  busy: "语义排序正在处理其他请求，已按各来源名次融合。",
  unavailable: "语义模型暂不可用，已按各来源名次融合。",
  budget_exceeded: "语义排序超过预算，已按各来源名次融合。",
  no_text: "结果缺少标题和摘要，已按各来源名次融合。",
};

const EMPTY_FILTERS = { abstract: false, doi: false, citationSource: "", minCitations: "" };

const FIELD_LABELS: Record<string, string> = {
  title: "标题",
  authors: "作者",
  year: "年份",
  venue: "期刊/会议",
  doi: "DOI",
  arxiv_id: "arXiv ID",
  abstract: "摘要",
};

// Abstracts and titles come from third parties; they are only ever rendered as text, and links
// are followed only when they are plain http(s).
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

function sourceHint(report: SourceReport): string {
  if (report.status === "ok") {
    const total = report.total !== null ? `，来源共报告 ${report.total} 条` : "";
    return `返回 ${report.count} 条${total}${report.cached ? "（缓存）" : ""}`;
  }
  return report.message ?? STATUS_LABELS[report.status];
}

function SourceBadges({ sources }: { sources: SearchResponse["sources"] }) {
  const entries = Object.entries(sources) as [SourceName, SourceReport][];
  return (
    <ul className="list" data-testid="source-statuses">
      {entries.map(([name, report]) => (
        <li
          key={name}
          className="row small"
          data-testid="source-status"
          data-source={name}
          data-status={report.status}
          data-reason={report.reason ?? undefined}
        >
          <span className={`badge ${report.status === "ok" ? "succeeded" : "failed"}`}>
            {SOURCE_NAMES[name]}：{STATUS_LABELS[report.status]}
          </span>
          <span className="muted" data-testid="source-message">
            {sourceHint(report)}
          </span>
          {report.duration_ms !== null && (
            <span className="muted" data-testid="source-duration">
              {report.duration_ms} ms
            </span>
          )}
          {name === "openalex" && report.quota?.shared && (
            <span className="muted">
              未配置 OpenAlex key，与同一出口 IP 的所有请求共用每日额度
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

function ResultItem({
  result,
  projectId,
  imported,
  onImport,
}: {
  result: SearchResult;
  projectId: string;
  imported: string | null;
  onImport: (result: SearchResult) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const inProject = imported ?? result.in_project;
  const identifiable = Boolean(result.doi || result.arxiv_id);
  const pubmedUrl = result.pmid ? `https://pubmed.ncbi.nlm.nih.gov/${result.pmid}/` : null;
  const pmcUrl = result.pmcid ? `https://pmc.ncbi.nlm.nih.gov/articles/${result.pmcid}/` : null;
  const links = [
    ["开放获取链接", httpUrl(result.open_access_url)],
    ["来源页面", result.landing_url === pubmedUrl ? null : httpUrl(result.landing_url)],
    [`PMID ${result.pmid}`, pubmedUrl],
    [`PMCID ${result.pmcid}`, pmcUrl],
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
    <li className="list-item" data-testid="search-result">
      <strong data-testid="result-title">{result.title ?? "（标题未知）"}</strong>
      <span className="muted">
        {result.authors.length > 0 ? result.authors.join("，") : "作者未知"}
        {" · "}
        {result.year ?? "年份未知"}
        {" · "}
        {result.venue ?? "期刊/会议未知"}
      </span>
      <span className="muted small">
        来源：{result.sources.map((name) => SOURCE_NAMES[name]).join("、")}
        {result.doi && ` · DOI ${result.doi}`}
        {result.arxiv_id && ` · arXiv ${result.arxiv_id}`}
        {result.ieee_id && ` · IEEE ${result.ieee_id}`}
      </span>
      {typeof result.relevance === "number" && (
        <span className="small" data-testid="result-relevance">语义相关性 {result.relevance.toFixed(3)}</span>
      )}
      {Object.keys(result.citations).length > 0 && (
        <span className="muted small">
          被引（各来源口径不同，不相加）：
          {Object.entries(result.citations)
            .map(([name, count]) => `${SOURCE_NAMES[name as SourceName] ?? name} ${count}`)
            .join("，")}
        </span>
      )}
      {Object.entries(result.conflicts).map(([field, values]) => (
        <span className="muted small" key={field} data-testid="conflict">
          {FIELD_LABELS[field] ?? field}各来源不一致：
          {Object.entries(values)
            .map(([name, value]) => `${SOURCE_NAMES[name as SourceName] ?? name} ${value}`)
            .join("，")}
        </span>
      ))}
      {result.missing.length > 0 && (
        <span className="muted small" data-testid="missing">
          未知：{result.missing.map((field) => FIELD_LABELS[field] ?? field).join("、")}
        </span>
      )}
      {result.similar_to.length > 0 && (
        <span className="muted small">另有标题相同但标识不同的结果，可能是预印本与正式版。</span>
      )}
      {result.similar_papers.length > 0 && (
        <span className="muted small" data-testid="similar-papers">
          项目里已有标题相同的文献，
          {result.similar_papers.map((id, index) => (
            <Link key={id} href={`/projects/${projectId}/papers/${id}`}>
              查看{result.similar_papers.length > 1 ? index + 1 : ""}
            </Link>
          ))}
        </span>
      )}
      {result.abstract ? (
        <details>
          <summary className="small">摘要</summary>
          <p className="small" data-testid="result-abstract">
            {result.abstract}
          </p>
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
          <Link href={`/projects/${projectId}/papers/${inProject}`} data-testid="in-project">
            已在项目中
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

function Outcome({ response }: { response: SearchResponse }) {
  if (response.outcome === "no_match") {
    return (
      <div className="empty" data-testid="outcome-no-match">
        没有找到匹配的文献
      </div>
    );
  }
  if (response.outcome === "all_failed") {
    return (
      <div className="notice error" data-testid="outcome-all-failed">
        <strong>所有来源都没有返回结果</strong>
        <span className="muted">这不代表没有相关文献。原因见上方各来源状态。</span>
      </div>
    );
  }
  if (response.outcome === "partial" && response.results.length === 0) {
    return (
      <div className="notice warn" data-testid="outcome-partial-empty">
        <strong>正常的来源没有命中，其余来源失败</strong>
        <span className="muted">可能漏掉失败来源里的文献。</span>
      </div>
    );
  }
  return null;
}

export function LiteratureSearch({
  projectId,
  onImported,
}: {
  projectId: string;
  onImported: () => Promise<void>;
}) {
  const [searching, setSearching] = useState(false);
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const [asked, setAsked] = useState<string[]>([]);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [imported, setImported] = useState<Record<number, string>>({});
  const [query, setQuery] = useState("");
  const [yearFrom, setYearFrom] = useState("");
  const [yearTo, setYearTo] = useState("");
  const [remoteSemantic, setRemoteSemantic] = useState(false);
  const [sources, setSources] = useState<LabSource[]>(DEFAULT_SOURCES);
  const [filters, setFilters] = useState(EMPTY_FILTERS);
  const noYearHasYears =
    sources.some((source) => NO_YEAR_SOURCES.includes(source)) && Boolean(yearFrom || yearTo);
  const usesSemanticScholar = sources.includes("semantic_scholar");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const useRemote = remoteSemantic;
    setRemoteSemantic(false);
    await runSearch(query, yearFrom, yearTo, useRemote);
  }

  // A keyword from a search plan (specs/016) fills the form and runs the same search.
  async function searchFor(words: string, from: number | null, to: number | null) {
    setQuery(words);
    setYearFrom(from === null ? "" : String(from));
    setYearTo(to === null ? "" : String(to));
    setRemoteSemantic(false);
    await runSearch(words, from === null ? "" : String(from), to === null ? "" : String(to));
  }

  async function runSearch(words: string, from: string, to: string, useRemote = false) {
    if (
      !sources.length ||
      (sources.some((source) => NO_YEAR_SOURCES.includes(source)) && (from || to))
    )
      return;
    const body: Record<string, unknown> = { query: words.trim(), sources };
    if (useRemote && !usesSemanticScholar) body.remote_semantic = true;
    for (const [field, value] of [["year_from", from], ["year_to", to]]) {
      if (value.trim()) {
        body[field] = Number(value.trim());
      }
    }
    setSearching(true);
    setError(null);
    setResponse(null);
    setImported({});
    setFilters(EMPTY_FILTERS);
    setAsked(sources.map((source) => SOURCE_NAMES[source]));
    try {
      setResponse(await sendJson<SearchResponse>(`/projects/${projectId}/papers/search`, "POST", body));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setSearching(false);
    }
  }

  async function importResult(index: number, result: SearchResult) {
    const body = result.doi ? { doi: result.doi } : { arxiv_id: result.arxiv_id };
    try {
      const paper = await sendJson<Paper>(`/projects/${projectId}/papers/import`, "POST", body);
      setImported((current) => ({ ...current, [index]: paper.id }));
    } catch (failure) {
      const known = failure instanceof ApiFailure && failure.code === "duplicate_paper"
        ? failure.details.paper_id
        : null;
      if (typeof known === "string") {
        setImported((current) => ({ ...current, [index]: known }));
      } else {
        throw failure;
      }
    }
    await onImported();
  }

  const matchingResults = (response?.results ?? []).flatMap((result, index) => {
    if (filters.abstract && !result.abstract?.trim()) return [];
    if (filters.doi && !result.doi) return [];
    if (filters.citationSource) {
      const count = result.citations[filters.citationSource];
      if (count === undefined || count < Math.max(0, Math.ceil(Number(filters.minCitations)))) return [];
    }
    return [{ result, index }];
  });

  return (
    <section className="panel" data-testid="literature-search">
      <h2>检索文献</h2>
      <SearchPlans projectId={projectId} busy={searching || !sources.length} onSearch={searchFor} />
      <form className="stack" onSubmit={(event) => void submit(event)}>
        <label>
          关键词
          <input
            name="query"
            required
            maxLength={300}
            disabled={searching}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <div className="row">
          <label style={{ width: 110 }}>
            起始年份
            <input
              name="year_from"
              type="number"
              min={1500}
              disabled={searching}
              value={yearFrom}
              onChange={(event) => setYearFrom(event.target.value)}
            />
          </label>
          <label style={{ width: 110 }}>
            截止年份
            <input
              name="year_to"
              type="number"
              min={1500}
              disabled={searching}
              value={yearTo}
              onChange={(event) => setYearTo(event.target.value)}
            />
          </label>
          <button className="primary" disabled={searching || !sources.length || noYearHasYears}>
            {searching ? "检索中…" : "检索"}
          </button>
        </div>
        <fieldset className="search-filters row">
          <legend>检索来源</legend>
          {SOURCE_OPTIONS.map((name) => (
            <label className="row" key={name}>
              <input type="checkbox" checked={sources.includes(name)} disabled={searching}
                onChange={(event) => {
                  const selected = event.target.checked;
                  setSources((old) => selected ? [...old, name] : old.filter((item) => item !== name));
                }} />{SOURCE_NAMES[name]}
            </label>
          ))}
          {sources.includes("pubmed") && (
            <a href="https://www.ncbi.nlm.nih.gov/About/disclaimer.html" target="_blank"
              rel="noreferrer" className="small">NCBI 使用声明</a>
          )}
          {usesSemanticScholar && (
            <a href="https://api.semanticscholar.org/license/" target="_blank"
              rel="noreferrer" className="small">Semantic Scholar API 条款</a>
          )}
          {sources.includes("ieee") && (
            <a href="https://developer.ieee.org/docs/read/Metadata_API_details" target="_blank"
              rel="noreferrer" className="small">IEEE Xplore API 条款</a>
          )}
          {sources.includes("acm") && (
            <span className="muted small" role="status" data-testid="acm-note">
              ACM 记录来自 Crossref 的 10.1145 元数据，不抓取 ACM 页面。
            </span>
          )}
        </fieldset>
        {sources.some((source) => NO_YEAR_SOURCES.includes(source)) && (
          <p className="muted small" role="status">
            DBLP、GitHub 和 Zenodo 不支持年份范围。检索前请清除年份或取消选择这些来源。
          </p>
        )}
        {sources.includes("github") && (
          <p className="muted small" role="status">
            GitHub 只检索公开仓库元数据，不抓取代码页面；默认不携带令牌。
          </p>
        )}
        {sources.includes("zenodo") && (
          <p className="muted small" role="status">
            Zenodo 数据集来自其 REST API，只返回题录与链接，不下载数据文件。
          </p>
        )}
        <div className="stack">
          <label className="row small">
            <input
              type="checkbox"
              aria-describedby="remote-ranking-description"
              checked={remoteSemantic && !usesSemanticScholar}
              disabled={searching || usesSemanticScholar}
              onChange={(event) => setRemoteSemantic(event.target.checked)}
            />
            使用远端 BGE-M3 重排本次结果
          </label>
          <p id="remote-ranking-description" className="muted small">
            {usesSemanticScholar
              ? "选用 Semantic Scholar 时，在本服务内完成排序。"
              : "发送本次检索词和公开文献的题名、摘要。"}
          </p>
        </div>
      </form>
      {searching && (
        <p className="muted small" data-testid="search-progress">
          正在向 {asked.join("、")} 发起检索，所有来源答复后一并显示。
        </p>
      )}
      {error && <ErrorNotice error={error} />}
      {response && (
        <div className="stack" data-testid="search-response" data-outcome={response.outcome}>
          <SourceBadges sources={response.sources} />
          <Outcome response={response} />
          {response.results.length > 0 && (
            <>
              <p className="muted small" data-testid="ranking-note">
                {response.ranking === "bge_m3_cosine" && "BGE-M3 · "}
                {RANKING_NOTES[response.ranking_status]}
              </p>
              <fieldset className="stack search-filters">
                <legend>筛选本次结果</legend>
                <div className="row">
                  <label className="row">
                    <input type="checkbox" checked={filters.abstract}
                      onChange={(event) => setFilters({ ...filters, abstract: event.target.checked })} />
                    有摘要
                  </label>
                  <label className="row">
                    <input type="checkbox" checked={filters.doi}
                      onChange={(event) => setFilters({ ...filters, doi: event.target.checked })} />
                    有 DOI
                  </label>
                  <label>
                    被引计数来源
                    <select value={filters.citationSource}
                      onChange={(event) => setFilters({ ...filters, citationSource: event.target.value })}>
                      <option value="">不限</option>
                      <option value="openalex">OpenAlex</option>
                      <option value="crossref">Crossref</option>
                      <option value="semantic_scholar">Semantic Scholar</option>
                    </select>
                  </label>
                  {filters.citationSource && (
                    <label>
                      最低被引次数
                      <input type="number" min={0} step={1} value={filters.minCitations}
                        onChange={(event) => setFilters({ ...filters, minCitations: event.target.value })} />
                    </label>
                  )}
                  <button type="button" onClick={() => setFilters(EMPTY_FILTERS)}>清除筛选</button>
                </div>
                <p className="small muted" aria-live="polite">
                  显示 {matchingResults.length} / {response.results.length} 条
                </p>
              </fieldset>
              {matchingResults.length === 0 && <p className="empty">本次结果中没有同时符合这些条件的文献。</p>}
            </>
          )}
          <ul className="list">
            {matchingResults.map(({ result, index }) => (
              <ResultItem
                key={`${result.doi ?? ""}|${result.arxiv_id ?? ""}|${index}`}
                result={result}
                projectId={projectId}
                imported={imported[index] ?? null}
                onImport={(item) => importResult(index, item)}
              />
            ))}
          </ul>
          {Object.values(response.sources).some((report) => report.fetched_at) && (
            <span className="muted small">
              最早的取数时间：
              {formatTime(
                Object.values(response.sources)
                  .map((report) => report.fetched_at)
                  .filter((value): value is string => value !== null)
                  .sort()[0],
              )}
            </span>
          )}
        </div>
      )}
    </section>
  );
}
