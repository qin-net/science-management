"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure } from "@/lib/api";
import type { PapersPage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const MAX_PAPERS = 5;
const MIN_PAPERS = 2;
const PAPER_LIMIT = 200;

type SourceStatus = "current" | "superseded_version" | "superseded_parse" | "missing";
type Source = {
  block_id: string;
  version_id: string;
  parse_job_id: string;
  page_no: number;
  content_hash: string;
  status: SourceStatus;
};
type Cell = { paper_id: string; text: string | null; missing: boolean; source: Source | null };
type Verdict = "comparable" | "not_comparable" | "needs_manual_review";
type Comparability = {
  status: Verdict;
  status_label: string;
  reason: string;
  condition_keys: string[];
  differences: Cell[];
};
type Dimension = {
  key: string;
  label: string;
  kind: "fixed" | "custom";
  is_condition: boolean;
  condition_kind: string | null;
  missing_count: number;
  cells: Cell[];
  comparability: Comparability;
};
type Condition = {
  kind: string;
  label: string;
  dimension_key: string;
  dimension_label: string;
  status: Verdict;
  status_label: string;
  reason: string;
  cells: Cell[];
};
type PaperColumn = { paper_id: string; title: string | null; year: number | null; version_id: string | null };
type Comparison = {
  project_id: string;
  generated_at: string;
  state: "no_cells" | "partial" | "complete";
  state_label: string;
  paper_count: number;
  papers: PaperColumn[];
  dimensions: Dimension[];
  conditions: Condition[];
  ranking: "none";
  notice: string;
};

const STALE: Record<Exclude<SourceStatus, "current">, string> = {
  superseded_version: "PDF 已换版",
  superseded_parse: "PDF 已重新解析",
  missing: "来源已不可用",
};

function paperName(paper: PaperColumn | undefined): string {
  return paper?.title?.trim() || "未命名文献";
}

function cellFor(cells: Cell[], paperId: string): Cell | undefined {
  return cells.find((cell) => cell.paper_id === paperId);
}

function Evidence({ projectId, paperId, cell }: {
  projectId: string; paperId: string; cell: Cell | undefined;
}) {
  if (!cell || cell.missing) {
    return null;
  }
  if (cell.source?.status === "current") {
    return (
      <Link href={`/projects/${projectId}/papers/${paperId}?block=${cell.source.block_id}`}>
        原文第 {cell.source.page_no} 页
      </Link>
    );
  }
  if (cell.source) {
    return <p className="muted small">{STALE[cell.source.status]}</p>;
  }
  return <p className="muted small">未附证据</p>;
}

function ConditionTable({ projectId, condition, papers }: {
  projectId: string; condition: Condition; papers: PaperColumn[];
}) {
  const byId = new Map<string, PaperColumn>(
    papers.map((paper) => [paper.paper_id, paper]),
  );
  return (
    <div className="stack" data-testid="comparison-condition" data-status={condition.status}>
      <div className="row">
        <strong>{condition.label}</strong>
        <span className="badge" data-status={condition.status}>{condition.status_label}</span>
      </div>
      <p className="muted small">{condition.reason}</p>
      <table style={{ width: "100%", textAlign: "left" }}>
        <thead>
          <tr>
            <th scope="col">文献</th>
            <th scope="col">记录</th>
            <th scope="col">证据</th>
          </tr>
        </thead>
        <tbody>
          {papers.map((paper) => {
            const cell = cellFor(condition.cells, paper.paper_id);
            return (
              <tr key={paper.paper_id}>
                <th scope="row">{paperName(byId.get(paper.paper_id))}</th>
                <td style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                  {cell?.missing ? "未提取" : cell?.text}
                </td>
                <td><Evidence projectId={projectId} paperId={paper.paper_id} cell={cell} /></td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function LiteratureComparison({ projectId }: { projectId: string }) {
  const papers = useResource(
    () => api<PapersPage>(`/projects/${projectId}/papers?offset=0&limit=${PAPER_LIMIT}`),
    projectId,
  );
  const [selection, setSelection] = useState<string[]>([]);
  const [result, setResult] = useState<Comparison | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  function toggle(paperId: string) {
    setSelection((current) => {
      if (current.includes(paperId)) {
        return current.filter((item) => item !== paperId);
      }
      return current.length >= MAX_PAPERS ? current : [...current, paperId];
    });
  }

  async function compare() {
    if (selection.length < MIN_PAPERS || selection.length > MAX_PAPERS) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const query = selection
        .map((id) => `paper_ids=${encodeURIComponent(id)}`)
        .join("&");
      setResult(await api<Comparison>(`/projects/${projectId}/literature-comparison?${query}`));
    } catch (failure) {
      setResult(null);
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const items = papers.data?.items ?? [];
  const paperById = new Map<string, PaperColumn>(
    result?.papers.map((paper) => [paper.paper_id, paper]) ?? [],
  );
  const incompatible = result?.dimensions.filter(
    (dimension) => dimension.comparability.status === "not_comparable",
  ) ?? [];
  const ready = papers.data !== null && items.length > 0;

  return (
    <section className="panel stack" aria-label="多篇论文对比" data-testid="literature-comparison">
      <h2>多篇论文对比</h2>
      <p className="muted small">
        只使用已保存的文献矩阵单元格与原文证据；矩阵没有的维度显示「未提取」。条件不同时标「不可比」或「需人工确认」，不排序、不打分、不做数值聚合。
      </p>

      {papers.loading && <Loading label="正在加载文献…" />}
      {papers.error && <ErrorNotice error={papers.error} onRetry={papers.reload} />}
      {papers.data && !items.length && <p className="muted">这个项目还没有文献，无法对比。</p>}

      {ready && (
        <>
          <fieldset className="stack">
            <legend>选择 2 至 5 篇文献</legend>
            {items.map((paper) => {
              const checked = selection.includes(paper.id);
              return (
                <label key={paper.id}>
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={!checked && selection.length >= MAX_PAPERS}
                    onChange={() => toggle(paper.id)}
                  />{" "}
                  {paper.title?.trim() || "未命名文献"}
                </label>
              );
            })}
          </fieldset>
          {papers.data && papers.data.total > items.length && (
            <p className="muted small">
              仅显示前 {items.length} 篇文献（共 {papers.data.total} 篇）。
            </p>
          )}
          <div className="row">
            <button
              className="primary"
              data-testid="comparison-generate"
              disabled={busy || selection.length < MIN_PAPERS || selection.length > MAX_PAPERS}
              onClick={() => void compare()}
            >
              生成对比
            </button>
            <span className="muted small">{selection.length} / {MAX_PAPERS} 篇</span>
          </div>
          {selection.length < MIN_PAPERS && (
            <p className="muted small">请选择 2 至 5 篇不同文献</p>
          )}
        </>
      )}

      {busy && <Loading label="正在对比…" />}
      {error && <ErrorNotice error={error} onRetry={() => void compare()} />}

      {result && (
        <div className="stack" data-testid="comparison-result" data-state={result.state}>
          <p className="muted small">
            {result.state_label}，共 {result.paper_count} 篇文献 · 生成于 {formatTime(result.generated_at)}
          </p>
          <p className="muted small">{result.notice}</p>

          {result.state === "no_cells" && (
            <p className="muted">所选文献的矩阵还没有内容，请先在文献矩阵中填写。</p>
          )}
          {result.state === "partial" && (
            <p className="muted">部分维度未提取，已在对应位置标明。</p>
          )}

          {incompatible.length > 0 && (
            <div className="notice" role="alert" data-testid="comparison-incomparable-warning">
              <strong>条件不同，以下维度不可直接比较</strong>
              <span>{incompatible.map((item) => item.label).join("、")}</span>
              <span>这里不提供排名或「更好」的判断，请对照各文献的条件与原文。</span>
            </div>
          )}

          <div style={{ overflowX: "auto" }}>
            <table
              style={{ width: "100%", minWidth: `${20 + result.papers.length * 12}rem`, textAlign: "left" }}
            >
              <thead>
                <tr>
                  <th scope="col">维度</th>
                  {result.papers.map((paper) => (
                    <th scope="col" key={paper.paper_id}>
                      {paperName(paperById.get(paper.paper_id))}
                      {paper.year !== null && <span className="muted small"> · {paper.year}</span>}
                    </th>
                  ))}
                  <th scope="col">可比性</th>
                </tr>
              </thead>
              <tbody>
                {result.dimensions.map((dimension) => (
                  <tr
                    key={dimension.key}
                    data-testid="comparison-dimension"
                    data-dimension={dimension.key}
                    data-status={dimension.comparability.status}
                  >
                    <th scope="row" style={{ verticalAlign: "top" }}>
                      {dimension.label}
                      {dimension.is_condition && <span className="muted small">（条件）</span>}
                    </th>
                    {result.papers.map((paper) => {
                      const cell = cellFor(dimension.cells, paper.paper_id);
                      return (
                        <td key={paper.paper_id} style={{ verticalAlign: "top", padding: ".5rem" }}>
                          <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                            {cell?.missing ? "未提取" : cell?.text}
                          </p>
                          <Evidence projectId={projectId} paperId={paper.paper_id} cell={cell} />
                        </td>
                      );
                    })}
                    <td style={{ verticalAlign: "top", padding: ".5rem" }}>
                      <span
                        className="badge"
                        data-testid="comparison-verdict"
                        data-status={dimension.comparability.status}
                      >
                        {dimension.comparability.status_label}
                      </span>
                      <p className="muted small">{dimension.comparability.reason}</p>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {result.conditions.length > 0 && (
            <details data-testid="comparison-conditions">
              <summary>识别到的实验条件</summary>
              <div className="stack">
                {result.conditions.map((condition) => (
                  <ConditionTable
                    key={condition.dimension_key}
                    projectId={projectId}
                    condition={condition}
                    papers={result.papers}
                  />
                ))}
              </div>
            </details>
          )}
        </div>
      )}
    </section>
  );
}
