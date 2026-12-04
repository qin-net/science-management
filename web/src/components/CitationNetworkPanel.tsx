"use client";

import { useState } from "react";

import { CitationFlow, type CitationEdge, type CitationNode } from "@/components/CitationFlow";
import { ErrorNotice } from "@/components/ui";
import { type ApiFailure, sendJson } from "@/lib/api";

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
  edges: CitationEdge[];
  references: Direction | null;
  citations: Direction | null;
};

function CitationDirection({ title, rows, coverage, limit, filtered }: {
  title: string;
  rows: CitationNode[];
  coverage: Direction;
  limit: number;
  filtered: boolean;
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
        {filtered && ` · 所选年份 ${rows.length} 条`}
      </p>
      {coverage.status !== "ok" && (
        <p className="muted small" role="status">
          {coverage.message ?? "OpenAlex 暂未返回该方向的完整数据。"}
        </p>
      )}
      {coverage.status === "ok" && coverage.count === 0 && (
        <p className="muted small">OpenAlex 在本次查询中未返回该方向的引用。</p>
      )}
      {years.map((year) => (
        <details key={year ?? "unknown"} open={filtered ? true : undefined}>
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
  const [year, setYear] = useState("all");
  const root = network?.root;
  const loadedNodes = network?.nodes ?? [];
  const filtered = year !== "all";
  const years = [...new Set(loadedNodes.filter((node) => node.id !== root?.id).map((node) => node.year))]
    .sort((left, right) => (right ?? 0) - (left ?? 0));
  const nodes = loadedNodes.filter((node) =>
    !filtered || node.id === root?.id || year === (node.year?.toString() ?? "unknown"),
  );
  const nodesById = new Map<string, CitationNode>(nodes.map((node) => [node.id, node]));
  const edges = network?.edges.filter((edge) =>
    edge.source === "openalex" && nodesById.has(edge.from) && nodesById.has(edge.to),
  ) ?? [];
  const targets = (direction: "references" | "citations") => {
    if (!root) return [];
    const peers: CitationNode[] = [];
    for (const edge of edges) {
      const other = direction === "references"
        ? (edge.from === root.id ? edge.to : null)
        : (edge.to === root.id ? edge.from : null);
      const node = other ? nodesById.get(other) : undefined;
      if (node) peers.push(node);
    }
    return peers;
  };

  async function load() {
    setBusy(true);
    setError(null);
    setNetwork(null);
    setYear("all");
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
            本次查询覆盖中心文献的一跳引用。
            {" "}<a href={root.url} target="_blank" rel="noreferrer">查看中心文献</a>
          </p>
          {years.length > 0 && (
            <label>
              发表年份
              <select aria-label="发表年份" value={year} onChange={(event) => setYear(event.target.value)}>
                <option value="all">全部年份</option>
                {years.map((item) => (
                  <option key={item ?? "unknown"} value={item?.toString() ?? "unknown"}>
                    {item === null ? "年份未知" : `${item} 年`}
                  </option>
                ))}
              </select>
            </label>
          )}
          {edges.length > 0 && <CitationFlow key={year} root={root} nodes={nodes} edges={edges} />}
          <CitationDirection title="本文引用 →" rows={targets("references")}
            coverage={network.references} limit={network.limit} filtered={filtered} />
          <CitationDirection title="← 引用本文" rows={targets("citations")}
            coverage={network.citations} limit={network.limit} filtered={filtered} />
        </>
      )}
    </section>
  );
}
