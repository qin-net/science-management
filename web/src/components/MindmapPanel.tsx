"use client";

import {
  Background, Controls, Position, ReactFlow,
  type Edge, type Node as FlowNode,
} from "@xyflow/react";
import { useMemo, useState } from "react";

import { ErrorNotice } from "@/components/ui";
import { api, type ApiFailure } from "@/lib/api";
import {
  buildMindmap, MINDMAP_LIMITS, type Mindmap, type MindmapNode, type MindmapRef,
} from "@/lib/mindmap";
import type { Block, PaperStructure, Version } from "@/lib/types";

import styles from "./MindmapPanel.module.css";

const KIND_LABELS: Record<MindmapNode["kind"], string> = {
  root: "文献",
  section: "章节",
  page: "页面",
  block: "文本块",
};
const FIT = { maxZoom: 0.95, padding: 0.2 };

function spanLabel(node: MindmapNode): string {
  if (node.kind === "root") return KIND_LABELS.root;
  if (node.kind === "page") return KIND_LABELS.page;
  return node.ref.pageNo ? `${KIND_LABELS[node.kind]} · 第 ${node.ref.pageNo} 页` : KIND_LABELS[node.kind];
}

/**
 * Lays out the three levels left-to-right. Sections sit around the root; each section's blocks sit
 * around the section. Positions are deterministic because the builder already ordered the nodes.
 */
function arrange(
  map: Mindmap,
  onJump: (ref: MindmapRef) => void,
): { nodes: FlowNode[]; edges: Edge[] } {
  const byParent = new Map<string | null, MindmapNode[]>();
  for (const node of map.nodes) {
    byParent.set(node.parentId, [...(byParent.get(node.parentId) ?? []), node]);
  }
  const positions = new Map<string, { x: number; y: number }>();
  if (map.rootId) positions.set(map.rootId, { x: 0, y: 0 });
  const top = map.rootId ? byParent.get(map.rootId) ?? [] : [];
  top.forEach((node, index) =>
    positions.set(node.id, { x: 270, y: (index - (top.length - 1) / 2) * 118 }),
  );
  for (const parent of top) {
    const y = positions.get(parent.id)?.y ?? 0;
    const children = byParent.get(parent.id) ?? [];
    children.forEach((node, index) =>
      positions.set(node.id, { x: 545, y: y + (index - (children.length - 1) / 2) * 74 }),
    );
  }

  const locate = (node: MindmapNode) => {
    if (node.ref.blockId || node.ref.pageNo) onJump(node.ref);
  };

  const nodes: FlowNode[] = map.nodes.map((node) => ({
    id: node.id,
    position: positions.get(node.id) ?? { x: (node.depth - 1) * 270, y: 0 },
    sourcePosition: Position.Right,
    targetPosition: Position.Left,
    className: styles[node.kind],
    ariaLabel: `${KIND_LABELS[node.kind]}，${node.fullText ?? node.label}${
      node.ref.pageNo ? `，第 ${node.ref.pageNo} 页` : ""
    }`,
    data: {
      label: (
        <button
          type="button"
          className={styles.card}
          data-testid="mindmap-node"
          data-kind={node.kind}
          data-block-id={node.ref.blockId ?? ""}
          data-page={node.ref.pageNo ?? ""}
          onClick={(event) => {
            event.stopPropagation();
            locate(node);
          }}
        >
          <span>{spanLabel(node)}</span>
          <strong title={node.fullText ?? node.label}>{node.label}</strong>
        </button>
      ),
    },
  }));
  const byId = new Map(map.nodes.map((node) => [node.id, node]));
  const edges: Edge[] = map.nodes.flatMap((node) =>
    node.parentId
      ? [{
          id: `${node.parentId}->${node.id}`,
          source: node.parentId,
          target: node.id,
          type: "smoothstep",
          selectable: false,
          ariaLabel: `${byId.get(node.parentId)?.label ?? ""} 包含 ${node.label}`,
        }]
      : [],
  );
  return { nodes, edges };
}

export function MindmapPanel({
  base,
  version,
  paperTitle,
  filename,
  blocks,
  blocksLoading,
  onJump,
}: {
  base: string;
  version: Version;
  paperTitle: string | null;
  filename: string | null;
  blocks: Block[];
  blocksLoading: boolean;
  onJump: (ref: MindmapRef) => void;
}) {
  const [map, setMap] = useState<Mindmap | null>(null);
  const [generation, setGeneration] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const flow = useMemo(
    () => (map && map.nodes.length > 0 ? arrange(map, onJump) : null),
    [map, onJump],
  );

  async function generate() {
    setLoading(true);
    setError(null);
    try {
      const structure = await api<PaperStructure>(`${base}/structure`);
      // A structure response from another version/parse must not be attached to this canvas.
      const current = structure.version_id === version.id
        && structure.parse_job_id === version.current_parse_job_id;
      const headings = current
        ? structure.items
            .filter((item) => item.kind === "section_header")
            .map((item) => ({
              id: item.id,
              seq: item.seq,
              page_no: item.page_no,
              title: item.title,
              bbox: item.bbox,
            }))
        : [];
      const next = buildMindmap({ title: paperTitle, filename, headings, blocks });
      setMap(next);
      setGeneration((value) => value + 1);
    } catch (failure) {
      setMap(null);
      setError(failure as ApiFailure);
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="stack" data-testid="mindmap-panel">
      <div className="row-between">
        <h2>结构导图</h2>
        <button
          type="button"
          data-testid="mindmap-generate"
          disabled={loading || blocksLoading}
          onClick={() => void generate()}
        >
          {loading ? "正在生成…" : "生成结构导图"}
        </button>
      </div>
      <p className="muted small">
        从当前 PDF 版本的章节或文本块生成，最多 {MINDMAP_LIMITS.maxNodes} 个节点、
        {MINDMAP_LIMITS.maxTopLevel} 个顶层分组、{MINDMAP_LIMITS.maxDepth} 层；节点可回到原文。
      </p>
      {blocksLoading && <p className="muted small" data-testid="mindmap-block-wait">正在读取解析文本…</p>}
      {loading && <p className="muted small" data-testid="mindmap-loading">正在生成结构导图…</p>}
      {error && (
        <div data-testid="mindmap-error">
          <ErrorNotice error={error} onRetry={() => void generate()} />
        </div>
      )}
      {map && map.source === "empty" && (
        <div className="empty" data-testid="mindmap-empty">
          这个版本没有可用于生成结构导图的章节或文本块。
        </div>
      )}
      {map && map.nodes.length > 0 && (
        <>
          <p className="muted small" data-testid="mindmap-source">
            {map.source === "structure"
              ? "已按 Docling 章节结构生成。"
              : "此版本没有可用的章节结构，已按页分组。"}
            {" "}
            共 {map.nodes.length} 个节点。
          </p>
          {map.truncated && (
            <div className="notice warn small" data-testid="mindmap-truncated" role="status">
              已截断：最多显示 {MINDMAP_LIMITS.maxTopLevel} 个顶层分组、
              {MINDMAP_LIMITS.maxNodes} 个节点、{MINDMAP_LIMITS.maxDepth} 层。
              {map.truncatedSections > 0 && ` 省略 ${map.truncatedSections} 个顶层分组。`}
              {map.truncatedChildren > 0 && ` 省略 ${map.truncatedChildren} 个文本块。`}
            </div>
          )}
          {flow && (
            <div className={styles.flow} data-testid="mindmap-flow">
              <ReactFlow
                key={generation}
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
                onNodeClick={(_, node) => {
                  const item = map.nodes.find((candidate) => candidate.id === node.id);
                  if (item && (item.ref.blockId || item.ref.pageNo)) onJump(item.ref);
                }}
                ariaLabelConfig={{
                  "node.a11yDescription.default": "按回车跳到对应原文，按方向键移动节点。",
                  "controls.zoomIn.ariaLabel": "放大结构导图",
                  "controls.zoomOut.ariaLabel": "缩小结构导图",
                  "controls.fitView.ariaLabel": "适配结构导图",
                }}
              >
                <Background color="#2b3d4e" gap={18} />
                <Controls showInteractive={false} fitViewOptions={FIT} />
              </ReactFlow>
            </div>
          )}
        </>
      )}
    </section>
  );
}
