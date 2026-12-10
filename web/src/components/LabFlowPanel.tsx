"use client";

import {
  Background,
  Controls,
  MarkerType,
  ReactFlow,
  ReactFlowProvider,
  addEdge,
  useReactFlow,
  type Connection,
  type Edge,
  type EdgeChangeset,
  type Node,
  type NodeChangeset,
} from "@xyflow/react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { ExperimentTwin } from "@/components/ExperimentTwin";
import { FLOW_NODE_TYPES, type GraphNodeData } from "@/components/FlowGraphNode";
import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import {
  DATA_TYPE_LABELS,
  FLOW_NODE_TYPES as NODE_KINDS,
  FLOW_TEMPLATES,
  TYPE_ORDER,
  describeIssues,
  newNode,
  validateDraft,
} from "@/lib/labFlow";
import type {
  FlowEdgeSpec,
  FlowIssue,
  FlowNodeSpec,
  FlowNodeType,
  FlowRunDetail,
  FlowVersionDetail,
  FlowVersionSummary,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const DRAG_TYPE = "application/x-researchos-flow-node";

function rfNodes(specs: FlowNodeSpec[]): Node[] {
  return specs.map((spec) => ({
    id: spec.node_key,
    type: "flow",
    position: spec.position,
    data: { spec } satisfies GraphNodeData,
    className: "flow-edit-node",
  }));
}

function rfEdges(specs: FlowEdgeSpec[]): Edge[] {
  return specs.map((edge) => ({
    id: `${edge.source_node_key}:${edge.source_port}->${edge.target_node_key}:${edge.target_port}`,
    source: edge.source_node_key,
    target: edge.target_node_key,
    sourceHandle: edge.source_port,
    targetHandle: edge.target_port,
    markerEnd: { type: MarkerType.ArrowClosed },
  }));
}

function specOf(node: Node): FlowNodeSpec {
  const data = node.data as unknown as GraphNodeData;
  return {
    ...data.spec,
    position: { x: node.position.x, y: node.position.y },
  };
}

function edgeSpecOf(edge: Edge): FlowEdgeSpec {
  return {
    source_node_key: edge.source,
    source_port: edge.sourceHandle ?? "",
    target_node_key: edge.target,
    target_port: edge.targetHandle ?? "",
  };
}

function portType(ports: { name: string; data_type: string }[], name: string | null): string | null {
  if (!name) return null;
  return ports.find((port) => port.name === name)?.data_type ?? null;
}

function FlowEditorInner({
  projectId,
  version,
  versions,
  selectedVersionId,
  canWrite,
  onSelectVersion,
  onSaved,
  onRun,
  running,
  runError,
  hasMore,
  loadingMore,
  onLoadMore,
}: {
  projectId: string;
  version: FlowVersionDetail | null;
  versions: FlowVersionSummary[];
  selectedVersionId: string | null;
  canWrite: boolean;
  onSelectVersion: (id: string) => void;
  onSaved: (saved: FlowVersionDetail) => Promise<void>;
  onRun: (mode: "manual" | "auto_loop") => Promise<void>;
  running: "manual" | "auto_loop" | null;
  runError: ApiFailure | null;
  hasMore: boolean;
  loadingMore: boolean;
  onLoadMore: () => void;
}) {
  const { screenToFlowPosition } = useReactFlow();
  const [nodes, setNodes] = useState<Node[]>(() => rfNodes(version?.nodes ?? []));
  const [edges, setEdges] = useState<Edge[]>(() => rfEdges(version?.edges ?? []));
  const [title, setTitle] = useState(version?.title ?? "实验流程");
  const [selected, setSelected] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [serverIssues, setServerIssues] = useState<FlowIssue[] | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [sourceKey, setSourceKey] = useState("");
  const [sourcePort, setSourcePort] = useState("");
  const [targetKey, setTargetKey] = useState("");
  const [targetPort, setTargetPort] = useState("");

  const specs = useMemo(() => nodes.map(specOf), [nodes]);
  const edgeSpecs = useMemo(() => edges.map(edgeSpecOf), [edges]);
  const localIssues = useMemo(() => validateDraft(specs, edgeSpecs), [specs, edgeSpecs]);
  const issues = serverIssues ?? localIssues;
  const selectedSpec = specs.find((spec) => spec.node_key === selected) ?? null;
  const sourceSpec = specs.find((spec) => spec.node_key === sourceKey) ?? null;
  const targetSpec = specs.find((spec) => spec.node_key === targetKey) ?? null;

  const addNode = useCallback(
    (kind: FlowNodeType, position: { x: number; y: number }) => {
      if (!canWrite) return;
      const spec = newNode(kind, specs, position);
      setNodes((current) => [
        ...current,
        {
          id: spec.node_key,
          type: "flow",
          position: spec.position,
          data: { spec } satisfies GraphNodeData,
          className: "flow-edit-node",
        },
      ]);
      setSelected(spec.node_key);
      setDirty(true);
      setFeedback(null);
    },
    [canWrite, specs],
  );

  function onDrop(event: React.DragEvent<HTMLDivElement>) {
    if (!canWrite) return;
    const kind = event.dataTransfer.getData(DRAG_TYPE) as FlowNodeType;
    if (!NODE_KINDS.includes(kind)) return;
    event.preventDefault();
    addNode(kind, screenToFlowPosition({ x: event.clientX, y: event.clientY }));
  }

  function onNodesChange(changes: NodeChangeset<Node>) {
    const removed = new Set(changes.getByType("remove").map((change) => change.id));
    setNodes((current) => changes.applyTo(current));
    if (removed.size > 0) {
      setEdges((current) =>
        current.filter((edge) => !removed.has(edge.source) && !removed.has(edge.target)),
      );
      setDirty(true);
    }
    if (
      changes
        .toArray()
        .some((change) => change.type !== "select" && change.type !== "dimensions")
    ) {
      setDirty(true);
    }
  }

  function onEdgesChange(changes: EdgeChangeset<Edge>) {
    setEdges((current) => changes.applyTo(current));
    if (changes.getByType("remove").length > 0) setDirty(true);
  }

  function tryConnect(
    source: string | null,
    sourceHandle: string | null,
    target: string | null,
    targetHandle: string | null,
  ): string | null {
    if (!source || !target || !sourceHandle || !targetHandle) {
      return "请从输出端口拖到另一个节点的输入端口";
    }
    if (source === target) return "节点不能连接到自己";
    const from = specs.find((spec) => spec.node_key === source);
    const to = specs.find((spec) => spec.node_key === target);
    if (!from || !to) return "连线两端的节点必须存在";
    const fromType = portType(from.output_ports, sourceHandle);
    const toType = portType(to.input_ports, targetHandle);
    if (fromType === null) return "输出端口不存在";
    if (toType === null) return "输入端口不存在";
    if (fromType !== toType) {
      return `端口类型不匹配：${DATA_TYPE_LABELS[fromType] ?? fromType} 不能接入 ${DATA_TYPE_LABELS[toType] ?? toType}`;
    }
    if (edgeSpecs.some(
      (edge) =>
        edge.source_node_key === source &&
        edge.source_port === sourceHandle &&
        edge.target_node_key === target &&
        edge.target_port === targetHandle,
    )) {
      return "这条连线已经存在";
    }
    if (edges.some((edge) => edge.target === target && edge.targetHandle === targetHandle)) {
      return "这个输入端口已经有连线，请先移除旧连线";
    }
    setEdges((current) =>
      addEdge(
        {
          id: `${source}:${sourceHandle}->${target}:${targetHandle}`,
          source,
          target,
          sourceHandle,
          targetHandle,
          markerEnd: { type: MarkerType.ArrowClosed },
        },
        current,
      ),
    );
    setDirty(true);
    setServerIssues(null);
    return null;
  }

  function onConnect(connection: Connection) {
    if (!canWrite) return;
    const message = tryConnect(
      connection.source,
      connection.sourceHandle,
      connection.target,
      connection.targetHandle,
    );
    setFeedback(message);
  }

  function connectFromForm(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const message = tryConnect(sourceKey, sourcePort, targetKey, targetPort);
    setFeedback(message);
  }

  function updateSelected(update: (spec: FlowNodeSpec) => FlowNodeSpec) {
    if (!selected || !canWrite) return;
    setNodes((current) =>
      current.map((node) => {
        if (node.id !== selected) return node;
        const data = node.data as unknown as GraphNodeData;
        return { ...node, data: { ...data, spec: update(data.spec) } };
      }),
    );
    setDirty(true);
    setServerIssues(null);
  }

  function updateParam(key: string, raw: string, kind: "text" | "number") {
    updateSelected((spec) => ({
      ...spec,
      params: {
        ...spec.params,
        [key]: kind === "number" ? (raw === "" ? "" : Number(raw)) : raw,
      },
    }));
  }

  function removeSelected() {
    if (!selected) return;
    setNodes((current) => current.filter((node) => node.id !== selected));
    setEdges((current) =>
      current.filter((edge) => edge.source !== selected && edge.target !== selected),
    );
    setSelected(null);
    setDirty(true);
  }

  function removeEdge(edge: FlowEdgeSpec) {
    setEdges((current) =>
      current.filter(
        (item) =>
          !(
            item.source === edge.source_node_key &&
            item.sourceHandle === edge.source_port &&
            item.target === edge.target_node_key &&
            item.targetHandle === edge.target_port
          ),
      ),
    );
    setDirty(true);
  }

  function nextPosition(): { x: number; y: number } {
    const column = nodes.length % 4;
    const row = Math.floor(nodes.length / 4);
    return { x: column * 250, y: row * 150 };
  }

  async function save() {
    if (!canWrite) return;
    setSaving(true);
    setError(null);
    setServerIssues(null);
    try {
      const saved = await sendJson<FlowVersionDetail>(
        `/projects/${projectId}/lab/flows`,
        "POST",
        {
          title: title.trim(),
          expected_version: version?.version ?? 0,
          nodes: specs.map(({ node_key, node_type, label, params, position }) => ({
            node_key,
            node_type,
            label,
            params,
            position,
          })),
          edges: edgeSpecs,
        },
      );
      setDirty(false);
      await onSaved(saved);
    } catch (failure) {
      const apiFailure = failure as ApiFailure;
      const detail = apiFailure.details?.errors;
      setServerIssues(Array.isArray(detail) ? (detail as FlowIssue[]) : null);
      setError(apiFailure);
    } finally {
      setSaving(false);
    }
  }

  const archivedHint = !canWrite ? "只读：viewer 或已归档项目不能修改流程。" : null;
  const runBlocked = dirty || issues.length > 0 || !version;

  return (
    <section className="panel flow-editor" role="region" aria-label="实验流程 DAG" data-testid="lab-flow">
      <div className="row-between">
        <h2>实验流程 DAG</h2>
        <span className="muted small">
          {nodes.length} 个节点 · {edges.length} 条连线 · React Flow
        </span>
      </div>
      <p className="muted small">
        拖动左侧节点到画布，或点击添加；从输出端口拖到输入端口连线。保存会生成不可变版本，
        运行只读取该版本编译出的真实记录，不会执行任意命令。{archivedHint}
      </p>

      <div className="flow-editor-grid">
        <aside className="flow-palette" aria-label="节点面板">
          <h3>节点面板</h3>
          <p className="muted small">拖到画布，或点击添加。</p>
          {TYPE_ORDER.map((kind) => (
            <button
              key={kind}
              type="button"
              className="flow-palette-button"
              draggable={canWrite}
              disabled={!canWrite}
              aria-label={`添加${FLOW_TEMPLATES[kind].label}节点`}
              title={FLOW_TEMPLATES[kind].description}
              onDragStart={(event) => {
                event.dataTransfer.setData(DRAG_TYPE, kind);
                event.dataTransfer.effectAllowed = "move";
              }}
              onClick={() => addNode(kind, nextPosition())}
            >
              <strong>{FLOW_TEMPLATES[kind].label}</strong>
              <span>
                {FLOW_TEMPLATES[kind].inputs.length
                  ? `${FLOW_TEMPLATES[kind].inputs.map(([name]) => name).join("+")} → `
                  : ""}
                {FLOW_TEMPLATES[kind].outputs.map(([name]) => name).join("+")}
              </span>
            </button>
          ))}

          <h3>版本历史</h3>
          {versions.length === 0 && <span className="muted small">还没有保存的版本。</span>}
          <ul className="list flow-history" aria-label="版本历史">
            {versions.map((item) => (
              <li key={item.id}>
                <button
                  type="button"
                  className={item.id === selectedVersionId ? "flow-version active" : "flow-version"}
                  aria-pressed={item.id === selectedVersionId}
                  aria-label={`查看版本 v${item.version}`}
                  onClick={() => onSelectVersion(item.id)}
                >
                  <strong>v{item.version}</strong>
                  <span>{item.title}</span>
                  <span className="muted small">
                    {item.node_count} 节点 · {item.valid ? "校验通过" : "未通过"}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {hasMore && (
            <button
              type="button"
              data-testid="flow-history-load-more"
              disabled={loadingMore}
              onClick={onLoadMore}
            >
              {loadingMore ? "加载中…" : "加载更早版本"}
            </button>
          )}
        </aside>

        <div
          className="flow-canvas"
          onDrop={onDrop}
          onDragOver={(event) => event.preventDefault()}
        >
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={FLOW_NODE_TYPES}
            forceColorMode="dark"
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            nodesDraggable={canWrite}
            nodesConnectable={canWrite}
            edgesReconnectable={false}
            elementsSelectable
            deleteKeyCode={canWrite ? ["Backspace", "Delete"] : null}
            onNodeClick={(_, node) => setSelected(node.id)}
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

        <aside className="flow-inspector" aria-label="节点参数与连接">
          <h3>节点参数</h3>
          <label>
            编辑节点
            <select
              aria-label="编辑节点"
              value={selected ?? ""}
              onChange={(event) => setSelected(event.target.value || null)}
              disabled={nodes.length === 0}
            >
              <option value="">选择一个节点</option>
              {specs.map((spec) => (
                <option key={spec.node_key} value={spec.node_key}>
                  {FLOW_TEMPLATES[spec.node_type].label} · {spec.label || spec.node_key}
                </option>
              ))}
            </select>
          </label>
          {selectedSpec ? (
            <div className="stack" data-testid="flow-param-form">
              <label>
                节点名称
                <input
                  aria-label="节点名称"
                  value={selectedSpec.label}
                  maxLength={200}
                  disabled={!canWrite}
                  onChange={(event) =>
                    updateSelected((spec) => ({ ...spec, label: event.target.value }))
                  }
                />
              </label>
              {FLOW_TEMPLATES[selectedSpec.node_type].fields.map((field) => (
                <label key={field.key}>
                  {field.label}
                  {field.required ? "（必填）" : "（可选）"}
                  <input
                    aria-label={field.label}
                    type={field.kind === "number" ? "number" : "text"}
                    value={String(selectedSpec.params[field.key] ?? "")}
                    maxLength={field.kind === "number" ? undefined : 500}
                    placeholder={field.placeholder}
                    disabled={!canWrite}
                    onChange={(event) =>
                      updateParam(field.key, event.target.value, field.kind)
                    }
                  />
                </label>
              ))}
              <div className="small muted">
                输入：{selectedSpec.input_ports.map((port) => `${port.name}（${DATA_TYPE_LABELS[port.data_type] ?? port.data_type}）`).join("，") || "无"}
                <br />
                输出：{selectedSpec.output_ports.map((port) => `${port.name}（${DATA_TYPE_LABELS[port.data_type] ?? port.data_type}）`).join("，")}
              </div>
              {canWrite && (
                <button type="button" className="danger" onClick={removeSelected}>
                  删除节点
                </button>
              )}
            </div>
          ) : (
            <p className="muted small">点击画布节点或上面的下拉框来编辑参数。</p>
          )}

          <h3>连接端口</h3>
          <form className="stack" onSubmit={connectFromForm}>
            <label>
              源节点
              <select
                aria-label="源节点"
                value={sourceKey}
                disabled={!canWrite}
                onChange={(event) => {
                  setSourceKey(event.target.value);
                  setSourcePort("");
                }}
              >
                <option value="">选择源节点</option>
                {specs.map((spec) => (
                  <option key={spec.node_key} value={spec.node_key}>
                    {spec.label || spec.node_key}
                  </option>
                ))}
              </select>
            </label>
            <label>
              源端口
              <select
                aria-label="源端口"
                value={sourcePort}
                disabled={!canWrite || !sourceSpec}
                onChange={(event) => setSourcePort(event.target.value)}
              >
                <option value="">选择输出端口</option>
                {sourceSpec?.output_ports.map((port) => (
                  <option key={port.name} value={port.name}>
                    {port.name}（{DATA_TYPE_LABELS[port.data_type] ?? port.data_type}）
                  </option>
                ))}
              </select>
            </label>
            <label>
              目标节点
              <select
                aria-label="目标节点"
                value={targetKey}
                disabled={!canWrite}
                onChange={(event) => {
                  setTargetKey(event.target.value);
                  setTargetPort("");
                }}
              >
                <option value="">选择目标节点</option>
                {specs.map((spec) => (
                  <option key={spec.node_key} value={spec.node_key}>
                    {spec.label || spec.node_key}
                  </option>
                ))}
              </select>
            </label>
            <label>
              目标端口
              <select
                aria-label="目标端口"
                value={targetPort}
                disabled={!canWrite || !targetSpec}
                onChange={(event) => setTargetPort(event.target.value)}
              >
                <option value="">选择输入端口</option>
                {targetSpec?.input_ports.map((port) => (
                  <option key={port.name} value={port.name}>
                    {port.name}（{DATA_TYPE_LABELS[port.data_type] ?? port.data_type}）
                  </option>
                ))}
              </select>
            </label>
            <button type="submit" disabled={!canWrite}>
              连接端口
            </button>
          </form>
          {feedback && (
            <div className="notice error" role="alert" data-testid="flow-connect-feedback">
              {feedback}
            </div>
          )}
          {edgeSpecs.length > 0 && (
            <ul className="list small" aria-label="已连接端口">
              {edgeSpecs.map((edge) => (
                <li className="row-between" key={`${edge.source_node_key}:${edge.source_port}->${edge.target_node_key}:${edge.target_port}`}>
                  <span>
                    {edge.source_node_key}.{edge.source_port} → {edge.target_node_key}.
                    {edge.target_port}
                  </span>
                  {canWrite && (
                    <button
                      type="button"
                      aria-label={`移除连线 ${edge.source_node_key}.${edge.source_port} 到 ${edge.target_node_key}.${edge.target_port}`}
                      onClick={() => removeEdge(edge)}
                    >
                      移除
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </aside>
      </div>

      <div className="flow-save-bar">
        <label>
          版本名称
          <input
            aria-label="版本名称"
            value={title}
            maxLength={200}
            disabled={!canWrite}
            onChange={(event) => {
              setTitle(event.target.value);
              setDirty(true);
            }}
          />
        </label>
        <div className="row">
          <button
            type="button"
            className="primary"
            disabled={!canWrite || saving || title.trim() === ""}
            onClick={() => void save()}
          >
            {saving ? "保存中…" : "保存为新版本"}
          </button>
          <button
            type="button"
            disabled={!canWrite || running !== null || runBlocked}
            onClick={() => void onRun("manual")}
          >
            {running === "manual" ? "正在编译…" : "编译并运行"}
          </button>
          <button
            type="button"
            disabled={!canWrite || running !== null || runBlocked}
            onClick={() => void onRun("auto_loop")}
          >
            {running === "auto_loop" ? "正在循环…" : "有界自动循环"}
          </button>
        </div>
        {runBlocked && (
          <span className="muted small">
            {!version
              ? "先保存一个版本才能运行。"
              : dirty
                ? "草稿有未保存修改，请先保存为新版本。"
                : "结构校验未通过，修复问题后才能运行。"}
          </span>
        )}
      </div>

      {error && <ErrorNotice error={error} onRetry={() => void save()} />}
      {runError && <ErrorNotice error={runError} onRetry={() => void onRun("manual")} />}
      {specs.length === 0 ? (
        <div className="empty">还没有节点。从左侧节点面板拖入数据集、预处理、训练等节点开始。</div>
      ) : issues.length > 0 ? (
        <div className="notice error" role="alert" data-testid="flow-issues">
          <strong>结构校验未通过</strong>
          <span>{describeIssues(issues)}</span>
        </div>
      ) : (
        <div className="notice info" data-testid="flow-valid">
          结构校验通过：端口、数据类型、必填参数与环路检查均无问题。
        </div>
      )}
    </section>
  );
}

function FlowEditor(props: Parameters<typeof FlowEditorInner>[0]) {
  return (
    <ReactFlowProvider>
      <FlowEditorInner {...props} />
    </ReactFlowProvider>
  );
}

export function LabFlowPanel({
  projectId,
  canWrite,
}: {
  projectId: string;
  canWrite: boolean;
}) {
  const PAGE = 50;
  const [historyOffset, setHistoryOffset] = useState(0);
  const [loadedVersions, setLoadedVersions] = useState<FlowVersionSummary[]>([]);
  const [hasMoreVersions, setHasMoreVersions] = useState(false);
  const versions = useResource(
    () =>
      api<FlowVersionSummary[]>(
        `/projects/${projectId}/lab/flows?limit=${PAGE}&offset=${historyOffset}`,
      ),
    `${projectId}:${historyOffset}`,
  );
  useEffect(() => {
    if (!versions.data) return;
    setHasMoreVersions(versions.data.length === PAGE);
    setLoadedVersions((previous) => {
      if (historyOffset === 0) return versions.data!;
      const seen = new Set(previous.map((item) => item.id));
      return [...previous, ...versions.data!.filter((item) => !seen.has(item.id))];
    });
  }, [versions.data, historyOffset]);
  useEffect(() => {
    setHistoryOffset(0);
  }, [projectId]);
  const [selectedVersion, setSelectedVersion] = useState<string | null>(null);
  const activeId = selectedVersion ?? loadedVersions[0]?.id ?? null;
  const detail = useResource<FlowVersionDetail | null>(
    () =>
      activeId
        ? api<FlowVersionDetail>(`/projects/${projectId}/lab/flows/${activeId}`)
        : Promise.resolve(null),
    `${projectId}:${activeId ?? "new"}`,
  );
  const [refresh, setRefresh] = useState(0);
  const [focusRunId, setFocusRunId] = useState<string | null>(null);
  const [running, setRunning] = useState<"manual" | "auto_loop" | null>(null);
  const [runError, setRunError] = useState<ApiFailure | null>(null);

  async function saved(value: FlowVersionDetail) {
    // A new version belongs to the newest page; go back there so it is visible.
    if (historyOffset === 0) await versions.reload();
    else setHistoryOffset(0);
    setSelectedVersion(value.id);
    setRefresh((current) => current + 1);
  }

  async function run(mode: "manual" | "auto_loop") {
    if (!detail.data) return;
    setRunning(mode);
    setRunError(null);
    try {
      const path =
        mode === "manual"
          ? `/projects/${projectId}/lab/flows/${detail.data.id}/compile`
          : `/projects/${projectId}/lab/flows/${detail.data.id}/auto-loop`;
      const result = await sendJson<FlowRunDetail>(path, "POST", {
        max_attempts: 3,
        budget_seconds: 3600,
      });
      setFocusRunId(result.id);
      setRefresh((current) => current + 1);
    } catch (failure) {
      setRunError(failure as ApiFailure);
    } finally {
      setRunning(null);
    }
  }

  return (
    <div className="stack">
      {versions.loading && <Loading />}
      {versions.error && <ErrorNotice error={versions.error} onRetry={versions.reload} />}
      {!versions.loading && !versions.error && (
        <>
          {detail.loading && activeId ? (
            <Loading label="正在读取流程版本…" />
          ) : (
            <FlowEditor
              key={detail.data?.id ?? "new-flow"}
              projectId={projectId}
              version={detail.data}
              versions={loadedVersions}
              selectedVersionId={activeId}
              canWrite={canWrite}
              onSelectVersion={setSelectedVersion}
              onSaved={saved}
              onRun={run}
              running={running}
              runError={runError}
              hasMore={hasMoreVersions}
              loadingMore={versions.loading}
              onLoadMore={() => setHistoryOffset(loadedVersions.length)}
            />
          )}
          {detail.error && <ErrorNotice error={detail.error} onRetry={detail.reload} />}
          <ExperimentTwin
            projectId={projectId}
            version={detail.data}
            canWrite={canWrite}
            refresh={refresh}
            focusRunId={focusRunId}
          />
        </>
      )}
    </div>
  );
}
