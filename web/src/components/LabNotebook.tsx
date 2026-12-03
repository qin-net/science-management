"use client";

import { type FormEvent, useEffect, useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, describeCode, sendJson } from "@/lib/api";
import type {
  GpuAllocation,
  GpuAllocationStatus,
  GpuResource,
  NotebookCell,
  NotebookCellType,
  NotebookDetail,
  NotebookExecution,
  NotebookExecutionStatus,
  NotebookSummary,
  NotebookVersionDetail,
  NotebookVersionSummary,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

type DraftCell = { key: string; type: NotebookCellType; content: string };

const EXECUTION_LABELS: Record<NotebookExecutionStatus, string> = {
  unavailable: "未执行",
  running: "运行中",
  succeeded: "运行成功",
  failed: "运行失败",
};
const EXECUTION_BADGE: Record<NotebookExecutionStatus, string> = {
  unavailable: "queued",
  running: "running",
  succeeded: "succeeded",
  failed: "failed",
};
const ALLOCATION_LABELS: Record<GpuAllocationStatus, string> = {
  queued: "排队中",
  granted: "已分配",
  denied: "已拒绝",
  cancelled: "已取消",
  expired: "已过期",
};
const ALLOCATION_BADGE: Record<GpuAllocationStatus, string> = {
  queued: "queued",
  granted: "succeeded",
  denied: "failed",
  cancelled: "cancelled",
  expired: "cancelled",
};
const REASON_LABELS: Record<string, string> = {
  gpu_resource_disabled: "该 GPU 资源已被禁用",
  gpu_capacity_exceeded: "申请数量超过资源总容量",
};

function newKey(): string {
  return `draft-${crypto.randomUUID()}`;
}

function toDrafts(cells: NotebookCell[]): DraftCell[] {
  return cells.map((cell) => ({ key: cell.id, type: cell.type, content: cell.content }));
}

function sameCells(drafts: DraftCell[], saved: NotebookCell[]): boolean {
  return (
    drafts.length === saved.length &&
    drafts.every(
      (cell, index) =>
        cell.type === saved[index].type && cell.content === saved[index].content,
    )
  );
}

function latestExecutionFor(
  executions: NotebookExecution[],
  cellId: string,
): NotebookExecution | undefined {
  return executions.find((row) => row.cell_id === cellId);
}

function GpuPanel({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const resources = useResource(
    () => api<GpuResource[]>(`/projects/${projectId}/gpu-resources`),
    projectId,
  );
  const allocations = useResource(
    () => api<GpuAllocation[]>(`/projects/${projectId}/gpu-allocations?limit=20`),
    projectId,
  );
  const [name, setName] = useState("");
  const [model, setModel] = useState("");
  const [memory, setMemory] = useState("80");
  const [total, setTotal] = useState("1");
  const [resourceId, setResourceId] = useState("");
  const [count, setCount] = useState("1");
  const [minutes, setMinutes] = useState("60");
  const [purpose, setPurpose] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  useEffect(() => {
    if (!resourceId && resources.data && resources.data.length > 0) {
      setResourceId(resources.data[0].id);
    }
  }, [resourceId, resources.data]);

  async function refresh() {
    await Promise.all([resources.reload(), allocations.reload()]);
  }

  async function submitResource(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/gpu-resources`, "POST", {
        name: name.trim(),
        gpu_model: model.trim(),
        memory_gb: Number(memory),
        total_count: Number(total),
      });
      setName("");
      setModel("");
      await refresh();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function submitAllocation(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/gpu-allocations`, "POST", {
        resource_id: resourceId,
        gpu_count: Number(count),
        duration_minutes: Number(minutes),
        purpose: purpose.trim(),
      });
      setPurpose("");
      await refresh();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function cancel(allocation: GpuAllocation) {
    setBusy(true);
    setError(null);
    try {
      await sendJson(
        `/projects/${projectId}/gpu-allocations/${allocation.id}/cancel`,
        "POST",
      );
      await refresh();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const list = resources.data ?? [];
  const rows = allocations.data ?? [];

  return (
    <div className="stack" data-testid="gpu-panel">
      <div className="row-between">
        <h3>GPU 资源</h3>
        <span className="muted small">容量、排队和拒绝规则按项目记录</span>
      </div>
      {resources.loading && <Loading label="加载 GPU 资源…" />}
      {resources.error && <ErrorNotice error={resources.error} onRetry={resources.reload} />}
      {!resources.loading && !resources.error && list.length === 0 && (
        <p className="muted" data-testid="gpu-empty">
          还没有登记 GPU 资源。
        </p>
      )}
      {list.map((resource) => (
        <div className="list-item" data-testid="gpu-resource" key={resource.id}>
          <div className="row-between">
            <strong>{resource.name}</strong>
            <span className={`badge ${resource.status === "active" ? "succeeded" : "cancelled"}`}>
              {resource.status === "active" ? "可用" : "已禁用"}
            </span>
          </div>
          <span className="muted small">
            {resource.gpu_model} · {resource.memory_gb} GiB · 共 {resource.total_count} 张
          </span>
          <span className="muted small" data-testid="gpu-capacity">
            可用 {resource.available} 张 · 已分配 {resource.active_grants} 张 · 排队{" "}
            {resource.queued_requests} 个
          </span>
        </div>
      ))}
      {canWrite && (
        <>
          <form className="stack" data-testid="gpu-resource-form" onSubmit={submitResource}>
            <div className="row">
              <label>
                资源名称
                <input
                  value={name}
                  maxLength={100}
                  required
                  onChange={(event) => setName(event.target.value)}
                />
              </label>
              <label>
                GPU 型号
                <input
                  value={model}
                  maxLength={100}
                  required
                  onChange={(event) => setModel(event.target.value)}
                />
              </label>
              <label>
                显存（GiB）
                <input
                  type="number"
                  min={1}
                  max={1024}
                  value={memory}
                  required
                  onChange={(event) => setMemory(event.target.value)}
                />
              </label>
              <label>
                总卡数
                <input
                  type="number"
                  min={1}
                  max={64}
                  value={total}
                  required
                  onChange={(event) => setTotal(event.target.value)}
                />
              </label>
              <button type="submit" disabled={busy} data-testid="gpu-resource-create">
                登记 GPU 资源
              </button>
            </div>
          </form>
          <form className="stack" data-testid="gpu-allocation-form" onSubmit={submitAllocation}>
            <div className="row">
              <label>
                选择资源
                <select
                  value={resourceId}
                  required
                  onChange={(event) => setResourceId(event.target.value)}
                >
                  <option value="">请选择</option>
                  {list.map((resource) => (
                    <option value={resource.id} key={resource.id}>
                      {resource.name}（可用 {resource.available} 张）
                    </option>
                  ))}
                </select>
              </label>
              <label>
                申请卡数
                <input
                  type="number"
                  min={1}
                  max={64}
                  value={count}
                  required
                  onChange={(event) => setCount(event.target.value)}
                />
              </label>
              <label>
                时长（分钟）
                <input
                  type="number"
                  min={1}
                  max={1440}
                  value={minutes}
                  required
                  onChange={(event) => setMinutes(event.target.value)}
                />
              </label>
              <label>
                用途
                <input
                  value={purpose}
                  maxLength={200}
                  onChange={(event) => setPurpose(event.target.value)}
                />
              </label>
              <button
                type="submit"
                disabled={busy || !resourceId}
                data-testid="gpu-allocation-create"
              >
                申请 GPU
              </button>
            </div>
          </form>
        </>
      )}
      {error && <ErrorNotice error={error} />}
      {allocations.loading && <Loading label="加载 GPU 分配…" />}
      {allocations.error && (
        <ErrorNotice error={allocations.error} onRetry={allocations.reload} />
      )}
      {!allocations.loading && rows.length === 0 && (
        <p className="muted" data-testid="gpu-allocation-empty">
          还没有 GPU 分配请求。
        </p>
      )}
      {rows.length > 0 && (
        <ul className="plain-list">
          {rows.map((row) => (
            <li className="list-item" data-testid="gpu-allocation" key={row.id}>
              <div className="row-between">
                <strong>
                  {row.resource_name} · {row.gpu_count} 张 · {row.duration_minutes} 分钟
                </strong>
                <span
                  className={`badge ${ALLOCATION_BADGE[row.status]}`}
                  data-testid="gpu-allocation-status"
                  data-status={row.status}
                >
                  {ALLOCATION_LABELS[row.status]}
                </span>
              </div>
              {row.purpose && <span className="muted small">{row.purpose}</span>}
              {row.reason && (
                <span className="muted small" data-testid="gpu-allocation-reason">
                  {REASON_LABELS[row.reason] ?? row.reason}
                </span>
              )}
              {row.expires_at && (
                <span className="muted small">
                  到期 {formatTime(row.expires_at)}
                </span>
              )}
              {canWrite && (row.status === "queued" || row.status === "granted") && (
                <button disabled={busy} onClick={() => void cancel(row)}>
                  取消分配
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function LabNotebook({
  projectId,
  canWrite,
}: {
  projectId: string;
  canWrite: boolean;
}) {
  const notebooks = useResource(
    () => api<NotebookSummary[]>(`/projects/${projectId}/notebooks`),
    projectId,
  );
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [notebook, setNotebook] = useState<NotebookDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [cells, setCells] = useState<DraftCell[]>([]);
  const [versions, setVersions] = useState<NotebookVersionSummary[]>([]);
  const [versionView, setVersionView] = useState<NotebookVersionDetail | null>(null);
  const [executions, setExecutions] = useState<NotebookExecution[]>([]);
  const [latest, setLatest] = useState<NotebookExecution | null>(null);
  const [busy, setBusy] = useState(false);
  const [createName, setCreateName] = useState("");
  const [createCode, setCreateCode] = useState("");

  useEffect(() => {
    if (!selectedId && notebooks.data && notebooks.data.length > 0) {
      setSelectedId(notebooks.data[0].id);
    }
  }, [notebooks.data, selectedId]);

  useEffect(() => {
    if (!selectedId) {
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    setVersionView(null);
    setLatest(null);
    Promise.all([
      api<NotebookDetail>(`/projects/${projectId}/notebooks/${selectedId}`),
      api<NotebookVersionSummary[]>(
        `/projects/${projectId}/notebooks/${selectedId}/versions?limit=20`,
      ),
      api<NotebookExecution[]>(
        `/projects/${projectId}/notebooks/${selectedId}/executions?limit=20`,
      ),
    ])
      .then(([detail, versionRows, executionRows]) => {
        if (cancelled) return;
        setNotebook(detail);
        setName(detail.name);
        setDescription(detail.description);
        setCells(toDrafts(detail.cells));
        setVersions(versionRows);
        setExecutions(executionRows);
      })
      .catch((failure) => {
        if (!cancelled) setError(failure as ApiFailure);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, selectedId]);

  const dirty =
    notebook !== null &&
    (name !== notebook.name ||
      description !== notebook.description ||
      !sameCells(cells, notebook.cells));

  async function createNotebook(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const detail = await sendJson<NotebookDetail>(
        `/projects/${projectId}/notebooks`,
        "POST",
        {
          name: createName.trim(),
          description: "",
          cells: createCode
            ? [{ type: "code", content: createCode }]
            : [{ type: "code", content: "" }],
        },
      );
      setCreateName("");
      setCreateCode("");
      setNotebook(detail);
      setName(detail.name);
      setDescription(detail.description);
      setCells(toDrafts(detail.cells));
      setSelectedId(detail.id);
      await notebooks.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function saveNotebook() {
    if (!notebook) return;
    setBusy(true);
    setError(null);
    try {
      const detail = await sendJson<NotebookDetail>(
        `/projects/${projectId}/notebooks/${notebook.id}`,
        "PUT",
        {
          expected_version: notebook.current_version,
          name: name.trim(),
          description,
          cells: cells.map((cell) => ({ type: cell.type, content: cell.content })),
        },
      );
      setNotebook(detail);
      setName(detail.name);
      setCells(toDrafts(detail.cells));
      setVersionView(null);
      const [versionRows] = await Promise.all([
        api<NotebookVersionSummary[]>(
          `/projects/${projectId}/notebooks/${detail.id}/versions?limit=20`,
        ),
        notebooks.reload(),
      ]);
      setVersions(versionRows);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function runCell(cell: DraftCell) {
    if (!notebook || cell.type !== "code") return;
    const saved = notebook.cells.find((item) => item.id === cell.key);
    if (!saved || dirty) return;
    setBusy(true);
    setError(null);
    try {
      const row = await sendJson<NotebookExecution>(
        `/projects/${projectId}/notebooks/${notebook.id}/executions`,
        "POST",
        { version_id: notebook.version_id, cell_id: saved.id },
      );
      setLatest(row);
      setExecutions((current) => [row, ...current]);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function refreshExecution(row: NotebookExecution) {
    setBusy(true);
    setError(null);
    try {
      const updated = await api<NotebookExecution>(
        `/projects/${projectId}/notebooks/${notebook?.id}/executions/${row.id}`,
      );
      setLatest(updated);
      setExecutions((current) =>
        current.map((item) => (item.id === updated.id ? updated : item)),
      );
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function viewVersion(versionNo: number) {
    if (!notebook) return;
    setError(null);
    try {
      setVersionView(
        await api<NotebookVersionDetail>(
          `/projects/${projectId}/notebooks/${notebook.id}/versions/${versionNo}`,
        ),
      );
    } catch (failure) {
      setError(failure as ApiFailure);
    }
  }

  function changeCell(index: number, content: string) {
    setCells((current) =>
      current.map((cell, at) => (at === index ? { ...cell, content } : cell)),
    );
  }

  function moveCell(index: number, delta: number) {
    setCells((current) => {
      const target = index + delta;
      if (target < 0 || target >= current.length) return current;
      const copy = [...current];
      [copy[index], copy[target]] = [copy[target], copy[index]];
      return copy;
    });
  }

  function addCell(type: NotebookCellType) {
    setCells((current) => [...current, { key: newKey(), type, content: "" }]);
  }

  return (
    <section className="panel" aria-label="Notebook 与运行环境" data-testid="lab-notebook">
      <div className="row-between">
        <h2>Notebook 与运行环境</h2>
        <span className="muted small">
          JupyterHub/容器 Runner 由外部提供；未配置时不执行代码
        </span>
      </div>
      <div className="grid-2">
        <div className="stack">
          {notebooks.loading && <Loading label="加载 Notebook…" />}
          {notebooks.error && (
            <ErrorNotice error={notebooks.error} onRetry={notebooks.reload} />
          )}
          {!notebooks.loading && !notebooks.error && (notebooks.data ?? []).length === 0 && (
            <p className="muted" data-testid="notebook-empty">
              还没有 Notebook，创建第一个。
            </p>
          )}
          {(notebooks.data ?? []).length > 0 && (
            <div className="row" aria-label="Notebook 列表">
              {(notebooks.data ?? []).map((item) => (
                <button
                  key={item.id}
                  className={item.id === selectedId ? "active" : ""}
                  onClick={() => setSelectedId(item.id)}
                >
                  {item.name} · v{item.current_version}
                </button>
              ))}
            </div>
          )}
          {canWrite && (
            <form className="row" data-testid="notebook-create-form" onSubmit={createNotebook}>
              <label>
                Notebook 名称
                <input
                  value={createName}
                  maxLength={200}
                  required
                  onChange={(event) => setCreateName(event.target.value)}
                />
              </label>
              <label>
                初始代码
                <textarea
                  value={createCode}
                  rows={2}
                  className="mono"
                  onChange={(event) => setCreateCode(event.target.value)}
                />
              </label>
              <button type="submit" disabled={busy} data-testid="notebook-create">
                创建 Notebook
              </button>
            </form>
          )}
          {error && <ErrorNotice error={error} />}
          {loading && <Loading label="加载 Notebook 内容…" />}
          {!loading && notebook && (
            <div className="stack" data-testid="notebook-current">
              <div className="row-between">
                <h3>{notebook.name}</h3>
                <span className="badge">v{notebook.current_version}</span>
              </div>
              <label>
                Notebook 名称
                <input
                  value={name}
                  maxLength={200}
                  disabled={!canWrite}
                  onChange={(event) => setName(event.target.value)}
                />
              </label>
              <label>
                描述
                <textarea
                  value={description}
                  maxLength={2000}
                  rows={2}
                  disabled={!canWrite}
                  onChange={(event) => setDescription(event.target.value)}
                />
              </label>
              <div className="stack" data-testid="notebook-cells">
                {cells.map((cell, index) => {
                  const execution = notebook.cells[index]?.id
                    ? latestExecutionFor(executions, notebook.cells[index].id)
                    : undefined;
                  return (
                    <div className="panel" data-testid={`notebook-cell-${index}`} key={cell.key}>
                      <div className="row-between">
                        <strong>{cell.type === "code" ? `代码 ${index + 1}` : `Markdown ${index + 1}`}</strong>
                        <div className="row">
                          {canWrite && cell.type === "code" && (
                            <button
                              type="button"
                              disabled={busy || dirty}
                              title={dirty ? "请先保存当前修改" : undefined}
                              data-testid={`notebook-run-${index}`}
                              onClick={() => void runCell(cell)}
                            >
                              运行单元格 {index + 1}
                            </button>
                          )}
                          {canWrite && (
                            <>
                              <button
                                type="button"
                                disabled={index === 0}
                                onClick={() => moveCell(index, -1)}
                              >
                                上移
                              </button>
                              <button
                                type="button"
                                disabled={index === cells.length - 1}
                                onClick={() => moveCell(index, 1)}
                              >
                                下移
                              </button>
                              <button
                                type="button"
                                className="danger"
                                onClick={() =>
                                  setCells((current) =>
                                    current.filter((_, at) => at !== index),
                                  )
                                }
                              >
                                删除
                              </button>
                            </>
                          )}
                        </div>
                      </div>
                      <textarea
                        className="mono"
                        rows={cell.type === "code" ? 5 : 3}
                        value={cell.content}
                        disabled={!canWrite}
                        aria-label={`单元格 ${index + 1} ${cell.type === "code" ? "代码" : "Markdown"}`}
                        data-testid={`notebook-cell-content-${index}`}
                        onChange={(event) => changeCell(index, event.target.value)}
                      />
                      {execution && (
                        <span className={`badge ${EXECUTION_BADGE[execution.status]}`}>
                          {EXECUTION_LABELS[execution.status]}
                        </span>
                      )}
                    </div>
                  );
                })}
              </div>
              {canWrite && (
                <div className="row">
                  <button type="button" onClick={() => addCell("code")}>
                    添加代码单元格
                  </button>
                  <button type="button" onClick={() => addCell("markdown")}>
                    添加 Markdown 单元格
                  </button>
                  <button
                    type="button"
                    disabled={!dirty || busy}
                    data-testid="notebook-save"
                    onClick={() => void saveNotebook()}
                  >
                    保存新版本
                  </button>
                  {dirty && <span className="muted small">有未保存的修改；保存后才能运行</span>}
                </div>
              )}
              {latest && (
                <div
                  className={`notice ${latest.status === "failed" ? "error" : latest.status === "unavailable" ? "warn" : "info"}`}
                  data-testid="notebook-execution-status"
                  data-status={latest.status}
                  role="status"
                >
                  <strong>{EXECUTION_LABELS[latest.status]}</strong>
                  <span data-testid="notebook-execution-message">
                    {latest.status === "unavailable"
                      ? describeCode(latest.error_code, latest.error_message)
                      : latest.status === "failed"
                        ? describeCode(latest.error_code, latest.error_message)
                        : latest.output ?? "Runner 未返回文本输出"}
                  </span>
                  {latest.runner_job_id && (
                    <span className="mono muted">job: {latest.runner_job_id}</span>
                  )}
                  {latest.status === "running" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void refreshExecution(latest)}
                    >
                      刷新执行状态
                    </button>
                  )}
                </div>
              )}
              <div className="stack" data-testid="notebook-version-history">
                <h4>版本历史</h4>
                {versions.length === 0 ? (
                  <p className="muted">还没有历史版本。</p>
                ) : (
                  <ul className="plain-list">
                    {versions.map((version) => (
                      <li className="row-between" key={version.version_id}>
                        <span>
                          v{version.version_no} · {formatTime(version.created_at)} ·{" "}
                          {version.cell_count} 个单元格
                        </span>
                        <button
                          type="button"
                          data-testid={`notebook-view-version-${version.version_no}`}
                          onClick={() => void viewVersion(version.version_no)}
                        >
                          查看 v{version.version_no}
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              {versionView && (
                <div
                  className="stack"
                  aria-label="版本快照"
                  data-testid="notebook-version-snapshot"
                >
                  <div className="row-between">
                    <h4>版本 v{versionView.version_no}（只读）</h4>
                    <button type="button" onClick={() => setVersionView(null)}>
                      返回当前版本
                    </button>
                  </div>
                  {versionView.cells.map((cell) => (
                    <pre className="mono" key={cell.id}>
                      {cell.type === "code" ? "代码" : "Markdown"} {cell.index + 1}
                      {"\n"}
                      {cell.content}
                    </pre>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
        <GpuPanel projectId={projectId} canWrite={canWrite} />
      </div>
    </section>
  );
}
