"use client";

import {
  Background,
  Controls,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node as FlowNode,
} from "@xyflow/react";
import Link from "next/link";
import { useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, type ApiFailure } from "@/lib/api";
import { useResource } from "@/lib/useResource";

import styles from "./IdeaGalaxy.module.css";

type NodeType = "problem" | "hypothesis" | "method" | "technology";
type EdgeType = "hypothesis_of" | "method_for";

type NodeRef = {
  object_type: string;
  object_id: string;
  label: string;
  route: string | null;
  url: string | null;
  detail: string | null;
};

type EvidenceQuote = {
  block_id: string;
  paper_id: string;
  version_id: string;
  page_no: number;
  content_hash: string;
  status: "current" | "superseded_version" | "superseded_parse" | "missing";
  quote: string | null;
  quote_truncated: boolean;
};

type IdeaNode = {
  id: string;
  type: NodeType;
  label: string;
  claim: string | null;
  detail: string | null;
  created_at: string;
  provenance: NodeRef[];
  evidence: EvidenceQuote[];
};

type IdeaEdge = {
  id: string;
  source: string;
  target: string;
  type: EdgeType;
  label: string;
  provenance: NodeRef[];
};

type Counts = Record<NodeType | "total", number>;

type IdeaGraph = {
  project_id: string;
  center: string | null;
  nodes: IdeaNode[];
  edges: IdeaEdge[];
  counts: Counts;
  dropped: { nodes: number; edges: number; evidence: number };
  truncated: boolean;
  limits: { nodes: number; edges: number; depth: number };
};

const TYPE_LABELS: Record<NodeType, string> = {
  problem: "问题",
  hypothesis: "假设",
  method: "方法组合",
  technology: "技术",
};
const COLUMN: Record<NodeType, number> = {
  hypothesis: 0,
  problem: 1,
  method: 2,
  technology: 3,
};
const COLUMN_X = [20, 330, 680, 1030];
const ROW_HEIGHT = 104;
const FIT = { maxZoom: 1, padding: 0.2 };
const STATUS_LABELS: Record<EvidenceQuote["status"], string> = {
  current: "当前来源",
  superseded_version: "论文已换版",
  superseded_parse: "解析已更新",
  missing: "来源缺失",
};

function layout(nodes: IdeaNode[]): Map<string, { x: number; y: number }> {
  const groups = new Map<NodeType, IdeaNode[]>();
  for (const node of nodes) {
    groups.set(node.type, [...(groups.get(node.type) ?? []), node]);
  }
  const positions = new Map<string, { x: number; y: number }>();
  for (const [type, items] of groups) {
    items.forEach((node, index) => {
      positions.set(node.id, {
        x: COLUMN_X[COLUMN[type]],
        y: (index - (items.length - 1) / 2) * ROW_HEIGHT,
      });
    });
  }
  return positions;
}

function flowGraph(
  data: IdeaGraph,
  onSelect: (node: IdeaNode) => void,
): { nodes: FlowNode[]; edges: Edge[] } {
  const positions = layout(data.nodes);
  const nodes: FlowNode[] = data.nodes.map((node) => ({
    id: node.id,
    position: positions.get(node.id) ?? { x: 0, y: 0 },
    sourcePosition: Position.Right,
    targetPosition: Position.Left,
    className: styles[node.type],
    ariaLabel: `${TYPE_LABELS[node.type]}：${node.claim ?? node.label}`,
    data: {
      label: (
        <button
          type="button"
          className={styles.card}
          data-testid="idea-node"
          data-kind={node.type}
          onClick={(event) => {
            event.stopPropagation();
            onSelect(node);
          }}
        >
          <span>{TYPE_LABELS[node.type]}</span>
          <strong title={node.claim ?? node.label}>{node.label}</strong>
          <em>
            {node.evidence.length > 0
              ? `含 ${node.evidence.length} 条原文引文`
              : `${node.provenance.length} 个来源`}
          </em>
        </button>
      ),
    },
  }));
  const edges: Edge[] = data.edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    type: "smoothstep",
    label: edge.label,
    selectable: false,
    ariaLabel: edge.label,
    markerEnd: { type: MarkerType.ArrowClosed, color: "#5b7a96" },
    labelStyle: { fill: "#b9cde0", fontSize: 11 },
    style: { stroke: "#5b7a96" },
  }));
  return { nodes, edges };
}

function EvidenceList({ evidence }: { evidence: EvidenceQuote[] }) {
  if (evidence.length === 0) {
    return <p className="muted small">这个节点没有可核对的逐字引文。</p>;
  }
  return (
    <ul className={styles.evidence}>
      {evidence.map((item) => (
        <li key={item.block_id}>
          {item.quote ? (
            <blockquote>
              {item.quote}
              {item.quote_truncated && <span className="muted small">（已截断）</span>}
            </blockquote>
          ) : (
            <p className="muted small">引文不可用：{STATUS_LABELS[item.status]}</p>
          )}
          <span className="muted small">
            第 {item.page_no} 页 · {STATUS_LABELS[item.status]} · 块 {item.block_id.slice(0, 8)}
          </span>
        </li>
      ))}
    </ul>
  );
}

function ProvenanceList({ refs }: { refs: NodeRef[] }) {
  return (
    <ul className={styles.refs}>
      {refs.map((ref) => (
        <li key={`${ref.object_type}:${ref.object_id}:${ref.url ?? ""}`}>
          {ref.route ? (
            <Link href={ref.route}>{ref.label}</Link>
          ) : (
            <span>{ref.label}</span>
          )}
          {ref.detail && <span className="muted small"> · {ref.detail}</span>}
          {ref.url && (
            <>
              {" "}
              <a href={ref.url} target="_blank" rel="noreferrer">
                打开记录链接
              </a>
            </>
          )}
          <span className={styles.objectType}>{ref.object_type}</span>
        </li>
      ))}
    </ul>
  );
}

export function IdeaGalaxy({ projectId }: { projectId: string }) {
  const base = `/projects/${projectId}/idea-galaxy`;
  const resource = useResource(() => api<IdeaGraph>(base), projectId);
  const [view, setView] = useState<"graph" | "table">("graph");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<IdeaGraph | null>(null);
  const [expanding, setExpanding] = useState(false);
  const [expandError, setExpandError] = useState<ApiFailure | null>(null);
  const data = resource.data;
  const selected = data?.nodes.find((node) => node.id === selectedId) ?? null;
  const flow = data ? flowGraph(data, select) : null;

  function select(node: IdeaNode) {
    setSelectedId(node.id);
    setExpanded(null);
    setExpandError(null);
  }

  async function expand(depth: number) {
    if (!selected) return;
    setExpanding(true);
    setExpandError(null);
    try {
      const query = new URLSearchParams({ node_id: selected.id, depth: String(depth) });
      setExpanded(await api<IdeaGraph>(`${base}/expand?${query}`));
    } catch (failure) {
      setExpandError(failure as ApiFailure);
    } finally {
      setExpanding(false);
    }
  }

  return (
    <section className="panel stack" aria-label="灵感星系" data-testid="idea-galaxy">
      <div className="row-between">
        <h2>灵感星系（Idea Galaxy）</h2>
        <div className="row" role="group" aria-label="视图切换">
          <button
            type="button"
            aria-pressed={view === "graph"}
            data-testid="idea-view-graph"
            onClick={() => setView("graph")}
          >
            图谱视图
          </button>
          <button
            type="button"
            aria-pressed={view === "table"}
            data-testid="idea-view-table"
            onClick={() => setView("table")}
          >
            表格视图
          </button>
        </div>
      </div>
      <p className="muted small">
        只读展示项目里已记录的问题、假设、方法和环境/链接，不调用模型，不生成推测节点。
      </p>

      {resource.loading && <Loading label="正在组装灵感星系…" />}
      {resource.error && (
        <div data-testid="idea-error">
          <ErrorNotice error={resource.error} onRetry={resource.reload} />
        </div>
      )}

      {data && data.counts.total === 0 && (
        <div className="empty" data-testid="idea-empty">
          这个项目还没有可追溯的问题、假设、方法或技术记录；图谱不会凭空生成节点。
        </div>
      )}

      {data && data.counts.total > 0 && (
        <>
          <p className="muted small" data-testid="idea-counts">
            问题 {data.counts.problem} · 假设 {data.counts.hypothesis} · 方法组合{" "}
            {data.counts.method} · 技术 {data.counts.technology} · 共 {data.counts.total} 个节点，
            {data.edges.length} 条边。
          </p>
          {data.truncated && (
            <div className="notice warn small" role="status" data-testid="idea-truncated">
              图谱已达上限并截断；部分来源未显示。
            </div>
          )}
          {(data.dropped.nodes > 0 ||
            data.dropped.edges > 0 ||
            data.dropped.evidence > 0) && (
            <p className="muted small" data-testid="idea-dropped">
              已丢弃无法核对的节点 {data.dropped.nodes} 个、边 {data.dropped.edges} 条、过期引文{" "}
              {data.dropped.evidence} 条。
            </p>
          )}

          {view === "graph" && flow ? (
            <div className={styles.flow} data-testid="idea-flow">
              <ReactFlow
                key={`${projectId}:${data.nodes.length}:${data.edges.length}`}
                defaultNodes={flow.nodes}
                defaultEdges={flow.edges}
                forceColorMode="dark"
                nodesDraggable={false}
                nodesConnectable={false}
                edgesReconnectable={false}
                deleteKeyCode={null}
                zoomOnScroll={false}
                minZoom={0.15}
                maxZoom={2}
                fitView
                fitViewOptions={FIT}
                ariaLabelConfig={{
                  "node.a11yDescription.default": "按回车选择节点，按方向键移动。",
                  "controls.zoomIn.ariaLabel": "放大灵感星系",
                  "controls.zoomOut.ariaLabel": "缩小灵感星系",
                  "controls.fitView.ariaLabel": "适配灵感星系",
                }}
              >
                <Background color="#2b3d4e" gap={18} />
                <Controls showInteractive={false} fitViewOptions={FIT} />
              </ReactFlow>
            </div>
          ) : (
            <div className={styles.tableWrap}>
              <table className={styles.table} data-testid="idea-table">
                <caption className="muted small">图谱节点与来源摘要</caption>
                <thead>
                  <tr>
                    <th scope="col">类型</th>
                    <th scope="col">名称</th>
                    <th scope="col">来源</th>
                    <th scope="col">原文引文</th>
                  </tr>
                </thead>
                <tbody>
                  {data.nodes.map((node) => (
                    <tr key={node.id}>
                      <td>{TYPE_LABELS[node.type]}</td>
                      <td>
                        <button type="button" onClick={() => select(node)}>
                          {node.label}
                        </button>
                      </td>
                      <td>{node.provenance.length}</td>
                      <td>{node.evidence[0]?.quote ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <table className={styles.table} data-testid="idea-edge-table">
                <caption className="muted small">关系</caption>
                <thead>
                  <tr>
                    <th scope="col">关系</th>
                    <th scope="col">起点</th>
                    <th scope="col">终点</th>
                  </tr>
                </thead>
                <tbody>
                  {data.edges.map((edge) => (
                    <tr key={edge.id}>
                      <td>{edge.label}</td>
                      <td>{data.nodes.find((node) => node.id === edge.source)?.label}</td>
                      <td>{data.nodes.find((node) => node.id === edge.target)?.label}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {selected && (
            <section className={styles.details} aria-label="节点详情" data-testid="idea-details">
              <h3>
                {TYPE_LABELS[selected.type]}：{selected.label}
              </h3>
              {selected.claim && <p className={styles.claim}>{selected.claim}</p>}
              {selected.detail && <p className="muted">详细记录：{selected.detail}</p>}
              <h4>来源对象</h4>
              <ProvenanceList refs={selected.provenance} />
              <h4>原文证据</h4>
              <EvidenceList evidence={selected.evidence} />
              <div className="row">
                <button type="button" disabled={expanding} onClick={() => void expand(1)}>
                  展开邻居（1 层）
                </button>
                <button type="button" disabled={expanding} onClick={() => void expand(2)}>
                  展开邻居（2 层）
                </button>
                {expanded && (
                  <button type="button" onClick={() => setExpanded(null)}>
                    收起邻居
                  </button>
                )}
              </div>
              {expanding && <p className="muted small">正在读取邻居…</p>}
              {expandError && <ErrorNotice error={expandError} onRetry={() => void expand(1)} />}
              {expanded && (
                <div className={styles.expansion} data-testid="idea-expansion">
                  <h4>
                    邻居：{expanded.nodes.length} 个节点、{expanded.edges.length} 条边
                  </h4>
                  <ul>
                    {expanded.nodes
                      .filter((node) => node.id !== selected.id)
                      .map((node) => (
                        <li key={node.id}>
                          <button type="button" onClick={() => select(node)}>
                            〔{TYPE_LABELS[node.type]}〕{node.label}
                          </button>
                          <span className="muted small">
                            {" "}
                            来源 {node.provenance.length} 项
                            {node.evidence.length > 0 ? " · 含原文引文" : ""}
                          </span>
                          {node.evidence[0]?.quote && (
                            <blockquote className={styles.quote}>
                              {node.evidence[0].quote}
                            </blockquote>
                          )}
                        </li>
                      ))}
                  </ul>
                </div>
              )}
            </section>
          )}
        </>
      )}
    </section>
  );
}
