"use client";

import { Background, Controls, MarkerType, Position, ReactFlow, type Edge, type Node } from "@xyflow/react";
import { useMemo, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api } from "@/lib/api";
import { STATUS_LABELS } from "@/lib/taskLabels";
import type { Task, TasksPage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const PAGE_SIZE = 200;

function arrange(tasks: Task[]): { nodes: Node[]; edges: Edge[] } {
  const byId = new Map(tasks.map((task) => [task.id, task]));
  const incoming = new Map<string, number>();
  const following = new Map<string, string[]>();
  const depth = new Map<string, number>();
  const edges: Edge[] = [];
  for (const task of tasks) {
    const visible = task.dependencies.filter((item) => byId.has(item.id));
    incoming.set(task.id, visible.length);
    for (const prerequisite of visible) {
      const successors = following.get(prerequisite.id) ?? [];
      successors.push(task.id);
      following.set(prerequisite.id, successors);
      edges.push({
        id: `${prerequisite.id}-${task.id}`, source: prerequisite.id, target: task.id,
        markerEnd: { type: MarkerType.ArrowClosed },
        className: prerequisite.status === "done" ? "task-edge-done" : "task-edge-waiting",
      });
    }
  }
  const queue = tasks.filter((task) => incoming.get(task.id) === 0).map((task) => task.id);
  for (let index = 0; index < queue.length; ++index) {
    const id = queue[index];
    for (const next of following.get(id) ?? []) {
      depth.set(next, Math.max(depth.get(next) ?? 0, (depth.get(id) ?? 0) + 1));
      const remaining = (incoming.get(next) ?? 0) - 1;
      incoming.set(next, remaining);
      if (remaining === 0) queue.push(next);
    }
  }
  const positions = new Map<number, number>();
  const nodes: Node[] = tasks.map((task) => {
    const column = depth.get(task.id) ?? 0;
    const row = positions.get(column) ?? 0;
    positions.set(column, row + 1);
    const waiting = task.dependencies.some((item) => item.status !== "done");
    return {
      id: task.id, position: { x: column * 248, y: row * 100 },
      sourcePosition: Position.Right, targetPosition: Position.Left,
      className: waiting ? "task-node-waiting" : "task-node-ready",
      ariaLabel: `${task.title}，${STATUS_LABELS[task.status]}${waiting ? "，等待前置任务" : ""}`,
      data: {
        label: (
          <div className="task-node-label">
            <strong title={task.title}>{task.title}</strong>
            <span>{STATUS_LABELS[task.status]}{waiting && " · 等待前置"}</span>
          </div>
        ),
      },
    };
  });
  return { nodes, edges };
}

export function TaskGraph({ projectId, assignee, refresh }: {
  projectId: string;
  assignee: string;
  refresh: string;
}) {
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const page = useResource(
    () => api<TasksPage>(`/projects/${projectId}/tasks?${new URLSearchParams({
      limit: String(PAGE_SIZE), offset: String(offset), ...(assignee ? { assignee } : {}),
    })}`),
    `${projectId}:${assignee}:${offset}:${refresh}`,
  );
  const graph = useMemo(() => arrange(page.data?.items ?? []), [page.data]);
  const task = page.data?.items.find((item) => item.id === selected);
  const visibleIds = useMemo(() => new Set(graph.nodes.map(({ id }) => id)), [graph.nodes]);
  const nodes = useMemo(() => graph.nodes.map((node) => ({ ...node, selected: node.id === selected })),
    [graph.nodes, selected]);

  return (
    <div className="stack" data-testid="task-dependency-graph">
      {page.error && <ErrorNotice error={page.error} onRetry={page.reload} />}
      {page.loading && <Loading />}
      {page.data && (
        <>
          <div className="row-between small">
            <span className="muted">节点连线由前置任务指向后续任务</span>
            <button type="button" onClick={() => void page.reload()}>刷新依赖图</button>
          </div>
          {graph.nodes.length ? (
            <div className="task-flow" aria-label="任务依赖关系图">
              <ReactFlow
                nodes={nodes}
                edges={graph.edges}
                forceColorMode="dark"
                nodesDraggable={false}
                nodesConnectable={false}
                edgesReconnectable={false}
                onNodeClick={(_, node) => setSelected(node.id)}
                onNodesChange={(changes) => {
                  const selectedNode = [...changes].find((change) => change.type === "select" && change.selected);
                  if (selectedNode) setSelected(selectedNode.id);
                }}
                onPaneClick={() => setSelected(null)}
                onlyRenderVisibleElements
                fitView
                minZoom={0.25}
                fitViewOptions={{ maxZoom: 1, padding: 0.18 }}
              >
                <Background color="#27314a" />
                <Controls showInteractive={false} />
              </ReactFlow>
            </div>
          ) : <div className="empty">这页没有任务。</div>}
          {task && (
            <div className="stack" data-testid="task-graph-detail">
              <strong>{task.title}</strong>
              {task.dependencies.length ? (
                <ul className="list small" aria-label="所选任务的前置条件">
                  {task.dependencies.map((item) => (
                    <li className="note-body" key={item.id}>
                      {item.title} · {STATUS_LABELS[item.status]}
                      {!visibleIds.has(item.id) && " · 画布外"}
                    </li>
                  ))}
                </ul>
              ) : <span className="muted small">无前置任务</span>}
            </div>
          )}
          {(offset > 0 || page.data.total > PAGE_SIZE) && (
            <div className="row small">
              <button type="button" disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>上一页</button>
              <span>第 {Math.floor(offset / PAGE_SIZE) + 1} 页，共 {page.data.total} 项</span>
              <button type="button" disabled={offset + PAGE_SIZE >= page.data.total}
                onClick={() => setOffset(offset + PAGE_SIZE)}>下一页</button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
