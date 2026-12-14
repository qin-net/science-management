"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import {
  Component, type ErrorInfo, type ReactNode, useEffect, useMemo, useState,
} from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, type ApiFailure } from "@/lib/api";
import type {
  BrainGraphEdge, BrainGraphNode, BrainGraphNodeType, BrainGraphProvenance,
  BrainGraphResponse,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

import styles from "./BrainStarMap.module.css";

/**
 * BRAIN-05 star map. The graph is drawn by react-force-graph (3D and 2D) from the
 * same read-only GET /projects/{id}/brain-graph payload as BRAIN-01/03/04. Nothing
 * here derives nodes, edges or permissions: every id on screen came back from the API.
 */
const ForceGraph3D = dynamic(() => import("react-force-graph-3d"), { ssr: false });
const ForceGraph2D = dynamic(() => import("react-force-graph-2d"), { ssr: false });

type ViewMode = "3d" | "2d" | "list";
type StarNode = BrainGraphNode & { x?: number; y?: number; z?: number };
type StarLink = BrainGraphEdge & { source: string; target: string };

const VIEW_LABELS: Record<ViewMode, string> = {
  "3d": "3D 星图",
  "2d": "2D 图谱",
  list: "列表",
};
const MAX_DEPTH = 3;
const GRAPH_HEIGHT = 560;

const TYPE_COLORS: Record<BrainGraphNodeType, string> = {
  paper: "#2f7f7a",
  author: "#a06a38",
  direction: "#4f7f5a",
  method: "#7a6f9a",
  experiment: "#a07a2f",
  dataset: "#5f8f5f",
  note: "#b06a6a",
  decision: "#8a7a3f",
  meeting: "#4f7fae",
  question: "#2f9a92",
  hypothesis: "#b06a8a",
  technique: "#8a8f98",
  draft: "#8a6fae",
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
};

function typeColor(type: string): string {
  return TYPE_COLORS[type as BrainGraphNodeType] ?? "#9aa5bd";
}

/** Mirrors the backend `_link` mapping so every evidence row can be opened. */
function provenanceHref(projectId: string, item: BrainGraphProvenance): string {
  const base = `/projects/${projectId}`;
  if (item.object_type === "paper") return `${base}/papers/${item.object_id}`;
  if (item.object_type === "research_question" || item.object_type === "research_hypothesis"
    || item.object_type === "research_plan_version") return `${base}/planning#project-questions`;
  if (item.object_type === "note") return `${base}/planning#notes`;
  if (item.object_type === "decision") return `${base}#project-decisions`;
  if (item.object_type === "meeting") return `${base}/meetings#project-meetings`;
  if (item.object_type === "literature_matrix_cell") return `${base}/literature`;
  if (item.object_type === "experiment_run" || item.object_type === "experiment_input_version") {
    return `${base}/experiments#project-experiments`;
  }
  return base;
}

function supportsWebGL(): boolean {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas.getContext("webgl2") ?? canvas.getContext("webgl"));
  } catch {
    return false;
  }
}

/** Measures the canvas host so react-force-graph gets a real pixel viewport. */
function useElementSize<T extends HTMLElement>() {
  const [element, setElement] = useState<T | null>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  useEffect(() => {
    if (!element) return;
    const update = () => setSize({
      width: element.clientWidth,
      height: element.clientHeight,
    });
    update();
    const observer = new ResizeObserver(update);
    observer.observe(element);
    return () => observer.disconnect();
  }, [element]);
  return { ref: setElement, size };
}

/**
 * A broken/absent WebGL context must not blank the whole page. Falling back to 2D
 * (and the always-available list) keeps the same API data reachable.
 */
class GraphErrorBoundary extends Component<
  { fallback: ReactNode; onError?: () => void; children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("3D star map failed", error, info);
    this.props.onError?.();
  }

  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

function ProvenanceList({
  projectId, items,
}: {
  projectId: string;
  items: BrainGraphProvenance[];
}) {
  return (
    <ul className={styles.provenance} aria-label="证据与出处" data-testid="brain-star-map-provenance">
      {items.map((item, index) => (
        <li key={`${item.object_type}:${item.object_id}:${item.field}:${index}`}>
          <span className={styles.objectType}>
            {OBJECT_LABELS[item.object_type] ?? item.object_type}
          </span>
          <span className="muted small">字段 {item.field}</span>
          <Link className="small" href={provenanceHref(projectId, item)}>查看来源</Link>
          {item.quote && <blockquote className={styles.quote}>{item.quote}</blockquote>}
        </li>
      ))}
    </ul>
  );
}

function NodeDetail({
  projectId, node, nodes, links, depth, onDepth, onExpand, expanding, error,
}: {
  projectId: string;
  node: BrainGraphNode;
  nodes: BrainGraphNode[];
  links: StarLink[];
  depth: number;
  onDepth: (depth: number) => void;
  onExpand: () => void;
  expanding: boolean;
  error: ApiFailure | null;
}) {
  const titles = new Map(nodes.map((item) => [item.id, item]));
  const routes = links.filter((edge) => edge.source === node.id || edge.target === node.id);
  return (
    <div className={styles.detail} data-testid="brain-star-map-detail">
      <div className={styles.detailHead}>
        <div>
          <span className={styles.typeBadge} style={{ borderColor: typeColor(node.type) }}>
            {node.type_label}
          </span>
          <strong>{node.title}</strong>
        </div>
        <Link className={styles.openLink} data-testid="brain-star-map-open-link" href={node.link}>
          打开对象
        </Link>
      </div>
      {node.detail && <p className="small">{node.detail}</p>}
      <ProvenanceList projectId={projectId} items={node.provenance} />
      <div className={styles.routes}>
        <strong className="small">关系路径</strong>
        {routes.length === 0 ? (
          <span className="muted small">没有与其他已返回节点相连的关系。</span>
        ) : (
          <ul className="list small" aria-label="关系路径">
            {routes.map((edge) => {
              const outgoing = edge.source === node.id;
              const other = titles.get(outgoing ? edge.target : edge.source);
              return (
                <li key={edge.id}>
                  {outgoing ? "→" : "←"} {edge.relation}：
                  {other ? other.title : "（对象未包含在本次结果中）"}
                </li>
              );
            })}
          </ul>
        )}
      </div>
      <div className={styles.expandRow}>
        <label>
          展开深度
          <select
            aria-label="展开深度"
            data-testid="brain-star-map-depth"
            value={depth}
            onChange={(event) => onDepth(Number(event.target.value))}
          >
            {Array.from({ length: MAX_DEPTH }, (_, index) => index + 1).map((value) => (
              <option key={value} value={value}>{value} 层</option>
            ))}
          </select>
        </label>
        <button
          type="button"
          data-testid="brain-star-map-expand"
          disabled={expanding}
          onClick={onExpand}
        >
          {expanding ? "正在展开…" : "展开邻居"}
        </button>
      </div>
      {error && <ErrorNotice error={error} />}
    </div>
  );
}

export function BrainStarMap({ projectId }: { projectId: string }) {
  const resource = useResource(
    () => api<BrainGraphResponse>(`/projects/${projectId}/brain-graph`),
    projectId,
  );
  const [mode, setMode] = useState<ViewMode | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [reducedMotion, setReducedMotion] = useState(false);
  const [webgl, setWebgl] = useState(true);
  const [dark, setDark] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<BrainGraphResponse | null>(null);
  const [expanding, setExpanding] = useState(false);
  const [expandError, setExpandError] = useState<ApiFailure | null>(null);
  const [depth, setDepth] = useState(1);
  const [layoutKey, setLayoutKey] = useState(0);
  const { ref: hostRef, size } = useElementSize<HTMLDivElement>();

  useEffect(() => {
    const query = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    const prefersReduced = query?.matches ?? false;
    const hasWebgl = supportsWebGL();
    setReducedMotion(prefersReduced);
    setWebgl(hasWebgl);
    setMode(prefersReduced ? "2d" : hasWebgl ? "3d" : "2d");
    if (prefersReduced) {
      setNotice("系统启用了减弱动效，默认使用 2D 视图；也可以手动切回 3D。");
    } else if (!hasWebgl) {
      setNotice("当前浏览器没有可用的 WebGL，已回退到 2D 视图。");
    }
  }, []);

  // Canvas text and edges cannot read CSS variables, so repaint when the theme flips.
  useEffect(() => {
    const root = document.documentElement;
    const sync = () => setDark(root.dataset.theme === "dark");
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(root, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);

  const view = expanded ?? resource.data;
  const nodes = view?.nodes ?? [];
  const known = useMemo(() => new Set(nodes.map((node) => node.id)), [nodes]);
  // Edges whose endpoints the API did not return are never drawn.
  const links = useMemo<StarLink[]>(
    () => (view?.edges ?? []).filter((edge) => known.has(edge.source) && known.has(edge.target)),
    [view, known],
  );
  const degree = useMemo(() => {
    const counts = new Map<string, number>();
    for (const link of links) {
      counts.set(link.source, (counts.get(link.source) ?? 0) + 1);
      counts.set(link.target, (counts.get(link.target) ?? 0) + 1);
    }
    return counts;
  }, [links]);

  const graphData = useMemo(() => ({
    // react-force-graph mutates its inputs with simulation coordinates, so clone.
    nodes: nodes.map((node) => ({ ...node })) as StarNode[],
    links: links.map((link) => ({ ...link })) as StarLink[],
  }), [view, nodes, links]);

  const selectedNode = nodes.find((node) => node.id === selected) ?? null;
  const rootTitle = expanded
    ? nodes.find((node) => node.id === expanded.expansion?.root)?.title ?? "所选节点"
    : null;

  function choose(next: ViewMode) {
    setMode(next);
    setNotice(null);
  }

  function resetExpansion() {
    setExpanded(null);
    setExpandError(null);
  }

  async function expand() {
    if (!selected) return;
    setExpanding(true);
    setExpandError(null);
    try {
      const query = new URLSearchParams({ node_id: selected, depth: String(depth) });
      setExpanded(await api<BrainGraphResponse>(`/projects/${projectId}/brain-graph?${query}`));
    } catch (failure) {
      setExpandError(failure as ApiFailure);
    } finally {
      setExpanding(false);
    }
  }

  function reloadAll() {
    resetExpansion();
    setLayoutKey((value) => value + 1);
    void resource.reload();
  }

  const nodeColor = (node: StarNode) => typeColor(node.type);
  const nodeLabel = (node: StarNode) => `${node.type_label}：${node.title}`;
  const nodeVal = (node: StarNode) => 3 + Math.min(degree.get(node.id) ?? 0, 8)
    + (node.id === selected ? 5 : 0);
  const linkLabel = (link: StarLink) => link.relation;
  const ink = dark ? "#e9e8e1" : "#1b1e1a";
  const halo = dark ? "#151614" : "#fffefa";
  const rule = dark ? "#5d6258" : "#b9b8ae";
  const accent = dark ? "#8cb4d8" : "#235789";

  function draw2dNode(node: StarNode, ctx: CanvasRenderingContext2D, scale: number) {
    const x = node.x ?? 0;
    const y = node.y ?? 0;
    const radius = 5 + Math.min(degree.get(node.id) ?? 0, 8) * 0.55
      + (node.id === selected ? 2 : 0);
    ctx.beginPath();
    ctx.arc(x, y, radius, 0, 2 * Math.PI);
    ctx.fillStyle = typeColor(node.type);
    ctx.fill();
    if (node.id === selected) {
      ctx.lineWidth = 2 / Math.max(scale, 0.2);
      ctx.strokeStyle = accent;
      ctx.stroke();
    }
    if (scale > 0.65) {
      const label = node.title.length > 20 ? `${node.title.slice(0, 19)}…` : node.title;
      const fontSize = Math.max(2.4, 11 / scale);
      ctx.font = `${fontSize}px ui-sans-serif, system-ui, sans-serif`;
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.lineWidth = 3 / scale;
      ctx.strokeStyle = halo;
      ctx.strokeText(label, x, y + radius + 1.5 / scale);
      ctx.fillStyle = ink;
      ctx.fillText(label, x, y + radius + 1.5 / scale);
    }
  }

  function paint2dPointer(node: StarNode, color: string, ctx: CanvasRenderingContext2D) {
    ctx.beginPath();
    ctx.arc(node.x ?? 0, node.y ?? 0, 7, 0, 2 * Math.PI);
    ctx.fillStyle = color;
    ctx.fill();
  }

  function renderGraph() {
    if (mode === "3d") {
      const fallback = (
        <div className={styles.canvasFallback} role="status">
          3D 视图无法初始化（可能缺少 WebGL 或显卡资源），请使用 2D 或列表视图。
        </div>
      );
      return (
        <GraphErrorBoundary
          key={`3d:${layoutKey}`}
          fallback={fallback}
          onError={() => {
            setMode("2d");
            setNotice("3D 视图初始化失败，已回退到 2D 视图。");
          }}
        >
          <ForceGraph3D
            graphData={graphData}
            width={size.width}
            height={size.height}
            backgroundColor="rgba(0,0,0,0)"
            nodeColor={nodeColor as never}
            nodeLabel={nodeLabel as never}
            nodeVal={nodeVal as never}
            nodeRelSize={6}
            nodeOpacity={0.9}
            linkColor={() => rule}
            linkWidth={1}
            linkLabel={linkLabel as never}
            linkDirectionalArrowLength={3}
            linkDirectionalArrowRelPos={1}
            onNodeClick={(node) => setSelected(String(node.id))}
            onBackgroundClick={() => setSelected(null)}
            enableNodeDrag={false}
            showNavInfo={false}
            cooldownTicks={reducedMotion ? 0 : 120}
            warmupTicks={reducedMotion ? 140 : 40}
            d3AlphaDecay={0.025}
          />
        </GraphErrorBoundary>
      );
    }
    return (
      <ForceGraph2D
        key={`2d:${layoutKey}`}
        graphData={graphData}
        width={size.width}
        height={size.height}
        backgroundColor="rgba(0,0,0,0)"
        nodeColor={nodeColor as never}
        nodeLabel={nodeLabel as never}
        nodeVal={nodeVal as never}
        linkColor={() => rule}
        linkWidth={1}
        linkLabel={linkLabel as never}
        linkDirectionalArrowLength={3}
        linkDirectionalArrowRelPos={1}
        nodeCanvasObject={draw2dNode as never}
        nodePointerAreaPaint={paint2dPointer as never}
        onNodeClick={(node) => setSelected(String(node.id))}
        onBackgroundClick={() => setSelected(null)}
        enableNodeDrag={false}
        cooldownTicks={reducedMotion ? 0 : 120}
        warmupTicks={reducedMotion ? 140 : 40}
        d3AlphaDecay={0.025}
      />
    );
  }

  return (
    <section className="panel stack" id="project-brain-star-map" aria-label="3D 知识星图"
      data-testid="brain-star-map-panel">
      <div className="row-between">
        <h2>3D 知识星图</h2>
        <div className="row small" role="group" aria-label="星图视图切换">
          {(["3d", "2d", "list"] as ViewMode[]).map((option) => (
            <button
              key={option}
              type="button"
              data-testid={`brain-star-map-${option}-toggle`}
              aria-pressed={mode === option}
              disabled={option === "3d" && !webgl}
              onClick={() => choose(option)}
            >
              {VIEW_LABELS[option]}
            </button>
          ))}
          <button type="button" data-testid="brain-star-map-refresh" onClick={reloadAll}>
            刷新星图
          </button>
        </div>
      </div>
      <p className="muted small">
        与科研图谱使用同一份只读节点/关系接口与权限过滤；模型推断、文本相似度和未持久化的外部引文边不会出现。
        颜色表示节点类型；点击节点查看详情，再从详情打开原始对象。
      </p>
      {notice && (
        <p className={styles.notice} role="status" data-testid="brain-star-map-notice">{notice}</p>
      )}
      {resource.loading && <Loading label="正在加载知识星图…" />}
      {resource.error && (
        <div data-testid="brain-star-map-error">
          <ErrorNotice error={resource.error} onRetry={reloadAll} />
        </div>
      )}
      {view && (view.empty || view.nodes.length === 0) && (
        <div className="empty" data-testid="brain-star-map-empty">
          这个项目还没有可组成知识星图的科研对象。
        </div>
      )}
      {view && !view.empty && view.nodes.length > 0 && (
        <>
          <div className={styles.metrics} data-testid="brain-star-map-counts">
            <span>节点 {view.counts.nodes}</span>
            <span>关系 {view.counts.edges}</span>
            <span className="muted">
              显示上限 节点 {view.coverage.node_cap} / 关系 {view.coverage.edge_cap}
            </span>
            {view.coverage.truncated && <span className="badge cancelled">已达到显示上限</span>}
          </div>
          {expanded && (
            <div className={styles.expandedRow} data-testid="brain-star-map-expanded">
              <span>
                已展开 {rootTitle} · 深度 {expanded.expansion?.depth}
                {" "}· 访问 {expanded.expansion?.visited} 个节点
                {expanded.expansion?.truncated ? "（已截断）" : ""}
              </span>
              <button type="button" data-testid="brain-star-map-back" onClick={resetExpansion}>
                返回全图
              </button>
            </div>
          )}
          <div className={styles.legend} aria-label="节点类型图例" data-testid="brain-star-map-legend">
            {view.node_types
              .filter((item) => nodes.some((node) => node.type === item.type))
              .map((item) => (
                <span key={item.type} className={styles.legendItem}>
                  <span className={styles.dot} style={{ background: typeColor(item.type) }} />
                  {item.label}
                </span>
              ))}
            <span className={styles.legendDivider}>关系</span>
            {view.relation_types.map((item) => (
              <span key={item.relation}>{item.label}</span>
            ))}
          </div>

          {mode === null ? (
            <Loading label="正在准备星图视图…" />
          ) : mode === "list" ? (
            <div className={styles.tableWrap} data-testid="brain-star-map-list">
              <table aria-label="知识星图节点列表">
                <caption className="muted small">
                  与图谱同一份 API 结果；可用键盘选择节点并查看证据。
                </caption>
                <thead>
                  <tr>
                    <th scope="col">类型</th>
                    <th scope="col">标题</th>
                    <th scope="col">关系</th>
                    <th scope="col">证据</th>
                    <th scope="col">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {nodes.map((node) => {
                    const related = links.filter(
                      (edge) => edge.source === node.id || edge.target === node.id,
                    );
                    const titles = new Map(nodes.map((item) => [item.id, item.title]));
                    return (
                      <tr key={node.id} data-testid="brain-star-map-node-row"
                        data-node-type={node.type}>
                        <td>
                          <span className={styles.legendItem}>
                            <span className={styles.dot} style={{ background: typeColor(node.type) }} />
                            {node.type_label}
                          </span>
                        </td>
                        <td>
                          <button type="button" className={styles.rowButton}
                            data-testid="brain-star-map-row-select"
                            aria-pressed={node.id === selected}
                            onClick={() => setSelected(node.id)}>
                            {node.title}
                          </button>
                        </td>
                        <td className="small">
                          {related.length === 0
                            ? "—"
                            : related.slice(0, 2).map((edge) => {
                              const outgoing = edge.source === node.id;
                              const other = titles.get(outgoing ? edge.target : edge.source);
                              return `${edge.relation} ${outgoing ? "→" : "←"} ${other ?? ""}`;
                            }).join("；")}
                        </td>
                        <td className="small">
                          {OBJECT_LABELS[node.provenance[0]?.object_type] ?? "—"}
                          {node.provenance[0] && ` · ${node.provenance[0].field}`}
                        </td>
                        <td>
                          <Link className="small" href={node.link}>打开</Link>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <>
              <div
                ref={hostRef}
                className={styles.canvas}
                style={{ height: GRAPH_HEIGHT }}
                data-testid={mode === "3d" ? "brain-star-map-3d" : "brain-star-map-2d"}
                aria-hidden="true"
              >
                {size.width > 0 ? renderGraph() : <Loading label="正在准备星图画布…" />}
              </div>
              <p className="muted small">
                画布内的节点不支持逐点键盘浏览；请使用“列表”视图或节点详情中的按钮完成同等操作。
              </p>
            </>
          )}

          {selectedNode && (
            <NodeDetail
              projectId={projectId}
              node={selectedNode}
              nodes={nodes}
              links={links}
              depth={depth}
              onDepth={setDepth}
              onExpand={expand}
              expanding={expanding}
              error={expandError}
            />
          )}
        </>
      )}
      {view && !view.empty && view.nodes.length > 0 && view.coverage.dropped_edges > 0 && (
        <p className="muted small">
          未建立 {view.coverage.dropped_edges} 条关系（
          {Object.entries(view.coverage.dropped_by_reason)
            .map(([reason, count]) => `${reason} ${count}`)
            .join("；")}
          ）；缺失或跨项目的引用不会补画。
        </p>
      )}
    </section>
  );
}
