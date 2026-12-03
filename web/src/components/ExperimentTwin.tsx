"use client";

import {
  Background,
  Controls,
  MarkerType,
  ReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import { useEffect, useMemo, useState } from "react";

import { FLOW_NODE_TYPES, type GraphNodeData } from "@/components/FlowGraphNode";
import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { NODE_STATUS_LABELS, RUN_STATUS_LABELS } from "@/lib/labFlow";
import type {
  FlowRunDetail,
  FlowRunNode,
  FlowRunPage,
  FlowRunSummary,
  FlowVersionDetail,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const NODE_STATUS_CLASS: Record<string, string> = {
  pending: "queued",
  running: "running",
  succeeded: "succeeded",
  failed: "failed",
  blocked: "failed",
  skipped: "cancelled",
  cancelled: "cancelled",
  not_executed: "unavailable",
};

function formatDuration(ms: number | null): string {
  if (ms === null) return "未报告";
  return ms < 1000 ? `${ms} 毫秒` : `${(ms / 1000).toFixed(1)} 秒`;
}

function safeJson(value: unknown): string {
  const text = JSON.stringify(value, null, 2);
  return text === undefined || text === "{}" ? "未报告" : text;
}

function graph(
  detail: FlowRunDetail | null,
): { nodes: Node[]; edges: Edge[] } {
  if (!detail) return { nodes: [], edges: [] };
  const nodes: Node[] = detail.nodes.map((node) => {
    const data: GraphNodeData = {
      spec: {
        node_key: node.node_key,
        node_type: node.node_type,
        label: node.label,
        params: node.params,
        input_ports: node.input_ports,
        output_ports: node.output_ports,
        position: node.position,
      },
      status: node.status,
    };
    return {
      id: node.node_key,
      type: "flow",
      position: node.position,
      data,
      className: `flow-twin-node flow-run-${node.status}`,
      ariaLabel: `${node.label}，${NODE_STATUS_LABELS[node.status]}`,
      selectable: true,
      draggable: false,
      connectable: false,
    };
  });
  const statuses = new Map(detail.nodes.map((node) => [node.node_key, node.status]));
  const edges: Edge[] = detail.edges.map((edge) => ({
    id: `${edge.source_node_key}:${edge.source_port}->${edge.target_node_key}:${edge.target_port}`,
    source: edge.source_node_key,
    target: edge.target_node_key,
    sourceHandle: edge.source_port,
    targetHandle: edge.target_port,
    markerEnd: { type: MarkerType.ArrowClosed },
    className: `flow-edge-${statuses.get(edge.target_node_key) ?? "pending"}`,
  }));
  return { nodes, edges };
}

function RunBadge({ run }: { run: FlowRunSummary | FlowRunDetail }) {
  return (
    <span
      className={`badge ${run.status === "unavailable" ? "cancelled" : run.status}`}
      data-testid="flow-run-status"
      data-status={run.status}
    >
      {RUN_STATUS_LABELS[run.status]}
    </span>
  );
}

function NodeDetail({
  node,
  canWrite,
  busy,
  onRetry,
}: {
  node: FlowRunNode;
  canWrite: boolean;
  busy: boolean;
  onRetry: () => void;
}) {
  return (
    <section className="flow-node-detail" aria-label="节点详情" data-testid="flow-node-detail">
      <div className="row-between">
        <h3>{node.label}</h3>
        <span
          className={`badge ${NODE_STATUS_CLASS[node.status] ?? "cancelled"}`}
          data-testid="twin-node-status"
        >
          {NODE_STATUS_LABELS[node.status]}
        </span>
      </div>
      <p className="muted small">
        节点 {node.node_key} · 第 {node.attempt} 次尝试 · 耗时 {formatDuration(node.duration_ms)} ·
        更新于 {formatTime(node.updated_at)}
      </p>
      {node.failure_reason && (
        <div className="notice error" data-testid="twin-node-failure">
          <strong>失败、阻塞或未执行原因</strong>
          <span>{node.failure_reason}</span>
        </div>
      )}
      <div className="flow-io-grid">
        <div>
          <h4>输入</h4>
          <pre className="flow-json">{safeJson(node.inputs)}</pre>
        </div>
        <div>
          <h4>输出</h4>
          <pre className="flow-json">{safeJson(node.outputs)}</pre>
        </div>
        <div>
          <h4>资源</h4>
          <pre className="flow-json">{safeJson(node.resources)}</pre>
        </div>
      </div>
      <div className="stack small">
        <span className="muted" data-testid="twin-evidence">
          证据记录：{node.evidence_ids.join("，")}
        </span>
        {canWrite && node.status === "failed" && (
          <div>
            <button type="button" disabled={busy} onClick={onRetry}>
              {busy ? "正在重试…" : "重试这个节点"}
            </button>
            <span className="muted small"> 下游节点会被标记为阻塞，直到新事件到达。</span>
          </div>
        )}
      </div>
    </section>
  );
}

export function ExperimentTwin({
  projectId,
  version,
  canWrite,
  refresh,
  focusRunId,
}: {
  projectId: string;
  version: FlowVersionDetail | null;
  canWrite: boolean;
  refresh: number;
  focusRunId: string | null;
}) {
  const [selectedRun, setSelectedRun] = useState<string | null>(null);
  const [selectedNode, setSelectedNode] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const versionId = version?.id ?? "";

  useEffect(() => {
    setSelectedRun(null);
    setSelectedNode(null);
  }, [focusRunId, refresh, versionId]);

  const query = new URLSearchParams({ limit: "20" });
  if (versionId) query.set("flow_version_id", versionId);
  const runs = useResource(
    () =>
      api<FlowRunPage>(`/projects/${projectId}/lab/runs?${query.toString()}`),
    `${projectId}:${versionId}:${refresh}`,
  );
  const activeRun = selectedRun ?? focusRunId ?? runs.data?.items[0]?.id ?? null;
  const detail = useResource<FlowRunDetail | null>(
    () =>
      activeRun
        ? api<FlowRunDetail>(`/projects/${projectId}/lab/runs/${activeRun}`)
        : Promise.resolve(null),
    `${projectId}:${activeRun ?? "none"}`,
  );

  const view = useMemo(() => graph(detail.data), [detail.data]);
  const run = detail.data;
  const node = useMemo(
    () => run?.nodes.find((item) => item.node_key === selectedNode) ?? null,
    [run, selectedNode],
  );
  const nodes = useMemo(
    () =>
      view.nodes.map((item) => ({
        ...item,
        selected: item.id === selectedNode,
      })),
    [view.nodes, selectedNode],
  );

  async function retry() {
    if (!run || !node) return;
    setBusy(true);
    setError(null);
    try {
      await sendJson<FlowRunDetail>(
        `/projects/${projectId}/lab/runs/${run.id}/retry`,
        "POST",
        { node_key: node.node_key },
      );
      await runs.reload();
      await detail.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel flow-twin" role="region" aria-label="实验数字孪生" data-testid="flow-twin">
      <div className="row-between">
        <h2>实验数字孪生</h2>
        <div className="row">
          {runs.data && runs.data.items.length > 0 && (
            <label style={{ width: "auto" }}>
              运行记录
              <select
                aria-label="选择运行记录"
                value={activeRun ?? ""}
                onChange={(event) => {
                  setSelectedRun(event.target.value);
                  setSelectedNode(null);
                }}
              >
                {runs.data.items.map((item) => (
                  <option key={item.id} value={item.id}>
                    {formatTime(item.created_at)} · {RUN_STATUS_LABELS[item.status]} ·{" "}
                    {item.mode === "auto_loop" ? "自动循环" : "手动"}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button type="button" onClick={() => void runs.reload()} disabled={runs.loading}>
            刷新运行记录
          </button>
        </div>
      </div>
      <p className="muted small">
        节点状态、输入输出、资源、耗时和失败原因只来自这次运行的真实记录。未执行的节点显示为「未执行」，
        不会用动画或成功色伪装运行结果。
      </p>
      {runs.loading && <Loading />}
      {detail.loading && activeRun && <Loading label="正在读取运行记录…" />}
      {runs.error && <ErrorNotice error={runs.error} onRetry={runs.reload} />}
      {runs.data?.items.length === 0 && (
        <div className="empty" data-testid="twin-empty">
          这个版本还没有运行记录。先保存流程并点击「编译并运行」。
        </div>
      )}
      {error && <ErrorNotice error={error} onRetry={() => void retry()} />}
      {run && (
        <div className="stack">
          <div className="row-between">
            <div className="row">
              <RunBadge run={run} />
              <span className="muted small">
                流程 v{run.flow_version.version} · 第 {run.attempt} / {run.max_attempts} 次 ·
                预算 {run.budget_seconds} 秒 · {run.mode === "auto_loop" ? "自动循环" : "手动提交"}
              </span>
            </div>
            {detail.loading && <span className="muted small">正在读取运行记录…</span>}
          </div>
          {run.runner.status === "unavailable" && (
            <div className="notice warn" data-testid="twin-runner-unavailable">
              <strong>执行器不可用</strong>
              <span>
                {run.runner.code}：任务已编译为 Runner job，但没有提交执行。节点保持真实记录状态。
              </span>
            </div>
          )}
          {run.failure_reason && (
            <p className="small" data-testid="twin-failure-reason">
              运行说明：{run.failure_reason}
            </p>
          )}
          {Object.keys(run.loop).length > 0 && (
            <p className="muted small" data-testid="twin-loop">
              自动循环：{String(run.loop.stop_reason ?? "")}，尝试{" "}
              {Array.isArray(run.loop.attempts) ? run.loop.attempts.length : 0} 次，上限{" "}
              {String(run.loop.requested_attempts ?? run.max_attempts)} 次。
            </p>
          )}
          {detail.error && <ErrorNotice error={detail.error} onRetry={detail.reload} />}
          <div className="flow-twin-canvas" aria-label="实验运行节点图">
            <ReactFlow
              nodes={nodes}
              edges={view.edges}
              nodeTypes={FLOW_NODE_TYPES}
              forceColorMode="dark"
              nodesDraggable={false}
              nodesConnectable={false}
              edgesReconnectable={false}
              elementsSelectable
              onNodeClick={(_, clicked) => setSelectedNode(clicked.id)}
              onPaneClick={() => setSelectedNode(null)}
              onlyRenderVisibleElements
              fitView
              minZoom={0.25}
              fitViewOptions={{ maxZoom: 1, padding: 0.18 }}
            >
              <Background color="#27314a" />
              <Controls showInteractive={false} />
            </ReactFlow>
          </div>
          {node ? (
            <NodeDetail node={node} canWrite={canWrite} busy={busy} onRetry={() => void retry()} />
          ) : (
            <p className="muted small">点击节点查看输入、输出、资源、耗时、失败原因与证据记录。</p>
          )}
        </div>
      )}
    </section>
  );
}
