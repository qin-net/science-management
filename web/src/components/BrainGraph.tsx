"use client";

import {
  Background, Controls, MarkerType, Position, ReactFlow,
  type Edge, type Node as FlowNode,
} from "@xyflow/react";
import Link from "next/link";
import { useMemo, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, type ApiFailure } from "@/lib/api";
import { useResource } from "@/lib/useResource";

import styles from "./BrainGraph.module.css";

type NodeType =
  | "paper" | "method" | "experiment" | "dataset" | "note"
  | "decision" | "meeting" | "question" | "hypothesis" | "technique" | "draft"
  | "author" | "direction";
type Relation = "支持" | "反驳" | "改进" | "派生" | "验证" | "复用" | "对比" | "冲突" | "依赖";

type Provenance = {
  object_type: string;
  object_id: string;
  field: string;
  quote: string | null;
};
type GraphNode = {
  id: string;
  type: NodeType;
  type_label: string;
  title: string;
  detail: string | null;
  created_at: string | null;
  updated_at: string | null;
  link: string;
  provenance: Provenance[];
};
type GraphEdge = {
  id: string;
  source: string;
  target: string;
  relation: Relation;
  relation_label: string;
  provenance: Provenance[];
};
type GraphRow = {
  node_id: string;
  type: NodeType;
  type_label: string;
  title: string;
  relation: Relation | null;
  relation_label: string | null;
  target_id: string | null;
  target_title: string | null;
  source: Provenance;
};
type GraphResponse = {
  project_id: string;
  generated_at: string;
  empty: boolean;
  nodes: GraphNode[];
  edges: GraphEdge[];
  table: GraphRow[];
  node_types: { type: NodeType; label: string }[];
  relation_types: { relation: Relation; label: string }[];
  counts: { nodes: number; edges: number; table_rows: number };
  coverage: {
    source_objects: Record<string, number>;
    candidate_edges: number;
    accepted_edges: number;
    dropped_edges: number;
    dropped_by_reason: Record<string, number>;
    truncated: boolean;
    node_cap: number;
    edge_cap: number;
    notes: string;
  };
  expansion: { root: string; depth: number; visited: number; truncated: boolean } | null;
};

const TYPE_ORDER: NodeType[] = [
  "paper", "author", "direction", "method", "experiment", "dataset", "note",
  "decision", "meeting", "question", "hypothesis", "technique", "draft",
];
const TYPE_LABELS: Record<NodeType, string> = {
  paper: "论文", author: "作者", direction: "方向", method: "方法", experiment: "实验",
  dataset: "数据集", note: "笔记", decision: "决策", meeting: "会议", question: "问题",
  hypothesis: "假设", technique: "技术", draft: "草稿",
};
const OBJECT_LABELS: Record<string, string> = {
  paper: "论文",
  research_question: "研究问题",
  research_hypothesis: "研究假设",
  research_plan_version: "研究方案版本",
  note: "笔记",
  decision: "决策",
  meeting: "会议",
  experiment_run: "实验运行",
  experiment_input_version: "实验输入版本",
  literature_matrix_cell: "文献矩阵单元格",
  manuscript_version: "稿件版本",
};
const REASON_LABELS: Record<string, string> = {
  missing_target: "目标已删除或不属于本项目",
  unsupported_entity_type: "节点类型不在词表中",
  invalid_reference: "引用格式无效",
};

function provenanceHref(projectId: string, source: Provenance): string {
  const base = `/projects/${projectId}`;
  if (source.object_type === "paper") return `${base}/papers/${source.object_id}`;
  if (source.object_type === "literature_matrix_cell") return `${base}/papers/${source.object_id}`;
  if (source.object_type === "research_question" || source.object_type === "research_hypothesis"
    || source.object_type === "research_plan_version"
    || source.object_type === "manuscript_version") return `${base}/planning#project-questions`;
  if (source.object_type === "note") return `${base}/planning#notes`;
  if (source.object_type === "decision") return `${base}#project-decisions`;
  if (source.object_type === "meeting") return `${base}/meetings#project-meetings`;
  if (source.object_type === "experiment_run" || source.object_type === "experiment_input_version") {
    return `${base}/experiments#project-experiments`;
  }
  return base;
}

function arrange(nodes: GraphNode[], edges: GraphEdge[]): { nodes: FlowNode[]; edges: Edge[] } {
  const groups = new Map<NodeType, GraphNode[]>();
  for (const type of TYPE_ORDER) groups.set(type, []);
  for (const node of nodes) groups.get(node.type)?.push(node);
  const columns = TYPE_ORDER.filter((type) => (groups.get(type)?.length ?? 0) > 0);
  const positions = new Map<string, { x: number; y: number }>();
  columns.forEach((type, column) => {
    const group = groups.get(type) ?? [];
    group.forEach((node, row) => {
      positions.set(node.id, {
        x: column * 286,
        y: (row - (group.length - 1) / 2) * 104,
      });
    });
  });

  const flowNodes: FlowNode[] = nodes.map((node) => ({
    id: node.id,
    position: positions.get(node.id) ?? { x: 0, y: 0 },
    sourcePosition: Position.Right,
    targetPosition: Position.Left,
    className: styles[node.type],
    ariaLabel: `${node.type_label}，${node.title}`,
    data: {
      label: (
        <button
          type="button"
          className={styles.card}
          data-testid="brain-graph-node"
          data-node-id={node.id}
          data-node-type={node.type}
          aria-label={`${node.type_label}：${node.title}`}
        >
          <span>{node.type_label}</span>
          <strong title={node.title}>{node.title}</strong>
        </button>
      ),
    },
  }));
  const titles = new Map(nodes.map((node) => [node.id, node.title]));
  const flowEdges: Edge[] = edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    type: "smoothstep",
    label: edge.relation,
    ariaLabel: `${titles.get(edge.source) ?? edge.source} 与 ${titles.get(edge.target) ?? edge.target} 的关系：${edge.relation}`,
    markerEnd: { type: MarkerType.ArrowClosed },
    selectable: false,
    labelBgPadding: [4, 2],
    labelBgBorderRadius: 4,
  }));
  return { nodes: flowNodes, edges: flowEdges };
}

function ProvenanceList({ projectId, items }: { projectId: string; items: Provenance[] }) {
  return (
    <ul className={styles.provenance} aria-label="出处" data-testid="brain-graph-provenance">
      {items.map((item, index) => (
        <li key={`${item.object_type}:${item.object_id}:${item.field}:${index}`}>
          <span className={styles.provenanceType}>
            {OBJECT_LABELS[item.object_type] ?? item.object_type}
          </span>
          <span className="muted small">字段 {item.field}</span>
          <Link className="small" href={provenanceHref(projectId, item)}>
            查看来源
          </Link>
          {item.quote && <blockquote className={styles.quote}>{item.quote}</blockquote>}
        </li>
      ))}
    </ul>
  );
}

function NodeDetail({
  projectId, node, edges, nodes, expanding, onExpand,
}: {
  projectId: string;
  node: GraphNode;
  edges: GraphEdge[];
  nodes: GraphNode[];
  expanding: boolean;
  onExpand: () => void;
}) {
  const byId = new Map(nodes.map((item) => [item.id, item]));
  const related = edges.filter((edge) => edge.source === node.id || edge.target === node.id);
  return (
    <div className={styles.detail} data-testid="brain-graph-detail">
      <div className="row-between">
        <div>
          <span className={styles.typeBadge}>{node.type_label}</span>
          <strong>{node.title}</strong>
        </div>
        <button type="button" data-testid="brain-graph-expand" disabled={expanding}
          onClick={onExpand}>
          {expanding ? "正在展开…" : "展开邻居（深度 1）"}
        </button>
      </div>
      {node.detail && <p className="small">{node.detail}</p>}
      <ProvenanceList projectId={projectId} items={node.provenance} />
      {related.length > 0 && (
        <ul className="list small" aria-label="相关关系">
          {related.map((edge) => {
            const outgoing = edge.source === node.id;
            const other = byId.get(outgoing ? edge.target : edge.source);
            return (
              <li key={edge.id}>
                {outgoing ? "→" : "←"} {edge.relation}：{other?.title ?? (outgoing ? edge.target : edge.source)}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

export function BrainGraphPanel({ projectId }: { projectId: string }) {
  const resource = useResource(
    () => api<GraphResponse>(`/projects/${projectId}/brain-graph`),
    projectId,
  );
  const [mode, setMode] = useState<"graph" | "table">("graph");
  const [selected, setSelected] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<GraphResponse | null>(null);
  const [expanding, setExpanding] = useState(false);
  const [expandError, setExpandError] = useState<ApiFailure | null>(null);
  const [searchText, setSearchText] = useState("");
  const [searchResults, setSearchResults] = useState<GraphResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<ApiFailure | null>(null);

  const view = expanded ?? searchResults ?? resource.data;
  const flow = useMemo(
    () => (view ? arrange(view.nodes, view.edges) : { nodes: [], edges: [] }),
    [view],
  );
  const selectedNode = view?.nodes.find((node) => node.id === selected) ?? null;

  async function search() {
    const query = searchText.trim();
    if (!query) {
      setSearchResults(null);
      setSearchError(null);
      return;
    }
    setSearching(true);
    setSearchError(null);
    try {
      const params = new URLSearchParams({ q: query });
      const next = await api<GraphResponse>(`/projects/${projectId}/brain-graph/search?${params}`);
      setExpanded(null);
      setSearchResults(next);
    } catch (failure) {
      setSearchError(failure as ApiFailure);
    } finally {
      setSearching(false);
    }
  }

  function clearSearch() {
    setSearchText("");
    setSearchResults(null);
    setSearchError(null);
    setExpanded(null);
  }

  async function expand() {
    if (!selected) return;
    setExpanding(true);
    setExpandError(null);
    try {
      const query = new URLSearchParams({ node_id: selected, depth: "1" });
      const next = await api<GraphResponse>(`/projects/${projectId}/brain-graph?${query}`);
      setExpanded(next);
    } catch (failure) {
      setExpandError(failure as ApiFailure);
    } finally {
      setExpanding(false);
    }
  }

  function reset() {
    setExpanded(null);
    setExpandError(null);
  }

  return (
    <section className="panel stack" id="project-brain-graph" aria-label="科研图谱"
      data-testid="brain-graph-panel">
      <div className="row-between">
        <h2>科研图谱</h2>
        <div className="row small">
          <button type="button" aria-pressed={mode === "graph"} data-testid="brain-graph-graph-toggle"
            onClick={() => setMode("graph")}>图谱视图</button>
          <button type="button" aria-pressed={mode === "table"} data-testid="brain-graph-table-toggle"
            onClick={() => setMode("table")}>列表视图</button>
          <button type="button" onClick={() => {
            reset();
            clearSearch();
            void resource.reload();
          }}>刷新图谱</button>
        </div>
      </div>
      <p className="muted small">
        节点与关系只来自本项目已保存的对象和引用；模型推断、文本相似度与未持久化的外部引文边不会出现。
        节点上限 {view?.coverage.node_cap ?? 300}，关系上限 {view?.coverage.edge_cap ?? 600}。
      </p>
      <div className={styles.searchRow} role="search">
        <label htmlFor="brain-graph-search">搜索图谱</label>
        <input id="brain-graph-search" type="search" value={searchText}
          placeholder="按节点标题或详情搜索"
          data-testid="brain-graph-search-input"
          onChange={(event) => {
            const value = event.target.value;
            setSearchText(value);
            if (!value.trim()) {
              setSearchResults(null);
              setSearchError(null);
            }
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              void search();
            }
          }} />
        <button type="button" onClick={() => void search()}
          disabled={searching || !searchText.trim()}
          data-testid="brain-graph-search-submit">
          {searching ? "正在搜索…" : "搜索"}
        </button>
        {searchResults && (
          <button type="button" onClick={clearSearch} data-testid="brain-graph-search-clear">
            清除搜索
          </button>
        )}
      </div>
      {searchError && (
        <div data-testid="brain-graph-search-error">
          <ErrorNotice error={searchError} onRetry={() => void search()} />
        </div>
      )}
      {searchResults && (
        <div data-testid="brain-graph-search-results">
          <p className="muted small">
            搜索“{searchText.trim()}”：
            {searchResults.nodes.length === 0
              ? "没有匹配的节点。"
              : `找到 ${searchResults.counts.nodes} 个匹配节点（最多 ${searchResults.coverage.node_cap} 个）。`}
            {searchResults.coverage.truncated ? " 结果已达到上限。" : ""}
          </p>
          {searchResults.nodes.length > 0 && (
            <ul className="list small" aria-label="搜索结果">
              {searchResults.nodes.map((node) => (
                <li key={node.id}>
                  <button type="button" className={styles.rowButton}
                    aria-pressed={selected === node.id}
                    data-testid="brain-graph-search-result"
                    data-node-id={node.id}
                    onClick={() => {
                      setSelected(node.id);
                      setMode("graph");
                    }}>
                    {node.type_label} · {node.title}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {resource.loading && <Loading label="正在加载科研图谱…" />}
      {resource.error && (
        <div data-testid="brain-graph-error">
          <ErrorNotice error={resource.error} onRetry={resource.reload} />
        </div>
      )}
      {view && view.empty && (
        <div className="empty" data-testid="brain-graph-empty">
          这个项目还没有可组成图谱的科研对象。
        </div>
      )}
      {view && !view.empty && (
        <>
          <div className="row small" data-testid="brain-graph-counts">
            <span>节点 {view.counts.nodes}</span>
            <span>关系 {view.counts.edges}</span>
            <span>来源 {view.coverage.source_objects.papers ?? 0} 篇论文</span>
            {view.coverage.dropped_edges > 0 && (
              <span className="muted">
                未建立 {view.coverage.dropped_edges} 条关系
                （{Object.entries(view.coverage.dropped_by_reason)
                  .map(([reason, count]) => `${REASON_LABELS[reason] ?? reason} ${count}`)
                  .join("；")}）
              </span>
            )}
            {view.coverage.truncated && <span className="badge cancelled">已达到显示上限</span>}
          </div>
          {expanded && (
            <div className="row small" data-testid="brain-graph-expanded">
              <span>
                已展开 {view.nodes.find((node) => node.id === expanded.expansion?.root)?.title ?? "所选节点"}
                · 深度 {expanded.expansion?.depth} · 访问 {expanded.expansion?.visited} 个节点
                {expanded.expansion?.truncated ? "（已截断）" : ""}
              </span>
              <button type="button" data-testid="brain-graph-back" onClick={reset}>返回全图</button>
            </div>
          )}
          {expandError && <ErrorNotice error={expandError} />}
          <div className={styles.legend} aria-label="图例">
            {view.node_types.filter((item) => view.nodes.some((node) => node.type === item.type))
              .map((item) => <span key={item.type} className={styles[item.type]}>{item.label}</span>)}
            <span className={styles.legendDivider}>关系</span>
            {view.relation_types.map((item) => <span key={item.relation}>{item.label}</span>)}
          </div>

          {mode === "graph" ? (
            <div className={styles.flow} data-testid="brain-graph-viewport">
              <ReactFlow
                nodes={flow.nodes.map((node) => ({ ...node, selected: node.id === selected }))}
                edges={flow.edges}
                                nodesDraggable={false}
                nodesConnectable={false}
                edgesReconnectable={false}
                onNodeClick={(_, node) => setSelected(node.id)}
                onNodesChange={(changes) => {
                  const picked = [...changes].find((change) => change.type === "select" && change.selected);
                  if (picked) setSelected(picked.id);
                }}
                onPaneClick={() => setSelected(null)}
                onlyRenderVisibleElements
                fitView
                minZoom={0.2}
                maxZoom={2}
                fitViewOptions={{ maxZoom: 1, padding: 0.18 }}
                ariaLabelConfig={{
                  "node.a11yDescription.default": "按回车选择节点，按方向键移动，按 Esc 取消选择。",
                  "controls.zoomIn.ariaLabel": "放大科研图谱",
                  "controls.zoomOut.ariaLabel": "缩小科研图谱",
                  "controls.fitView.ariaLabel": "适配科研图谱",
                }}
              >
                <Background gap={18} />
                <Controls showInteractive={false} />
              </ReactFlow>
            </div>
          ) : (
            <div className={styles.tableWrap}>
              <table aria-label="科研图谱列表" data-testid="brain-graph-table">
                <caption className="muted small">
                  与图谱同一份数据；来源不可用时会标出字段。
                </caption>
                <thead>
                  <tr><th scope="col">类型</th><th scope="col">标题</th>
                    <th scope="col">关系</th><th scope="col">来源</th></tr>
                </thead>
                <tbody>
                  {view.table.map((row, index) => (
                    <tr key={`${row.node_id}:${row.relation ?? "none"}:${index}`}
                      data-testid="brain-graph-table-row" data-node-type={row.type}>
                      <td>{row.type_label}</td>
                      <td>
                        <button type="button" className={styles.rowButton}
                          data-testid="brain-graph-row-select"
                          onClick={() => {
                            setSelected(row.node_id);
                            setMode("graph");
                          }}>
                          {row.title}
                        </button>
                      </td>
                      <td>
                        {row.relation
                          ? `${row.relation} → ${row.target_title ?? row.target_id}`
                          : "—"}
                      </td>
                      <td className="small">
                        <span>{OBJECT_LABELS[row.source.object_type] ?? row.source.object_type}</span>
                        {" · "}{row.source.field}
                        {row.source.quote && <div className={styles.sourceQuote}>{row.source.quote}</div>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {selectedNode && (
            <NodeDetail
              projectId={projectId}
              node={selectedNode}
              edges={view.edges}
              nodes={view.nodes}
              expanding={expanding}
              onExpand={() => void expand()}
            />
          )}
          {!selectedNode && (
            <p className="muted small">选择节点查看类型、出处、引文与相邻关系；可展开有界深度的邻居。</p>
          )}
        </>
      )}
    </section>
  );
}
