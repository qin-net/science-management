"use client";

import { type FormEvent, useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { PRIORITY_LABELS } from "@/lib/taskLabels";
import type {
  AdjustmentEvidence,
  AdjustmentSuggestion,
  GoalPlan,
  GoalType,
  Milestone,
  PlanTaskItem,
  ProjectAdjustments,
  Task,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const GOAL_LABELS: Record<GoalType, string> = {
  paper_submission: "论文投稿",
  thesis_chapter: "学位论文章节",
  experiment_campaign: "实验冲刺",
};

const SEVERITY_LABEL = {
  critical: "严重",
  warning: "警告",
  info: "提示",
} as const;

const KIND_LABEL: Record<AdjustmentSuggestion["kind"], string> = {
  overdue_milestone: "里程碑逾期",
  overdue_task: "任务逾期",
  critical_path_task: "关键路径受阻",
  slipping_target: "目标日期可能滑移",
  workload_imbalance: "负载不均衡",
};

const EVIDENCE_LABEL: Record<AdjustmentEvidence["object_type"], string> = {
  task: "任务",
  milestone: "里程碑",
  submission: "投稿",
  user: "成员",
};

/** UTC calendar date, matching the server's planning clock. */
function utcDay(offset = 0): string {
  const value = new Date();
  value.setUTCDate(value.getUTCDate() + offset);
  return value.toISOString().slice(0, 10);
}

function failureOf(value: unknown): ApiFailure {
  return value instanceof ApiFailure
    ? value
    : new ApiFailure(0, "unknown", String(value));
}

function orderForCreation(tasks: PlanTaskItem[]): PlanTaskItem[] {
  const created = new Set<string>();
  const ordered: PlanTaskItem[] = [];
  while (ordered.length < tasks.length) {
    let moved = false;
    for (const task of tasks) {
      if (created.has(task.client_id)) continue;
      if (task.dependency_client_ids.every((id) => created.has(id))) {
        created.add(task.client_id);
        ordered.push(task);
        moved = true;
      }
    }
    if (!moved) {
      throw new Error("计划中的任务依赖存在环路，无法创建。");
    }
  }
  return ordered;
}

function changeLabel(change: AdjustmentSuggestion["change"]): string {
  if (change.due_date) {
    return `将${change.object_type === "milestone" ? "里程碑" : "任务"}期限改为 ${change.due_date}`;
  }
  if (change.status) {
    return "将任务状态改为进行中，并清除受阻原因";
  }
  if (change.assignee_id) {
    return "将任务改派给负载较低的成员";
  }
  return "应用到现有记录";
}

function Evidence({ item }: { item: AdjustmentEvidence }) {
  return (
    <li className="small" data-testid="adjustment-evidence">
      {EVIDENCE_LABEL[item.object_type]}「{item.name}」
      {item.due_date && ` · ${item.due_date}`}
      {item.status && ` · ${item.status}`}
      {item.count != null && ` · ${item.count} 个未完成任务`}
    </li>
  );
}

function GoalPlanPanel({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const [goalType, setGoalType] = useState<GoalType>("paper_submission");
  const [targetDate, setTargetDate] = useState(utcDay(90));
  const [constraints, setConstraints] = useState("");
  const [plan, setPlan] = useState<GoalPlan | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [applyBusy, setApplyBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [applied, setApplied] = useState<string | null>(null);
  const [applyError, setApplyError] = useState<ApiFailure | null>(null);

  async function generate(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setApplied(null);
    setApplyError(null);
    setPlan(null);
    setConfirmed(false);
    try {
      const lines = constraints
        .split("\n")
        .map((line) => line.trim())
        .filter((line) => line.length > 0);
      setPlan(
        await sendJson<GoalPlan>(`/projects/${projectId}/plan-proposals`, "POST", {
          goal_type: goalType,
          target_date: targetDate,
          constraints: lines,
        }),
      );
    } catch (failure) {
      setError(failureOf(failure));
    } finally {
      setBusy(false);
    }
  }

  async function apply() {
    if (!plan || !confirmed || !canWrite) return;
    setApplyBusy(true);
    setApplyError(null);
    setApplied(null);
    let milestones = 0;
    let tasks = 0;
    try {
      for (const item of plan.milestones) {
        await sendJson<Milestone>(`/projects/${projectId}/milestones`, "POST", {
          title: item.title,
          criteria: item.criteria,
          due_date: item.due_date,
        });
        milestones += 1;
      }
      const realIds = new Map<string, string>();
      for (const item of orderForCreation(plan.tasks)) {
        const created = await sendJson<Task>(`/projects/${projectId}/tasks`, "POST", {
          title: item.title,
          description: item.rationale_zh,
          priority: item.priority,
          due_date: item.due_date,
          dependency_ids: item.dependency_client_ids.map((id) => realIds.get(id)),
        });
        realIds.set(item.client_id, created.id);
        tasks += 1;
      }
      setApplied(`已创建 ${milestones} 个里程碑、${tasks} 个任务。刷新页面后可在下方面板查看。`);
      setConfirmed(false);
    } catch (failure) {
      setApplyError(failureOf(failure));
      setApplied(`已创建 ${milestones} 个里程碑、${tasks} 个任务后停止；请检查后重试。`);
    } finally {
      setApplyBusy(false);
    }
  }

  return (
    <section className="panel stack" id="goal-plan" data-testid="goal-plan-panel">
      <div className="row-between">
        <h2>目标拆解</h2>
        <span className="badge queued">草案</span>
      </div>
      <p className="muted small">
        按固定规则把目标拆成分期计划，不调用模型，也不会自动创建任何内容。
      </p>

      <form className="stack" onSubmit={generate} data-testid="goal-plan-form">
        <div className="row">
          <label>
            目标类型
            <select
              value={goalType}
              disabled={busy}
              data-testid="goal-type"
              onChange={(event) => setGoalType(event.target.value as GoalType)}
            >
              {(Object.keys(GOAL_LABELS) as GoalType[]).map((key) => (
                <option key={key} value={key}>
                  {GOAL_LABELS[key]}
                </option>
              ))}
            </select>
          </label>
          <label>
            目标日期（UTC）
            <input
              type="date"
              required
              value={targetDate}
              min={utcDay(1)}
              max={utcDay(365)}
              disabled={busy}
              data-testid="goal-target-date"
              onChange={(event) => setTargetDate(event.target.value)}
            />
          </label>
        </div>
        <label>
          约束（可选，每行一条，最多 10 条）
          <textarea
            rows={2}
            maxLength={2200}
            value={constraints}
            disabled={busy}
            data-testid="goal-constraints"
            onChange={(event) => setConstraints(event.target.value)}
          />
        </label>
        <div>
          <button className="primary" disabled={busy} data-testid="goal-generate">
            生成计划草案
          </button>
        </div>
      </form>

      {busy && <Loading label="正在生成草案…" />}
      {error && <ErrorNotice error={error} />}
      {!plan && !busy && !error && (
        <div className="empty" data-testid="goal-empty">
          选择目标类型并填写未来 365 天内的目标日期，然后生成草案。
        </div>
      )}

      {plan && (
        <>
          <p className="muted small" data-testid="goal-basis">
            {plan.basis_zh} 目标日期 {plan.target_date}，距 UTC 今天 {plan.total_days} 天
            （上限 {plan.horizon_days} 天）。
          </p>
          {plan.saturated && (
            <div className="notice warn" data-testid="goal-saturated">
              {plan.saturation_reason_zh}
            </div>
          )}
          <p className="small" data-testid="goal-disclaimer">
            {plan.disclaimer_zh}
          </p>
          {plan.constraints.length > 0 && (
            <p className="muted small" data-testid="goal-constraints-echo">
              约束：{plan.constraints.join("；")}
            </p>
          )}

          <div className="stack" data-testid="goal-phases">
            <h3>阶段</h3>
            <ol className="list">
              {plan.phases.map((phase) => (
                <li className="list-item stack" key={phase.id} data-testid="goal-phase">
                  <div className="row-between">
                    <strong>{phase.title}</strong>
                    <span className="muted small">
                      {phase.start_date} → {phase.due_date}
                    </span>
                  </div>
                  <span className="small">{phase.rationale_zh}</span>
                </li>
              ))}
            </ol>
          </div>

          <div className="stack" data-testid="goal-milestones">
            <h3>将创建的里程碑（{plan.milestones.length}）</h3>
            <ul className="list">
              {plan.milestones.map((item) => (
                <li className="list-item stack" key={item.client_id} data-testid="goal-milestone">
                  <div className="row-between">
                    <strong>{item.title}</strong>
                    <span className="muted small">目标 {item.due_date}</span>
                  </div>
                  <span className="small">验收条件：{item.criteria}</span>
                  <span className="muted small">{item.rationale_zh}</span>
                </li>
              ))}
            </ul>
          </div>

          <div className="stack" data-testid="goal-tasks">
            <h3>将创建的任务（{plan.tasks.length}）</h3>
            <ul className="list">
              {plan.tasks.map((item) => {
                const titles = item.dependency_client_ids
                  .map((id) => plan.tasks.find((task) => task.client_id === id)?.title)
                  .filter((title): title is string => Boolean(title));
                return (
                  <li className="list-item stack" key={item.client_id} data-testid="goal-task">
                    <div className="row-between">
                      <strong>{item.title}</strong>
                      <span className="muted small">
                        {PRIORITY_LABELS[item.priority]} · 期限 {item.due_date}
                      </span>
                    </div>
                    {titles.length > 0 && (
                      <span className="muted small">前置：{titles.join("、")}</span>
                    )}
                    <span className="muted small">{item.rationale_zh}</span>
                  </li>
                );
              })}
            </ul>
          </div>

          <div className="stack" data-testid="goal-apply-area">
            <label className="row small">
              <input
                type="checkbox"
                style={{ width: "auto" }}
                checked={confirmed}
                disabled={!canWrite || applyBusy}
                data-testid="goal-confirm"
                onChange={(event) => setConfirmed(event.target.checked)}
              />
              我确认按上述内容创建 {plan.milestones.length} 个里程碑和 {plan.tasks.length} 个任务
            </label>
            {!canWrite && (
              <span className="muted small" data-testid="goal-read-only">
                当前角色或项目状态不允许创建；只读用户仍可查看草案。
              </span>
            )}
            <div className="row">
              <button
                type="button"
                className="primary"
                disabled={!confirmed || !canWrite || applyBusy}
                data-testid="goal-apply"
                onClick={() => void apply()}
              >
                {applyBusy ? "正在创建…" : "创建里程碑和任务"}
              </button>
              {applied && (
                <button type="button" onClick={() => window.location.reload()}>
                  刷新页面查看
                </button>
              )}
            </div>
            {applied && (
              <div className="notice" data-testid="goal-applied">
                {applied}
              </div>
            )}
            {applyError && <ErrorNotice error={applyError} />}
          </div>
        </>
      )}
    </section>
  );
}

function AdjustmentPanel({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const result = useResource(
    () => api<ProjectAdjustments>(`/projects/${projectId}/adjustment-suggestions`),
    projectId,
  );
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [applied, setApplied] = useState<string | null>(null);
  const data = result.data;

  async function applySuggestion(item: AdjustmentSuggestion) {
    setBusyId(item.id);
    setError(null);
    setApplied(null);
    const path =
      item.change.object_type === "milestone"
        ? `/projects/${projectId}/milestones/${item.change.object_id}`
        : `/projects/${projectId}/tasks/${item.change.object_id}`;
    const body: Record<string, unknown> = { expected_version: item.change.expected_version };
    if (item.change.due_date) body.due_date = item.change.due_date;
    if (item.change.status) body.status = item.change.status;
    if (item.change.assignee_id) body.assignee_id = item.change.assignee_id;
    try {
      await sendJson(path, "PATCH", body);
      setApplied(`已应用建议「${item.title_zh}」。刷新页面后其他面板会显示最新数据。`);
      await result.reload();
    } catch (failure) {
      setError(failureOf(failure));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <section className="panel stack" id="adjustments" data-testid="adjustment-panel">
      <div className="row-between">
        <div className="row">
          <h2>进度调整建议</h2>
          {data?.read_only && (
            <span className="badge cancelled" data-testid="adjustment-read-only">
              已归档，只读
            </span>
          )}
        </div>
        <button onClick={() => void result.reload()}>刷新</button>
      </div>

      {result.loading && <Loading />}
      {result.error && <ErrorNotice error={result.error} onRetry={result.reload} />}

      {data && (
        <>
          <p className="muted small" data-testid="adjustment-basis">
            {data.basis_zh} 统计于 {formatTime(data.generated_at)}（UTC 日期 {data.today}）。
          </p>

          <div className="totals" data-testid="adjustment-progress">
            <div className="total">
              <span className="total-value">
                {data.progress.percent === null ? "—" : `${data.progress.percent}%`}
              </span>
              <span className="muted small">
                任务进度
                {data.progress.eligible_tasks === 0 &&
                  (data.progress.empty_reason === "all_cancelled"
                    ? "（任务均已取消）"
                    : "（暂无任务）")}
              </span>
            </div>
            <div className="total">
              <span className="total-value">{data.progress.overdue_tasks}</span>
              <span className="muted small">逾期任务</span>
            </div>
            <div className="total">
              <span className="total-value">{data.progress.waiting_tasks}</span>
              <span className="muted small">等待前置</span>
            </div>
            <div className="total">
              <span className="total-value">{data.progress.milestones.overdue}</span>
              <span className="muted small">逾期里程碑</span>
            </div>
          </div>

          {data.suggestions.length === 0 ? (
            <div className="empty" data-testid="adjustment-empty">
              当前没有需要调整的事项。
            </div>
          ) : (
            <ul className="list" data-testid="adjustment-list">
              {data.suggestions.map((item) => (
                <li
                  className="list-item stack"
                  key={item.id}
                  data-testid="adjustment-suggestion"
                  data-kind={item.kind}
                  data-severity={item.severity}
                >
                  <div className="row-between">
                    <strong>{item.title_zh}</strong>
                    <span className={`badge ${item.severity === "critical" ? "failed" : "queued"}`}>
                      {KIND_LABEL[item.kind]} · {SEVERITY_LABEL[item.severity]}
                    </span>
                  </div>
                  <span className="small">{item.rationale_zh}</span>
                  <ul className="list">
                    {item.evidence.map((evidence) => (
                      <Evidence key={`${evidence.object_type}:${evidence.id}`} item={evidence} />
                    ))}
                  </ul>
                  <div className="row-between">
                    <span className="muted small" data-testid="adjustment-change">
                      建议：{changeLabel(item.change)}
                    </span>
                    {canWrite && !data.read_only && (
                      <button
                        type="button"
                        className="primary"
                        disabled={busyId === item.id}
                        data-testid="adjustment-apply"
                        aria-label={`应用建议：${item.title_zh}`}
                        onClick={() => void applySuggestion(item)}
                      >
                        {busyId === item.id ? "正在应用…" : "应用建议"}
                      </button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
          {applied && (
            <div className="notice stack" data-testid="adjustment-applied">
              <span>{applied}</span>
              <div>
                <button type="button" onClick={() => window.location.reload()}>
                  刷新页面查看
                </button>
              </div>
            </div>
          )}
          {error && <ErrorNotice error={error} onRetry={result.reload} />}
        </>
      )}
    </section>
  );
}

export function ProjectPlanning({
  projectId,
  canWrite,
}: {
  projectId: string;
  canWrite: boolean;
}) {
  return (
    <>
      <GoalPlanPanel key={`plan:${projectId}`} projectId={projectId} canWrite={canWrite} />
      <AdjustmentPanel key={`adjust:${projectId}`} projectId={projectId} canWrite={canWrite} />
    </>
  );
}
