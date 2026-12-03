"use client";

import { useState } from "react";

import { ErrorNotice } from "@/components/ui";
import { type ApiFailure, sendJson } from "@/lib/api";

type CitationNode = {
  id: string;
  title: string | null;
  doi: string | null;
  year: number | null;
  url: string;
};
type Direction = {
  status: string;
  count: number;
  total: number | null;
  truncated: boolean;
  message: string | null;
};
type Network = {
  status: string;
  message: string | null;
  limit: number;
  root: CitationNode | null;
  nodes: CitationNode[];
  edges: { from: string; to: string; source: "openalex" }[];
  references: Direction | null;
  citations: Direction | null;
};

function CitationDirection({ title, rows, coverage, limit }: {
  title: string;
  rows: CitationNode[];
  coverage: Direction;
  limit: number;
}) {
  const byYear = new Map<number | null, CitationNode[]>();
  for (const row of rows) {
    const group = byYear.get(row.year);
    if (group) group.push(row);
    else byYear.set(row.year, [row]);
  }
  const years = [...byYear.keys()].sort((a, b) => (b ?? 0) - (a ?? 0));
  return (
    <section className="stack" aria-label={title}>
      <h3>{title}</h3>
      <p className="muted small">
        返回 {coverage.count} 条
        {coverage.total !== null && ` / OpenAlex ${coverage.total} 条`}
        {coverage.truncated && ` · 本次查看窗口最多 ${limit} 条`}
      </p>
      {coverage.status !== "ok" && (
        <p className="muted small" role="status">
          {coverage.message ?? "OpenAlex 暂未返回该方向的完整数据。"}
        </p>
      )}
      {coverage.status === "ok" && rows.length === 0 && (
        <p className="muted small">OpenAlex 在本次查询中未返回该方向的引用。</p>
      )}
      {years.map((year) => (
        <details key={year ?? "unknown"}>
          <summary>{year ? `${year} 年` : "年份未知"}（{byYear.get(year)?.length}）</summary>
          <ul className="list">
            {byYear.get(year)?.map((row) => (
              <li key={row.id}>
                <a href={row.url} target="_blank" rel="noreferrer">{row.title ?? row.id}</a>
                <span className="muted small"> · OpenAlex{row.doi && ` · DOI ${row.doi}`}</span>
              </li>
            ))}
          </ul>
        </details>
      ))}
    </section>
  );
}

export function CitationNetworkPanel({ base, hasPublicId }: {
  base: string;
  hasPublicId: boolean;
}) {
  const [network, setNetwork] = useState<Network | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const root = network?.root;
  const nodesById = new Map<string, CitationNode>(network?.nodes.map((node) => [node.id, node]));
  const targets = (direction: "references" | "citations") => {
    if (!network || !root) return [];
    const nodes: CitationNode[] = [];
    for (const edge of network.edges) {
      const other = direction === "references"
        ? (edge.from === root.id ? edge.to : null)
        : (edge.to === root.id ? edge.from : null);
      const node = other ? nodesById.get(other) : undefined;
      if (node) nodes.push(node);
    }
    return nodes;
  };

  async function load() {
    setBusy(true);
    setError(null);
    setNetwork(null);
    try {
      setNetwork(await sendJson<Network>(`${base}/citation-network`, "POST"));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel stack" aria-label="引文网络">
      <h2>引文网络</h2>
      {hasPublicId ? (
        <div className="row">
          <button type="button" onClick={() => void load()} disabled={busy}>
            {busy ? "正在查询 OpenAlex…" : "查询引文网络"}
          </button>
          <span className="muted small">使用文献的公开 DOI 或 arXiv ID。</span>
        </div>
      ) : (
        <p className="muted small">填写公开 DOI 或 arXiv ID 后可查询。</p>
      )}
      {error && <ErrorNotice error={error} />}
      {network && !root && (
        <p className="muted" role="status">
          {network.message ?? "OpenAlex 未返回可核对的中心文献。"}
        </p>
      )}
      {network?.references && network.citations && root && (
        <>
          <p className="muted small">
            仅显示 OpenAlex 索引的一跳引用关系。
            {" "}<a href={root.url} target="_blank" rel="noreferrer">查看中心文献</a>
          </p>
          <CitationDirection title="本文引用 →" rows={targets("references")}
            coverage={network.references} limit={network.limit} />
          <CitationDirection title="← 引用本文" rows={targets("citations")}
            coverage={network.citations} limit={network.limit} />
        </>
      )}
    </section>
  );
}
