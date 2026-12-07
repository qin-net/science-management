"use client";

import { type FormEvent, useEffect, useState } from "react";

import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { ApiFailure, api, sendJson } from "@/lib/api";
import type {
  AgentEvalCase,
  AgentEvalCompare,
  AgentEvalDataset,
  AgentEvalDatasetDetail,
  AgentEvalDatasetPage,
  AgentEvalReport,
  AgentEvalRevision,
  AgentEvalRun,
  AgentEvalRunPage,
  AgentEvalTaskKind,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const TRACE_STATUS_LABELS: Record<string, string> = {
  sent: "已上传",
  failed: "上传失败",
  configured_not_sent: "已配置但未上传",
  unavailable: "不可用",
};

const TASK_LABELS: Record<AgentEvalTaskKind, string> = {
  retrieval_qa: "文献检索/问答",
  matrix_writing: "矩阵与写作",
  experiment_repro: "实验与复现",
  ppt_meeting: "PPT 与会议",
  agent_flow: "完整 Agent 流程",
};

// Both list endpoints use offset/limit and return has_more (server max limit is 50).
const DATASET_PAGE_SIZE = 20;
const RUN_PAGE_SIZE = 20;

const RUN_STATUS_LABELS: Record<string, string> = {
  running: "进行中",
  completed: "已完成",
  failed: "失败",
  unavailable: "不可用",
};

const VERDICT_LABELS: Record<AgentEvalCompare["verdict"], string> = {
  improved: "有收益：质量未下降，且延迟或费用改善",
  quality_regressed: "质量下降：不计为收益",
  no_quality_gain: "质量未下降，但延迟与费用均未改善",
  inconclusive: "无法判断：没有可比较的质量指标",
};

const CASE_TEMPLATES: Record<AgentEvalTaskKind, string> = {
  retrieval_qa: JSON.stringify(
    [
      {
        case_key: "q1",
        question: "论文报告的主要结果是什么？",
        frozen_sources: [
          { source_id: "s1", text: "The trial achieved a 71 percent success rate." },
        ],
        expected_evidence: [{ source_id: "s1", quote: "71 percent success rate" }],
      },
    ],
    null,
    2,
  ),
  matrix_writing: JSON.stringify(
    [
      {
        case_key: "m1",
        outline: "Results",
        expected_numbers: [{ name: "accuracy", value: 0.71, tolerance: 0.005 }],
        expected_fields: [{ name: "dataset", value: "v2" }],
      },
    ],
    null,
    2,
  ),
  experiment_repro: JSON.stringify(
    [
      {
        case_key: "r1",
        experiment_run_ids: ["需要填入本项目实验运行的 UUID"],
        expected_numbers: [{ name: "accuracy", value: 0.71, tolerance: 0.005 }],
        limits: { max_retries: 1, max_tool_errors: 0, required_artifacts: ["metrics.json"] },
      },
    ],
    null,
    2,
  ),
  ppt_meeting: JSON.stringify(
    [
      {
        case_key: "p1",
        meeting_id: "需要填入本项目组会的 UUID",
        expected_fields: [{ name: "action_items", value: "2" }],
      },
    ],
    null,
    2,
  ),
  agent_flow: JSON.stringify(
    [
      {
        case_key: "a1",
        goal: "固定目标：完成任务并产出结果",
        limits: { max_tool_errors: 0, max_latency_ms: 60000 },
      },
    ],
    null,
    2,
  ),
};

function parseJson<T>(value: string, fallback: T): T {
  const text = value.trim();
  if (!text) return fallback;
  return JSON.parse(text) as T;
}

function asFailure(value: unknown): ApiFailure {
  return value instanceof ApiFailure
    ? value
    : new ApiFailure(0, "unknown", String(value));
}

function numberValue(value: string, fallback = 0): number {
  if (!value.trim()) return fallback;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

export function EvaluationPanel({
  projectId,
  canWrite,
}: {
  projectId: string;
  canWrite: boolean;
}) {
  const [datasetOffset, setDatasetOffset] = useState(0);
  const datasets = useResource(
    () =>
      api<AgentEvalDatasetPage>(
        `/projects/${projectId}/agent-evaluation/datasets?offset=${datasetOffset}&limit=${DATASET_PAGE_SIZE}`,
      ),
    `agent-evaluation:datasets:${projectId}:${datasetOffset}`,
  );
  const [selectedDatasetId, setSelectedDatasetId] = useState<string | null>(null);
  const detail = useResource(
    () =>
      selectedDatasetId
        ? api<AgentEvalDatasetDetail>(
            `/projects/${projectId}/agent-evaluation/datasets/${selectedDatasetId}`,
          )
        : Promise.resolve(null),
    `agent-evaluation:detail:${projectId}:${selectedDatasetId ?? "none"}`,
  );
  const [runOffset, setRunOffset] = useState(0);
  const runs = useResource(
    () => {
      const params = new URLSearchParams({
        offset: String(runOffset),
        limit: String(RUN_PAGE_SIZE),
      });
      if (selectedDatasetId) params.set("dataset_id", selectedDatasetId);
      return api<AgentEvalRunPage>(
        `/projects/${projectId}/agent-evaluation/runs?${params.toString()}`,
      );
    },
    `agent-evaluation:runs:${projectId}:${selectedDatasetId ?? "all"}:${runOffset}`,
  );

  const [name, setName] = useState("");
  const [taskKind, setTaskKind] = useState<AgentEvalTaskKind>("retrieval_qa");
  const [caseJson, setCaseJson] = useState(CASE_TEMPLATES.retrieval_qa);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [modelName, setModelName] = useState("model-a");
  const [promptVersion, setPromptVersion] = useState("prompt-v1");
  const [graphVersion, setGraphVersion] = useState("graph-v1");
  const [toolJson, setToolJson] = useState('{"search": "1.0"}');
  const [steps, setSteps] = useState("context_trim,model_routing");

  const [selectedRun, setSelectedRun] = useState<AgentEvalRun | null>(null);
  const [runCases, setRunCases] = useState<AgentEvalCase[]>([]);
  const [report, setReport] = useState<AgentEvalReport | null>(null);
  const [reportError, setReportError] = useState<ApiFailure | null>(null);

  const [resultCase, setResultCase] = useState("");
  const [observed, setObserved] = useState("");
  const [citationJson, setCitationJson] = useState("[]");
  const [numberJson, setNumberJson] = useState("[]");
  const [fieldJson, setFieldJson] = useState("[]");
  const [artifactText, setArtifactText] = useState("");
  const [completed, setCompleted] = useState(true);
  const [noAnswer, setNoAnswer] = useState(false);
  const [toolCalls, setToolCalls] = useState("0");
  const [toolErrors, setToolErrors] = useState("0");
  const [retries, setRetries] = useState("0");
  const [latency, setLatency] = useState("0");
  const [tokens, setTokens] = useState("0");
  const [cost, setCost] = useState("0");

  const [baselineId, setBaselineId] = useState("");
  const [candidateId, setCandidateId] = useState("");
  const [comparison, setComparison] = useState<AgentEvalCompare | null>(null);
  const [compareError, setCompareError] = useState<ApiFailure | null>(null);

  useEffect(() => {
    setReport(null);
    setRunCases([]);
    setRunOffset(0);
  }, [selectedDatasetId]);

  async function createDataset(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setNotice(null);
    let cases: unknown;
    try {
      cases = parseJson<unknown>(caseJson, []);
    } catch {
      setError(new ApiFailure(0, "invalid_json", "用例 JSON 无法解析，请检查括号和引号"));
      return;
    }
    if (!Array.isArray(cases) || cases.length === 0) {
      setError(new ApiFailure(0, "invalid_json", "请至少提供一个用例"));
      return;
    }
    setBusy(true);
    try {
      const created = await sendJson<AgentEvalDataset>(
        `/projects/${projectId}/agent-evaluation/datasets`,
        "POST",
        { name, task_kind: taskKind, description: "", cases },
      );
      setName("");
      setSelectedDatasetId(created.id);
      setNotice(`已创建数据集「${created.name}」，冻结为修订 v${created.latest_revision}。`);
      if (datasetOffset === 0) {
        await datasets.reload();
      } else {
        setDatasetOffset(0);
      }
    } catch (failure) {
      setError(asFailure(failure));
    } finally {
      setBusy(false);
    }
  }

  async function createRun(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setNotice(null);
    if (!detail.data) return;
    let toolVersions: Record<string, string>;
    try {
      toolVersions = parseJson<Record<string, string>>(toolJson, {});
    } catch {
      setError(new ApiFailure(0, "invalid_json", "工具版本 JSON 无法解析"));
      return;
    }
    setBusy(true);
    try {
      const created = await sendJson<AgentEvalRun>(
        `/projects/${projectId}/agent-evaluation/runs`,
        "POST",
        {
          dataset_revision_id: detail.data.latest.id,
          model_name: modelName,
          prompt_version: promptVersion,
          graph_version: graphVersion,
          tool_versions: toolVersions,
          optimization_steps: steps
            .split(",")
            .map((item) => item.trim())
            .filter(Boolean),
          sample_count: detail.data.latest.case_count,
        },
      );
      setNotice("已创建评测运行；请逐个用例提交显式结果。");
      if (runOffset === 0) {
        await runs.reload();
      } else {
        setRunOffset(0);
      }
      await openRun(created);
    } catch (failure) {
      setError(asFailure(failure));
    } finally {
      setBusy(false);
    }
  }

  async function openRun(summary: { id: string }) {
    setError(null);
    setReport(null);
    setReportError(null);
    try {
      const run = await api<AgentEvalRun>(
        `/projects/${projectId}/agent-evaluation/runs/${summary.id}`,
      );
      setSelectedRun(run);
      setBaselineId((value) => value || run.id);
      setCandidateId((value) => value || run.id);
      const revision = await api<AgentEvalRevision>(
        `/projects/${projectId}/agent-evaluation/datasets/${run.dataset_id}/revisions/${run.dataset_revision_id}`,
      );
      setRunCases(revision.cases);
      setResultCase(revision.cases[0]?.case_key ?? "");
    } catch (failure) {
      setError(asFailure(failure));
    }
  }

  async function submitResult(event: FormEvent) {
    event.preventDefault();
    if (!selectedRun) return;
    setError(null);
    setNotice(null);
    let citations: unknown;
    let numbers: unknown;
    let fields: unknown;
    try {
      citations = parseJson<unknown>(citationJson, []);
      numbers = parseJson<unknown>(numberJson, []);
      fields = parseJson<unknown>(fieldJson, []);
    } catch {
      setError(new ApiFailure(0, "invalid_json", "引用、数值或字段 JSON 无法解析"));
      return;
    }
    setBusy(true);
    try {
      const created = await sendJson<{ created: boolean }>(
        `/projects/${projectId}/agent-evaluation/runs/${selectedRun.id}/results`,
        "POST",
        {
          case_key: resultCase,
          observed_output: observed,
          citations,
          numbers,
          fields,
          artifacts: artifactText
            .split(",")
            .map((item) => item.trim())
            .filter(Boolean),
          no_answer_claimed: noAnswer,
          completed,
          tool_calls: Math.trunc(numberValue(toolCalls)),
          tool_errors: Math.trunc(numberValue(toolErrors)),
          retries: Math.trunc(numberValue(retries)),
          latency_ms: Math.trunc(numberValue(latency)),
          tokens: Math.trunc(numberValue(tokens)),
          cost: numberValue(cost),
        },
      );
      setNotice(created.created ? "结果已显式提交。" : "同一用例的相同结果已存在，未重复写入。");
      await runs.reload();
      await openRun({ id: selectedRun.id });
    } catch (failure) {
      setError(asFailure(failure));
    } finally {
      setBusy(false);
    }
  }

  async function finishRun(status: "completed" | "failed" | "unavailable") {
    if (!selectedRun) return;
    setError(null);
    setBusy(true);
    try {
      await sendJson<AgentEvalRun>(
        `/projects/${projectId}/agent-evaluation/runs/${selectedRun.id}/finish`,
        "POST",
        { status },
      );
      await runs.reload();
      await openRun({ id: selectedRun.id });
    } catch (failure) {
      setError(asFailure(failure));
    } finally {
      setBusy(false);
    }
  }

  async function loadReport(runId: string) {
    setReportError(null);
    try {
      setReport(
        await api<AgentEvalReport>(
          `/projects/${projectId}/agent-evaluation/runs/${runId}/report`,
        ),
      );
    } catch (failure) {
      setReportError(asFailure(failure));
    }
  }

  async function compare(event: FormEvent) {
    event.preventDefault();
    setCompareError(null);
    try {
      setComparison(
        await sendJson<AgentEvalCompare>(
          `/projects/${projectId}/agent-evaluation/compare`,
          "POST",
          { baseline_run_id: baselineId, candidate_run_id: candidateId },
        ),
      );
    } catch (failure) {
      setCompareError(asFailure(failure));
    }
  }

  return (
    <section aria-label="Agent 评测" data-testid="agent-evaluation" className="panel stack">
      <div className="row-between">
        <h2>Agent 执行优化与评测</h2>
        <button type="button" onClick={() => void datasets.reload()} disabled={busy}>
          刷新数据集
        </button>
      </div>
      <p className="muted small">
        数据集版本冻结输入引用与期望证据；运行结果必须由调用方显式提交，服务端只做确定性检查，
        不生成综合质量分，也不伪造完成状态或轨迹导出。
      </p>
      {error && <p className="notice error" data-testid="agent-eval-error">{error.message}</p>}
      {notice && <p className="notice info" data-testid="agent-eval-notice">{notice}</p>}
      {datasets.loading && <Loading />}
      {datasets.error && <ErrorNotice error={datasets.error} onRetry={datasets.reload} />}

      {canWrite && (
        <form onSubmit={createDataset} className="stack" data-testid="agent-eval-dataset-form">
          <h3>新建评测数据集</h3>
          <label>
            数据集名称
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={200}
              required
            />
          </label>
          <label>
            评测任务
            <select
              value={taskKind}
              onChange={(event) => {
                const next = event.target.value as AgentEvalTaskKind;
                setTaskKind(next);
                setCaseJson(CASE_TEMPLATES[next]);
              }}
            >
              {(Object.keys(TASK_LABELS) as AgentEvalTaskKind[]).map((key) => (
                <option key={key} value={key}>
                  {TASK_LABELS[key]}
                </option>
              ))}
            </select>
          </label>
          <label>
            用例 JSON（冻结引用和期望证据）
            <textarea
              value={caseJson}
              onChange={(event) => setCaseJson(event.target.value)}
              rows={12}
              spellCheck={false}
              className="mono"
            />
          </label>
          <button type="submit" disabled={busy}>
            创建数据集
          </button>
        </form>
      )}

      {datasetOffset === 0 && datasets.data?.items.length === 0 && (
        <p className="empty">还没有评测数据集。</p>
      )}
      <ul className="list">
        {datasets.data?.items.map((item) => (
          <li key={item.id} className="list-item" data-testid="agent-eval-dataset">
            <div className="row-between">
              <div>
                <strong>{item.name}</strong>{" "}
                <span className="badge">{TASK_LABELS[item.task_kind]}</span>
                <div className="muted small">
                  修订 v{item.latest_revision} · {item.case_count} 个用例 · 输入 SHA-256{" "}
                  {item.input_sha256.slice(0, 12)}
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  setSelectedDatasetId(item.id);
                  setComparison(null);
                }}
              >
                查看数据集
              </button>
            </div>
          </li>
        ))}
      </ul>
      {(datasetOffset > 0 || datasets.data?.has_more) && (
        <div className="row" data-testid="agent-eval-datasets-pagination">
          <span className="muted small" data-testid="agent-eval-datasets-page">
            第 {Math.floor(datasetOffset / DATASET_PAGE_SIZE) + 1} 页
          </span>
          {datasetOffset > 0 && (
            <button
              type="button"
              data-testid="agent-eval-datasets-prev"
              disabled={datasets.loading}
              onClick={() => setDatasetOffset((value) => Math.max(0, value - DATASET_PAGE_SIZE))}
            >
              上一页数据集
            </button>
          )}
          {datasets.data?.has_more && (
            <button
              type="button"
              data-testid="agent-eval-datasets-next"
              disabled={datasets.loading}
              onClick={() => setDatasetOffset((value) => value + DATASET_PAGE_SIZE)}
            >
              下一页数据集
            </button>
          )}
        </div>
      )}

      {detail.loading && <Loading />}
      {detail.error && <ErrorNotice error={detail.error} onRetry={detail.reload} />}
      {detail.data && (
        <div className="stack" data-testid="agent-eval-dataset-detail">
          <h3>{detail.data.name}</h3>
          <p className="muted small">
            冻结修订 v{detail.data.latest.revision_no} · {detail.data.latest.case_count} 个用例 ·
            输入 SHA-256 {detail.data.latest.input_sha256}
          </p>
          <p className="muted small">
            历史修订：{detail.data.revisions.map((item) => `v${item.revision_no}`).join("、")}
            （旧运行始终绑定创建时的修订，编辑会生成新修订）
          </p>
          <table className="table">
            <thead>
              <tr>
                <th>用例</th>
                <th>问题/目标/提纲</th>
                <th>期望证据</th>
                <th>期望数值</th>
                <th>输入 SHA-256</th>
              </tr>
            </thead>
            <tbody>
              {detail.data.latest.cases.map((item) => (
                <tr key={item.id} data-testid="agent-eval-case">
                  <td>
                    {item.case_key}
                    {item.no_answer ? "（无答案）" : ""}
                  </td>
                  <td className="small">
                    {item.input.question ??
                      item.input.goal ??
                      item.input.outline ??
                      item.input.manuscript_version?.manuscript_id ??
                      "—"}
                  </td>
                  <td className="small">
                    {item.expected_evidence
                      .map((evidence) => `${evidence.source_id}: ${evidence.quote}`)
                      .join("；") || "—"}
                  </td>
                  <td className="small">
                    {item.expected_numbers
                      .map((number) =>
                        number.tolerance === null
                          ? `${number.name}=${number.value}`
                          : `${number.name}=${number.value}±${number.tolerance}`,
                      )
                      .join("；") || "—"}
                  </td>
                  <td className="mono small">{item.input_sha256.slice(0, 12)}</td>
                </tr>
              ))}
            </tbody>
          </table>

          {canWrite && (
            <form onSubmit={createRun} className="stack" data-testid="agent-eval-run-form">
              <h4>新建评测运行</h4>
              <div className="row">
                <label>
                  模型名称
                  <input value={modelName} onChange={(event) => setModelName(event.target.value)} />
                </label>
                <label>
                  提示词版本
                  <input
                    value={promptVersion}
                    onChange={(event) => setPromptVersion(event.target.value)}
                  />
                </label>
                <label>
                  图版本
                  <input
                    value={graphVersion}
                    onChange={(event) => setGraphVersion(event.target.value)}
                  />
                </label>
              </div>
              <label>
                工具版本 JSON
                <input value={toolJson} onChange={(event) => setToolJson(event.target.value)} />
              </label>
              <label>
                优化步骤（按顺序，逗号分隔）
                <input value={steps} onChange={(event) => setSteps(event.target.value)} />
              </label>
              <p className="muted small">
                样本数固定为冻结用例数：{detail.data.latest.case_count}。
                文档建议顺序：上下文裁剪与检索 → 缓存 → 模型路由 → 并行 → 有限重试。
              </p>
              <button type="submit" disabled={busy}>
                创建评测运行
              </button>
            </form>
          )}
        </div>
      )}

      {selectedDatasetId && (
        <div className="stack" data-testid="agent-eval-runs">
          <h3>评测运行</h3>
          {runs.loading && <Loading />}
          {runs.error && <ErrorNotice error={runs.error} onRetry={runs.reload} />}
          {runOffset === 0 && runs.data?.items.length === 0 && (
            <p className="empty">还没有评测运行。</p>
          )}
          <ul className="list">
            {runs.data?.items.map((run) => (
              <li key={run.id} className="list-item">
                <div className="row-between">
                  <div>
                    <strong>{run.model_name}</strong>{" "}
                    <span className="badge" data-testid="agent-eval-run-status">
                      {RUN_STATUS_LABELS[run.status] ?? run.status}
                    </span>
                    <div className="muted small">
                      修订 v{run.revision_no} · 提示词 {run.prompt_version} · 图 {run.graph_version} ·
                      已提交 {run.submitted_results}/{run.sample_count} ·{" "}
                      {formatTime(run.created_at)}
                    </div>
                  </div>
                  <button type="button" onClick={() => void openRun(run)}>
                    查看运行
                  </button>
                </div>
              </li>
            ))}
          </ul>
          {(runOffset > 0 || runs.data?.has_more) && (
            <div className="row" data-testid="agent-eval-runs-pagination">
              <span className="muted small" data-testid="agent-eval-runs-page">
                第 {Math.floor(runOffset / RUN_PAGE_SIZE) + 1} 页
              </span>
              {runOffset > 0 && (
                <button
                  type="button"
                  data-testid="agent-eval-runs-prev"
                  disabled={runs.loading}
                  onClick={() => setRunOffset((value) => Math.max(0, value - RUN_PAGE_SIZE))}
                >
                  上一页运行
                </button>
              )}
              {runs.data?.has_more && (
                <button
                  type="button"
                  data-testid="agent-eval-runs-next"
                  disabled={runs.loading}
                  onClick={() => setRunOffset((value) => value + RUN_PAGE_SIZE)}
                >
                  下一页运行
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {selectedRun && (
        <div className="stack" data-testid="agent-eval-run-detail">
          <h3>运行详情</h3>
          <p className="muted small">
            状态：{RUN_STATUS_LABELS[selectedRun.status] ?? selectedRun.status} · 模型{" "}
            {selectedRun.model_name} · 提示词 {selectedRun.prompt_version} · 图{" "}
            {selectedRun.graph_version} · 样本 {selectedRun.sample_count} · 输入 SHA-256{" "}
            {selectedRun.input_sha256.slice(0, 12)}
          </p>
          <p className="muted small">
            工具版本：{JSON.stringify(selectedRun.tool_versions)} · 优化步骤：
            {selectedRun.optimization_steps.join(" → ") || "未填写"}
          </p>
          <div className="row">
            <button type="button" onClick={() => void loadReport(selectedRun.id)}>
              查看报告
            </button>
            {canWrite && selectedRun.status === "running" && (
              <>
                <button type="button" onClick={() => void finishRun("completed")} disabled={busy}>
                  标记完成
                </button>
                <button type="button" onClick={() => void finishRun("failed")} disabled={busy}>
                  标记失败
                </button>
                <button type="button" onClick={() => void finishRun("unavailable")} disabled={busy}>
                  标记不可用
                </button>
              </>
            )}
          </div>

          {canWrite && selectedRun.status === "running" && (
            <form onSubmit={submitResult} className="stack" data-testid="agent-eval-result-form">
              <h4>提交单个用例的显式结果</h4>
              <label>
                用例
                <select
                  value={resultCase}
                  onChange={(event) => setResultCase(event.target.value)}
                >
                  {runCases.map((item) => (
                    <option key={item.id} value={item.case_key}>
                      {item.case_key}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                观察输出
                <textarea
                  value={observed}
                  onChange={(event) => setObserved(event.target.value)}
                  rows={3}
                />
              </label>
              <label>
                引用 JSON（source_id + quote）
                <textarea
                  value={citationJson}
                  onChange={(event) => setCitationJson(event.target.value)}
                  rows={3}
                  className="mono"
                />
              </label>
              <label>
                数值 JSON（name + value）
                <textarea
                  value={numberJson}
                  onChange={(event) => setNumberJson(event.target.value)}
                  rows={2}
                  className="mono"
                />
              </label>
              <label>
                字段 JSON（name + value）
                <textarea
                  value={fieldJson}
                  onChange={(event) => setFieldJson(event.target.value)}
                  rows={2}
                  className="mono"
                />
              </label>
              <label>
                产物（逗号分隔）
                <input value={artifactText} onChange={(event) => setArtifactText(event.target.value)} />
              </label>
              <div className="row">
                <label>
                  工具调用
                  <input value={toolCalls} onChange={(event) => setToolCalls(event.target.value)} />
                </label>
                <label>
                  工具错误
                  <input value={toolErrors} onChange={(event) => setToolErrors(event.target.value)} />
                </label>
                <label>
                  重试
                  <input value={retries} onChange={(event) => setRetries(event.target.value)} />
                </label>
                <label>
                  延迟（毫秒）
                  <input value={latency} onChange={(event) => setLatency(event.target.value)} />
                </label>
                <label>
                  Token
                  <input value={tokens} onChange={(event) => setTokens(event.target.value)} />
                </label>
                <label>
                  费用
                  <input value={cost} onChange={(event) => setCost(event.target.value)} />
                </label>
              </div>
              <label className="row">
                <input
                  type="checkbox"
                  checked={noAnswer}
                  onChange={(event) => setNoAnswer(event.target.checked)}
                />
                声称无答案
              </label>
              <label className="row">
                <input
                  type="checkbox"
                  checked={completed}
                  onChange={(event) => setCompleted(event.target.checked)}
                />
                任务完成
              </label>
              <button type="submit" disabled={busy}>
                提交结果
              </button>
            </form>
          )}
        </div>
      )}

      {reportError && <ErrorNotice error={reportError} onRetry={() => selectedRun && void loadReport(selectedRun.id)} />}
      {report && (
        <div className="stack" data-testid="agent-eval-report">
          <h3>评测报告</h3>
          <p className="muted small">
            修订 v{report.revision_no} · 样本数 {report.sample_count} · 已提交{" "}
            {report.submitted_results}/{report.case_count} · 状态{" "}
            {RUN_STATUS_LABELS[report.status] ?? report.status}
          </p>
          <p className="muted small">
            模型 {report.model_name} · 提示词 {report.prompt_version} · 图 {report.graph_version} ·
            工具 {JSON.stringify(report.tool_versions)} · 输入版本 SHA-256{" "}
            {report.revision_input_sha256.slice(0, 12)}
          </p>
          <p className="muted small">
            优化步骤：{report.optimization_steps.join(" → ") || "未填写"}
          </p>
          <p
            className={
              ["unavailable", "failed"].includes(report.trace_export.status)
                ? "notice warning"
                : "notice info"
            }
            data-testid="agent-eval-trace-status"
            data-status={report.trace_export.status}
          >
            轨迹导出（{report.trace_export.adapter}）：
            {TRACE_STATUS_LABELS[report.trace_export.status] ?? report.trace_export.status}。
            {report.trace_export.detail}
          </p>
          <table className="table">
            <thead>
              <tr>
                <th>指标</th>
                <th>值</th>
                <th>可比较用例</th>
                <th>不可验证</th>
              </tr>
            </thead>
            <tbody>
              {report.metrics.map((metric) => (
                <tr key={metric.name}>
                  <td>{metric.label_zh}</td>
                  <td>
                    {metric.value === null
                      ? "不可验证"
                      : metric.value.toFixed(4)}
                  </td>
                  <td>{metric.count}</td>
                  <td>{metric.unverifiable}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">
            实测用例 {report.cost.measured_cases} · 平均延迟{" "}
            {report.cost.avg_latency_ms === null ? "不可验证" : `${report.cost.avg_latency_ms.toFixed(1)} 毫秒`} ·
            Token 总数 {report.cost.total_tokens ?? "不可验证"} · 费用合计{" "}
            {report.cost.total_cost === null ? "不可验证" : report.cost.total_cost.toFixed(6)} ·
            工具调用 {report.cost.total_tool_calls ?? "不可验证"} · 工具错误{" "}
            {report.cost.total_tool_errors ?? "不可验证"} · 重试{" "}
            {report.cost.total_retries ?? "不可验证"}
          </p>
          <p className="muted small">
            报告只含逐项确定性指标，不含综合质量分或验收概率（no_single_score=
            {String(report.no_single_score)}）。
          </p>
          <ul className="list">
            {report.cases.map((item) => (
              <li key={item.case_key} className="list-item small" data-testid="agent-eval-report-case">
                <strong>{item.case_key}</strong> · {item.status === "scored" ? "已检查" : "不可验证"} ·
                已提交 {String(item.submitted)} · 不可验证项：{item.unverifiable.join("、") || "无"}
                {item.numeric_checks.length > 0 && (
                  <div className="muted">
                    数值检查：
                    {item.numeric_checks
                      .map(
                        (check) =>
                          `${check.name} ${check.passed ? "通过" : "未通过"}（期望 ${check.expected}，观测 ${
                            check.observed ?? "缺失"
                          }）`,
                      )
                      .join("；")}
                  </div>
                )}
                {item.field_checks.length > 0 && (
                  <div className="muted">
                    字段检查：
                    {item.field_checks
                      .map(
                        (check) =>
                          `${check.name} ${check.passed ? "通过" : "未通过"}（期望 ${
                            check.expected
                          }，观测 ${check.observed ?? "缺失"}）`,
                      )
                      .join("；")}
                  </div>
                )}
              </li>
            ))}
          </ul>
          <ul className="list small muted">
            {report.caveats.map((caveat) => (
              <li key={caveat}>{caveat}</li>
            ))}
          </ul>
        </div>
      )}

      {runs.data && runs.data.items.length >= 1 && (
        <form onSubmit={compare} className="stack" data-testid="agent-eval-compare-form">
          <h3>比较两次运行</h3>
          <p className="muted small">
            只比较同一冻结修订、相同样本数和相同已提交用例集合；质量不得下降，且延迟或费用改善才计为收益。
          </p>
          <div className="row">
            <label>
              基线运行
              <select value={baselineId} onChange={(event) => setBaselineId(event.target.value)}>
                {runs.data.items.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.model_name} · v{item.revision_no} · {RUN_STATUS_LABELS[item.status]}
                  </option>
                ))}
              </select>
            </label>
            <label>
              候选运行
              <select value={candidateId} onChange={(event) => setCandidateId(event.target.value)}>
                {runs.data.items.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.model_name} · v{item.revision_no} · {RUN_STATUS_LABELS[item.status]}
                  </option>
                ))}
              </select>
            </label>
            <button type="submit">比较运行</button>
          </div>
          {compareError && <p className="notice error">{compareError.message}</p>}
          {comparison && (
            <div className="stack" data-testid="agent-eval-comparison">
              <p
                className={
                  comparison.verdict === "improved" ? "notice info" : "notice warning"
                }
                data-testid="agent-eval-verdict"
                data-verdict={comparison.verdict}
              >
                {VERDICT_LABELS[comparison.verdict]}。{comparison.reason_zh}
              </p>
              <table className="table">
                <thead>
                  <tr>
                    <th>质量指标</th>
                    <th>基线</th>
                    <th>候选</th>
                    <th>差值</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(comparison.quality).map(([key, item]) => (
                    <tr key={key}>
                      <td>{item.label_zh}</td>
                      <td>{item.baseline.toFixed(4)}</td>
                      <td>{item.candidate.toFixed(4)}</td>
                      <td>{item.delta.toFixed(4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="muted small">
                延迟变化：{comparison.cost.avg_latency_ms?.delta?.toFixed(1) ?? "不可验证"} 毫秒 ·
                费用变化：{comparison.cost.total_cost?.delta?.toFixed(6) ?? "不可验证"} ·
                Token 变化：{comparison.cost.total_tokens?.delta ?? "不可验证"}（仅降低 Token 不计为收益）
              </p>
              <p
                className="muted small"
                data-testid="agent-eval-compare-trace"
                data-status={comparison.trace_export.status}
              >
                轨迹导出：
                {TRACE_STATUS_LABELS[comparison.trace_export.status] ??
                  comparison.trace_export.status}
              </p>
            </div>
          )}
        </form>
      )}
    </section>
  );
}
