"use client";

import { type ChangeEvent, type FormEvent, useEffect, useRef, useState } from "react";

import { ErrorNotice, Loading, formatBytes, formatTime } from "@/components/ui";
import { type ApiFailure, api, sendJson } from "@/lib/api";
import type {
  PaperAgentImportResult,
  PaperAgentOutput,
  PaperAgentOutputs,
  PaperAgentRun,
  PaperAgentRunPage,
  PaperAgentRunStatus,
  PaperAgentStatus,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const STATUS_LABELS: Record<PaperAgentRunStatus, string> = {
  starting: "正在提交",
  created: "已创建外部工作",
  running: "研究中",
  paused: "已暂停",
  completed: "已完成",
  failed: "失败",
  unavailable: "服务不可用",
};

const ACTIVE_STATUSES: PaperAgentRunStatus[] = ["starting", "created", "running"];

function isActive(status: PaperAgentRunStatus): boolean {
  return ACTIVE_STATUSES.includes(status);
}

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = typeof reader.result === "string" ? reader.result : "";
      const comma = result.indexOf(",");
      resolve(comma >= 0 ? result.slice(comma + 1) : "");
    };
    reader.onerror = () => reject(reader.error ?? new Error("file read failed"));
    reader.readAsDataURL(file);
  });
}

function OutputRows({
  projectId,
  runId,
  outputs,
}: {
  projectId: string;
  runId: string;
  outputs: PaperAgentOutput[];
}) {
  if (outputs.length === 0) return <span className="small muted">尚未导入结果。</span>;
  return (
    <ul className="list">
      {outputs.map((output) => (
        <li key={output.id} className="small">
          <span>
            {output.kind === "paper" ? "生成的论文" : output.path} · {formatBytes(output.size_bytes)}
          </span>
          <span className="muted"> · SHA-256 {output.sha256.slice(0, 12)}…</span>{" "}
          <a
            href={`/api/v1/projects/${projectId}/paperagent/runs/${runId}/outputs/${output.id}/download`}
            target="_blank"
            rel="noopener noreferrer"
          >
            下载
          </a>
        </li>
      ))}
    </ul>
  );
}

export function PaperAgentPanel({
  projectId,
  canWrite,
}: {
  projectId: string;
  canWrite: boolean;
}) {
  const config = useResource(
    () => api<PaperAgentStatus>(`/projects/${projectId}/paperagent/status`),
    `paperagent:status:${projectId}`,
  );
  const runs = useResource(
    () => api<PaperAgentRunPage>(`/projects/${projectId}/paperagent/runs?limit=20`),
    `paperagent:runs:${projectId}`,
    (page) => page.items.some((run) => isActive(run.status)),
  );

  const runsRef = useRef(runs.data);
  runsRef.current = runs.data;

  const fileInput = useRef<HTMLInputElement | null>(null);
  const [question, setQuestion] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selectedRun, setSelectedRun] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, PaperAgentRun>>({});
  const [outputs, setOutputs] = useState<Record<string, PaperAgentOutputs>>({});
  const [outputsLoading, setOutputsLoading] = useState(false);
  const [importing, setImporting] = useState<string | null>(null);

  function rememberDetail(run: PaperAgentRun) {
    setDetails((current) => ({ ...current, [run.id]: run }));
  }

  function runStatus(run: PaperAgentRun): PaperAgentRunStatus {
    return details[run.id]?.status ?? run.status;
  }

  // GET /runs/{id} is the only read that contacts upstream. Poll active runs at a slower
  // cadence than the list so the status badge and the agent reply stay current without
  // hammering the external service.
  useEffect(() => {
    const timer = setInterval(() => {
      const active = (runsRef.current?.items ?? []).filter((run) => isActive(run.status));
      for (const run of active) {
        void api<PaperAgentRun>(`/projects/${projectId}/paperagent/runs/${run.id}`)
          .then(rememberDetail)
          .catch(() => {
            // The list refresh and the explicit error notice already surface failures.
          });
      }
    }, 10_000);
    return () => clearInterval(timer);
  }, [projectId]);

  useEffect(() => {
    if (!selectedRun) return;
    let cancelled = false;
    setOutputsLoading(true);
    void Promise.all([
      api<PaperAgentOutputs>(
        `/projects/${projectId}/paperagent/runs/${selectedRun}/outputs`,
      ),
      api<PaperAgentRun>(`/projects/${projectId}/paperagent/runs/${selectedRun}`),
    ])
      .then(([data, detail]) => {
        if (cancelled) return;
        setOutputs((current) => ({ ...current, [selectedRun]: data }));
        setDetails((current) => ({ ...current, [detail.id]: detail }));
      })
      .catch((failure: unknown) => {
        if (!cancelled) setError(failure as ApiFailure);
      })
      .finally(() => {
        if (!cancelled) setOutputsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, selectedRun]);

  async function refreshOutputs(runId: string) {
    try {
      const data = await api<PaperAgentOutputs>(
        `/projects/${projectId}/paperagent/runs/${runId}/outputs`,
      );
      setOutputs((current) => ({ ...current, [runId]: data }));
    } catch (failure) {
      setError(failure as ApiFailure);
    }
  }

  function choose(event: ChangeEvent<HTMLInputElement>) {
    setFiles(Array.from(event.target.files ?? []));
  }

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const target = question.trim();
    if (!target) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const attachments = await Promise.all(
        files.map(async (file) => ({
          filename: file.name,
          content_base64: await fileToBase64(file),
        })),
      );
      const run = await sendJson<PaperAgentRun>(
        `/projects/${projectId}/paperagent/runs`,
        "POST",
        { question: target, attachments },
      );
      setQuestion("");
      setFiles([]);
      if (fileInput.current) fileInput.current.value = "";
      setNotice(`已提交到 PaperAgent（${STATUS_LABELS[run.status]}）。服务端只显示真实状态。`);
      await runs.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function pauseRun(run: PaperAgentRun) {
    setError(null);
    setNotice(null);
    try {
      await sendJson(`/projects/${projectId}/paperagent/runs/${run.id}/pause`, "POST");
      setNotice("已请求暂停；状态以 PaperAgent 返回为准。");
      await runs.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    }
  }

  async function importRun(run: PaperAgentRun) {
    setImporting(run.id);
    setError(null);
    setNotice(null);
    try {
      const result = await sendJson<PaperAgentImportResult>(
        `/projects/${projectId}/paperagent/runs/${run.id}/import`,
        "POST",
        { include_paper: true },
      );
      setNotice(
        `已导入 ${result.imported.length} 个真实结果${
          result.skipped_existing > 0 ? `，跳过 ${result.skipped_existing} 个已存在文件` : ""
        }。`,
      );
      await refreshOutputs(run.id);
      await runs.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setImporting(null);
    }
  }

  // A not-configured service is hidden rather than shown as a broken feature, but a failed
  // status check must not look like "not deployed": it would silently remove the panel.
  if (config.loading) return null;
  if (config.error) {
    return (
      <section className="panel" data-testid="paperagent-panel-error" aria-label="PaperAgent 状态">
        <h2>PaperAgent 自主研究</h2>
        <ErrorNotice error={config.error} />
        <p className="muted small">无法读取 PaperAgent 状态；这不代表服务未部署。</p>
        <button type="button" onClick={() => void config.reload()}>
          重试
        </button>
      </section>
    );
  }
  if (!config.data?.enabled) return null;

  const runsData = runs.data?.items ?? [];
  const selected = selectedRun ? outputs[selectedRun] : undefined;

  return (
    <section className="panel" id="project-paperagent" aria-labelledby="paperagent-heading">
      <div className="row-between">
        <h2 id="paperagent-heading">PaperAgent 自主研究</h2>
        <span className="small muted">
          固定外部提交 {config.data.upstream_commit.slice(0, 8)} · 仅导入真实返回
        </span>
      </div>
      <p className="small muted">
        提交问题与数据附件后，PaperAgent 在外部服务中自主建模、运行实验并生成论文。
        ResearchOS 只保存外部工作编号、提交版本、状态和实际导入文件的 SHA-256，不伪造论文文本。
      </p>

      {canWrite ? (
        <form className="stack" onSubmit={start}>
          <label>
            <span className="small muted">研究问题</span>
            <textarea
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
              maxLength={20000}
              rows={3}
              disabled={busy}
              placeholder="例如：分析温度与产率的关系，建立模型并写出论文"
              data-testid="paperagent-question"
            />
          </label>
          <label>
            <span className="small muted">数据附件（可选，真实上传到外部工作）</span>
            <input
              ref={fileInput}
              type="file"
              multiple
              onChange={choose}
              disabled={busy}
              data-testid="paperagent-files"
            />
          </label>
          {files.length > 0 && (
            <span className="small muted">
              已选择 {files.length} 个文件：{files.map((file) => file.name).join("、")}
            </span>
          )}
          <div>
            <button
              className="primary"
              disabled={busy || question.trim() === ""}
              data-testid="paperagent-start"
            >
              {busy ? "正在提交…" : "开始自主研究"}
            </button>
          </div>
        </form>
      ) : (
        <p className="small muted">只读成员或已归档项目不能启动新运行。</p>
      )}

      <div aria-live="polite">{notice && <p className="small">{notice}</p>}</div>
      {error && <ErrorNotice error={error} onRetry={() => void runs.reload()} />}

      <div className="row-between">
        <h3>运行记录</h3>
        <button type="button" onClick={() => void runs.reload()}>
          刷新
        </button>
      </div>
      {runs.loading && <Loading />}
      {runs.error && <ErrorNotice error={runs.error} onRetry={runs.reload} />}
      {!runs.loading && runsData.length === 0 && (
        <div className="empty">还没有 PaperAgent 运行。</div>
      )}
      <ul className="list">
        {runsData.map((run) => (
          <li className="list-item" key={run.id} data-testid="paperagent-run">
            <div className="row-between">
              <strong>{run.title}</strong>
              <span className="badge">{STATUS_LABELS[runStatus(run)]}</span>
            </div>
            <span className="small muted">{run.question}</span>
            <span className="small muted">
              外部工作 {run.external_work_id ?? "未创建"} · 更新 {formatTime(run.updated_at)}
              {run.reachable === false ? " · 上游暂不可达" : ""}
            </span>
            {run.attachments.length > 0 && (
              <span className="small muted">
                附件：
                {run.attachments
                  .map((item) => `${item.filename}（${formatBytes(item.size_bytes)}）`)
                  .join("、")}
              </span>
            )}
            {run.error_code && (
              <span className="small" data-testid="paperagent-run-error">
                错误 {run.error_code}
                {run.error_message ? ` · ${run.error_message}` : ""}
              </span>
            )}
            <div className="row">
              <button
                type="button"
                onClick={() => setSelectedRun(selectedRun === run.id ? null : run.id)}
              >
                {selectedRun === run.id ? "收起结果" : "查看结果"}
              </button>
              {canWrite && isActive(runStatus(run)) && (
                <button type="button" onClick={() => void pauseRun(run)}>
                  暂停
                </button>
              )}
              {canWrite && run.external_work_id && (
                <button
                  type="button"
                  disabled={importing === run.id}
                  onClick={() => void importRun(run)}
                  data-testid="paperagent-import"
                >
                  {importing === run.id ? "导入中…" : "导入全部结果"}
                </button>
              )}
            </div>
            {selectedRun === run.id && (
              <div className="stack">
                {details[run.id]?.reply && (
                  <div>
                    <span className="small muted">PaperAgent 最新回复</span>
                    <p className="small" style={{ whiteSpace: "pre-wrap", margin: 0 }}>
                      {details[run.id]?.reply}
                    </p>
                  </div>
                )}
                {outputsLoading && <Loading />}
                {selected && !selected.upstream_available && (
                  <span className="small muted">
                    上游暂不可用（{selected.error_code ?? "unknown"}），只显示已导入结果。
                  </span>
                )}
                {selected && selected.files.length > 0 && (
                  <div>
                    <span className="small muted">PaperAgent 工作区文件</span>
                    <ul className="list">
                      {selected.files.map((file) => (
                        <li key={file.path} className="small">
                          <span>{file.path}</span> · {formatBytes(file.size_bytes)} ·{" "}
                          <span className="muted">
                            {file.imported ? "已导入" : "未导入"}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {selected && (
                  <OutputRows
                    projectId={projectId}
                    runId={run.id}
                    outputs={selected.imported}
                  />
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
      {selectedRun && (
        <button type="button" onClick={() => void refreshOutputs(selectedRun)}>
          刷新所选运行的结果
        </button>
      )}
    </section>
  );
}
