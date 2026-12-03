"use client";

import {
  Background, Controls, MarkerType, Position, ReactFlow,
  type Edge, type Node, type OnSelectionChangeFunc,
} from "@xyflow/react";
import { useCallback, useMemo, useState } from "react";

import styles from "./CitationFlow.module.css";

export type CitationNode = {
  id: string;
  title: string | null;
  doi: string | null;
  year: number | null;
  url: string;
};
export type CitationEdge = { from: string; to: string; source: "openalex" };

type Role = "center" | "incoming" | "outgoing" | "reciprocal";
const ROLE_LABELS: Record<Role, string> = {
  center: "中心文献",
  incoming: "引用本文",
  outgoing: "本文引用",
  reciprocal: "双向引用",
};
const COLORS = { incoming: "#62c9cf", outgoing: "#e7b874" };
const ROWS_PER_COLUMN = 6;
const FIT = { maxZoom: 1.1, padding: 0.13 };

function layout(root: CitationNode, peers: CitationNode[], citationEdges: CitationEdge[]) {
  const incoming = new Set(citationEdges.filter((edge) => edge.to === root.id).map((edge) => edge.from));
  const outgoing = new Set(citationEdges.filter((edge) => edge.from === root.id).map((edge) => edge.to));
  const lanes: Record<Role, CitationNode[]> = { center: [], incoming: [], outgoing: [], reciprocal: [] };
  for (const node of peers) {
    if (node.id === root.id) continue;
    const role = incoming.has(node.id)
      ? (outgoing.has(node.id) ? "reciprocal" : "incoming")
      : "outgoing";
    lanes[role].push(node);
  }
  const roles = new Map<string, Role>();
  function nodeCard(node: CitationNode, role: Role, x: number, y: number): Node {
    roles.set(node.id, role);
    const title = node.title ?? node.id;
    return {
      id: node.id,
      position: { x, y },
      sourcePosition: role === "reciprocal" ? Position.Top : Position.Right,
      targetPosition: Position.Left,
      className: styles[role],
      ariaLabel: `${ROLE_LABELS[role]}，${title}，${node.year ?? "年份未知"}`,
      data: {
        label: (
          <div className={styles.card}>
            <span>{role === "center" || role === "reciprocal" ? ROLE_LABELS[role] : node.year ?? "年份未知"}</span>
            <strong title={title}>{title}</strong>
          </div>
        ),
      },
    };
  }

  const nodes = [nodeCard(root, "center", 0, 0)];
  for (const role of ["incoming", "outgoing"] as const) {
    const papers = lanes[role].sort((left, right) => (right.year ?? 0) - (left.year ?? 0));
    for (const [index, node] of papers.entries()) {
      const column = Math.floor(index / ROWS_PER_COLUMN);
      const row = index % ROWS_PER_COLUMN;
      const size = Math.min(ROWS_PER_COLUMN, papers.length - column * ROWS_PER_COLUMN);
      const x = (role === "incoming" ? -1 : 1) * (260 + column * 230);
      nodes.push(nodeCard(node, role, x, (row - (size - 1) / 2) * 86));
    }
  }
  for (const [index, node] of lanes.reciprocal.entries()) {
    nodes.push(nodeCard(node, "reciprocal", (index % 3 - 1) * 232, 310 + Math.floor(index / 3) * 86));
  }
  const titles = new Map(peers.map((node) => [node.id, node.title ?? node.id]));
  const edges: Edge[] = citationEdges.map((edge) => {
    const color = edge.to === root.id ? COLORS.incoming : COLORS.outgoing;
    return {
      id: `${edge.from}-${edge.to}`,
      source: edge.from,
      target: edge.to,
      type: "smoothstep",
      ariaLabel: `${titles.get(edge.from) ?? edge.from} 引用 ${titles.get(edge.to) ?? edge.to}，OpenAlex`,
      style: { stroke: color, strokeWidth: 2 },
      markerEnd: { type: MarkerType.ArrowClosed, color },
      selectable: false,
    };
  });
  return { nodes, edges, roles };
}

export function CitationFlow({ root, nodes, edges }: {
  root: CitationNode;
  nodes: CitationNode[];
  edges: CitationEdge[];
}) {
  const flow = useMemo(() => layout(root, nodes, edges), [root, nodes, edges]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected = nodes.find((node) => node.id === selectedId);
  const selectedRole = selected && flow.roles.get(selected.id);
  const select: OnSelectionChangeFunc = useCallback(({ nodes: active }) => {
    setSelectedId(active[0]?.id ?? null);
  }, []);

  return (
    <section className="stack" aria-label="引文关系图">
      <div className={styles.legend}>
        <span className={styles.incomingKey}>引用本文 → 中心</span>
        <span className={styles.outgoingKey}>中心 → 本文引用</span>
        <span>实线 · OpenAlex 已核对的引用关系</span>
      </div>
      <div className={styles.flow} data-testid="citation-graph-viewport">
        <ReactFlow
          defaultNodes={flow.nodes}
          defaultEdges={flow.edges}
          forceColorMode="dark"
          nodesConnectable={false}
          edgesReconnectable={false}
          nodeDragThreshold={4}
          deleteKeyCode={null}
          zoomOnScroll={false}
          minZoom={0.12}
          maxZoom={2}
          fitView
          fitViewOptions={FIT}
          onSelectionChange={select}
          ariaLabelConfig={{
            "node.a11yDescription.default": "按回车选择文献，按方向键移动节点，按 Esc 取消选择。",
            "controls.zoomIn.ariaLabel": "放大引文图",
            "controls.zoomOut.ariaLabel": "缩小引文图",
            "controls.fitView.ariaLabel": "适配引文图",
          }}
        >
          <Background color="#2b3d4e" gap={18} />
          <Controls showInteractive={false} fitViewOptions={FIT} />
        </ReactFlow>
      </div>
      <div className={styles.selection} aria-live="polite">
        {selected ? (
          <div className="stack" data-testid="citation-graph-selection">
            <p><strong>{selected.title ?? selected.id}</strong></p>
            <span className="muted small">
              {selectedRole && ROLE_LABELS[selectedRole]} · {selected.year ?? "年份未知"}
              {selected.doi && ` · DOI ${selected.doi}`}
            </span>
            <a href={selected.url} target="_blank" rel="noreferrer">在 OpenAlex 查看</a>
          </div>
        ) : <p className="muted small">可拖动画布浏览，选择节点查看文献来源。</p>}
      </div>
    </section>
  );
}
