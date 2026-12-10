"use client";

import Link from "next/link";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api } from "@/lib/api";
import { STATUS_LABELS } from "@/lib/taskLabels";
import type {
  ProjectAnalytics as ProjectAnalyticsData,
  ProjectAnalyticsRisk,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const SEVERITY_LABEL = {
  critical: "严重",
  warning: "警告",
  info: "提示",
} as const;

const SEVERITY_CLASS = {
  critical: "failed",
  warning: "queued",
  info: "cancelled",
} as const;

// Every risk rule already points at the panel that holds its evidence. Each panel now lives on
// its own project page, so keep both the route and the anchor.
const RISK_ANCHOR: Record<string, string> = {
  overdue_tasks: "planning#tasks",
  blocked_tasks: "planning#tasks",
  waiting_on_cancelled_prerequisite: "planning#tasks",
  all_tasks_cancelled: "planning#tasks",
  milestone_overdue: "planning#milestones",
  submission_due_soon: "meetings#project-submissions",
  experiment_failures: "experiments#project-experiments",
  // PROJ-08 rules point at the panel that holds their evidence.
  duplicate_research: "literature#project-papers",
  resource_insufficiency: "experiments#project-experiments",
};

const TASK_KEYS = ["todo", "doing", "blocked", "done", "cancelled"] as const;

function Cell({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="total">
      <span className="total-value">{value}</span>
      <span className="muted small">{label}</span>
    </div>
  );
}

function RiskItem({ projectId, risk }: { projectId: string; risk: ProjectAnalyticsRisk }) {
  const anchor = RISK_ANCHOR[risk.id] ?? "planning#tasks";
  return (
    <li
      className="list-item stack"
      data-testid="analytics-risk"
      data-rule={risk.id}
      data-severity={risk.severity}
    >
      <div className="row-between">
        <strong data-testid="analytics-risk-message">{risk.message_zh}</strong>
        <span
          className={`badge ${SEVERITY_CLASS[risk.severity]}`}
          data-testid="analytics-risk-severity"
        >
          {SEVERITY_LABEL[risk.severity]}
        </span>
      </div>
      <span className="muted small">
        规则 {risk.id} · 命中 <span data-testid="analytics-risk-count">{risk.count}</span>
      </span>
      {risk.examples.length > 0 && (
        <div className="row small" data-testid="analytics-risk-examples">
          {risk.examples.map((example, index) => (
            <Link key={`${example.id}:${index}`} href={`/projects/${projectId}#${anchor}`}>
              {example.name}
            </Link>
          ))}
        </div>
      )}
    </li>
  );
}

export function ProjectAnalytics({ projectId }: { projectId: string }) {
  const result = useResource(
    () => api<ProjectAnalyticsData>(`/projects/${projectId}/analytics`),
    projectId,
  );
  const data = result.data;

  return (
    <section className="panel stack" id="project-analytics" data-testid="project-analytics">
      <div className="row-between">
        <div className="row">
          <h2>进度与风险</h2>
          {data?.read_only && (
            <span className="badge cancelled" data-testid="analytics-read-only">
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
          <p className="muted small" data-testid="analytics-basis">
            统计于 {formatTime(data.generated_at)}（UTC 日期 {data.today}）。
            逾期 = 未完成且期限早于 UTC 今天；等待前置 = 未完成任务存在未完成前置
            （已取消的前置仍未满足）；里程碑 = 仅当前版本；投稿 = 项目内最早未过期的一条；
            实验 = 全部已登记运行。
          </p>

          <div className="stack" data-testid="analytics-tasks">
            <h3>任务</h3>
            <div className="totals">
              {TASK_KEYS.map((status) => (
                <Cell key={status} label={STATUS_LABELS[status]} value={data.tasks[status]} />
              ))}
              <Cell label="未完成" value={data.tasks.open} />
              <Cell label="逾期" value={data.tasks.overdue} />
              <Cell label="受阻" value={data.tasks.blocked_count} />
              <Cell label="等待前置" value={data.tasks.waiting_prerequisite} />
              <Cell label="前置已取消" value={data.tasks.cancelled_prerequisite} />
            </div>
            <span className="small" data-testid="analytics-task-progress">
              {data.tasks.percent === null
                ? `任务进度：未开始统计${
                    data.tasks.empty_reason === "all_cancelled" ? "（任务均已取消）" : "（暂无任务）"
                  }`
                : `任务进度 ${data.tasks.percent}% · 已完成 ${data.tasks.completed_tasks} / ${data.tasks.eligible_tasks}`}
            </span>
          </div>

          <div className="stack" data-testid="analytics-milestones">
            <h3>里程碑</h3>
            {data.milestones.empty_reason === "no_milestones" ? (
              <div className="empty" data-testid="analytics-milestones-empty">
                暂无可跟踪的里程碑
              </div>
            ) : (
              <div className="totals">
                <Cell label="待验收" value={data.milestones.planned} />
                <Cell label="已验收" value={data.milestones.accepted} />
                <Cell label="已归档" value={data.milestones.archived} />
                <Cell label="逾期待验收" value={data.milestones.overdue} />
              </div>
            )}
          </div>

          <div className="stack" data-testid="analytics-submission">
            <h3>下一次投稿</h3>
            {data.submission.upcoming === null ? (
              <div className="empty" data-testid="analytics-submission-empty">
                没有登记未过期的投稿
              </div>
            ) : (
              <div className="row-between" data-testid="analytics-submission-upcoming">
                <span>{data.submission.upcoming.venue}</span>
                <strong>还有 {data.submission.upcoming.days_left} 天</strong>
                <span className="muted small">
                  {formatTime(data.submission.upcoming.deadline_at)} ·{" "}
                  {data.submission.upcoming.timezone}
                </span>
              </div>
            )}
          </div>

          <div className="stack" data-testid="analytics-experiments">
            <h3>实验运行</h3>
            <div className="totals">
              <Cell label="完成" value={data.experiments.completed} />
              <Cell label="失败" value={data.experiments.failed} />
              <Cell label="合计" value={data.experiments.total} />
            </div>
            <span className="muted small">窗口：全部已登记运行，最近 {data.experiments.example_limit} 条</span>
            {data.experiments.latest.length > 0 && (
              <ul className="list">
                {data.experiments.latest.map((run) => (
                  <li className="small" key={run.id} data-testid="analytics-experiment-run">
                    <span>{run.name}</span>{" "}
                    <span className={`badge ${run.outcome === "failed" ? "failed" : "succeeded"}`}>
                      {run.outcome === "failed" ? "失败" : "完成"}
                    </span>{" "}
                    <span className="muted">{formatTime(run.created_at)}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="stack" data-testid="analytics-risks">
            <h3>风险</h3>
            {data.risks.length === 0 ? (
              <div className="empty" data-testid="analytics-risks-empty">
                未发现风险
              </div>
            ) : (
              <ul className="list">
                {data.risks.map((risk) => (
                  <RiskItem key={risk.id} projectId={projectId} risk={risk} />
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </section>
  );
}
