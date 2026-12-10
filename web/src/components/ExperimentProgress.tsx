"use client";

import Link from "next/link";

import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { api } from "@/lib/api";
import { useResource } from "@/lib/useResource";

type Metric = { name: string; unit: string; value: number };
type Run = { id: string; created_at: string; title: string; outcome: string };
type Metrics = { run_id: string; created_at: string; outcome: string; metrics: Metric[] };
type Project = {
  id: string;
  name: string;
  runs: number;
  completed: number;
  failed: number;
  recent_failures: number;
  latest_run: Run | null;
  latest_metrics: Metrics | null;
};
type Failure = {
  id: string;
  project_id: string;
  project_name: string;
  title: string;
  created_at: string;
  result: string;
};
type Data = {
  generated_at: string;
  recent_failure_days: number;
  recent_failure_since: string;
  running_supported: boolean;
  recorded_statuses: string[];
  totals: {
    active_projects: number;
    projects_with_runs: number;
    runs: number;
    completed: number;
    failed: number;
  };
  projects: Project[];
  projects_truncated: boolean;
  failures: Failure[];
  failures_truncated: boolean;
};

const OUTCOME_LABELS: Record<string, string> = {
  completed: "已完成",
  failed: "失败",
  unknown: "状态未知",
};

/** Stored metrics are finite by contract; this guards a legacy value without showing NaN. */
function metricValue(value: number): string {
  return Number.isFinite(value) ? String(value) : "—";
}

function metricsText(metrics: Metric[]): string {
  return metrics
    .map(
      (metric) =>
        `${metric.name} ${metricValue(metric.value)}${metric.unit ? ` ${metric.unit}` : ""}`,
    )
    .join(" · ");
}

export function ExperimentProgress({ workspaceId }: { workspaceId: string }) {
  const endpoint = `/workspaces/${workspaceId}/experiment-progress`;
  const data = useResource(() => api<Data>(endpoint), endpoint);
  const body = data.data;

  return (
    <section className="panel stack" data-testid="experiment-progress" aria-label="实验进度监控">
      <div className="row-between">
        <h2>实验进度监控</h2>
        {body && body.totals.active_projects > 0 && (
          <span className="muted small" data-testid="experiment-progress-totals">
            活跃项目 {body.totals.active_projects} · 登记实验 {body.totals.runs} ·
            已完成 {body.totals.completed} · 失败 {body.totals.failed}
          </span>
        )}
      </div>

      {data.loading && <Loading />}
      {data.error && <ErrorNotice error={data.error} onRetry={data.reload} />}

      {body && body.totals.active_projects === 0 && (
        <div className="empty" data-testid="experiment-progress-empty-workspace">
          工作区还没有活跃项目，无法监控实验进度。
        </div>
      )}

      {body && body.totals.active_projects > 0 && (
        <>
          {body.totals.runs === 0 && (
            <div className="empty" data-testid="experiment-progress-empty-runs">
              活跃项目还没有登记实验记录。
            </div>
          )}

          {body.failures.length > 0 && (
            <div className="stack" data-testid="experiment-progress-failures">
              <strong className="badge failed">
                近 {body.recent_failure_days} 天失败的实验需要关注
              </strong>
              <ul className="list">
                {body.failures.map((failure) => (
                  <li
                    className="list-item"
                    key={failure.id}
                    data-testid="experiment-progress-failure"
                  >
                    <div className="row-between">
                      <Link
                        href={`/projects/${failure.project_id}/experiments#project-experiments`}
                        data-testid="experiment-progress-failure-link"
                      >
                        {failure.title}
                      </Link>
                      <span className="muted small">{formatTime(failure.created_at)}</span>
                    </div>
                    <span className="small">
                      {failure.project_name}
                      {failure.result ? ` · ${failure.result}` : ""} · 记录{" "}
                      {failure.id.slice(0, 8)}
                    </span>
                  </li>
                ))}
              </ul>
              {body.failures_truncated && (
                <span className="muted small" data-testid="experiment-progress-failures-more">
                  只显示最近 {body.failures.length} 条失败记录。
                </span>
              )}
            </div>
          )}

          <ul className="list" data-testid="experiment-progress-projects">
            {body.projects.map((project) => (
              <li
                className="list-item"
                key={project.id}
                data-testid="experiment-progress-project"
                data-project-id={project.id}
              >
                <div className="row-between">
                  <Link
                    href={`/projects/${project.id}/experiments#project-experiments`}
                    data-testid="experiment-progress-project-link"
                  >
                    {project.name}
                  </Link>
                  <span className="muted small" data-testid="experiment-progress-project-counts">
                    实验 {project.runs} · 完成 {project.completed} · 失败 {project.failed}
                  </span>
                </div>
                {project.latest_run ? (
                  <span className="small" data-testid="experiment-progress-latest">
                    最近一次：{project.latest_run.title} ·{" "}
                    {OUTCOME_LABELS[project.latest_run.outcome] ?? project.latest_run.outcome} ·{" "}
                    {formatTime(project.latest_run.created_at)} · 记录{" "}
                    {project.latest_run.id.slice(0, 8)}
                  </span>
                ) : (
                  <span className="muted small" data-testid="experiment-progress-no-runs">
                    暂无实验记录
                  </span>
                )}
                {project.latest_metrics && (
                  <span className="muted small" data-testid="experiment-progress-metrics">
                    指标：{metricsText(project.latest_metrics.metrics)}
                  </span>
                )}
                {project.recent_failures > 0 && (
                  <span className="badge failed" data-testid="experiment-progress-recent-failures">
                    近 {body.recent_failure_days} 天失败 {project.recent_failures}
                  </span>
                )}
              </li>
            ))}
          </ul>
          {body.projects_truncated && (
            <p className="muted small" data-testid="experiment-progress-projects-more">
              只显示 {body.projects.length} 个活跃项目（共 {body.totals.active_projects} 个）；
              先显示最近有实验记录的项目。
            </p>
          )}

          <details data-testid="experiment-progress-basis">
            <summary>统计口径</summary>
            <ul className="small">
              <li>只统计活跃项目中手动登记的外部实验运行；已归档项目和已删除项目不计入。</li>
              <li>
                计数按登记时的结果：已完成、失败。登记接口没有“运行中”状态，
                因此不显示也不推测正在运行的实验。
              </li>
              <li>
                最近一次取项目内登记时间最晚的运行；指标取最近一次带指标的运行，
                数值和单位按原样显示。缺失的指标显示为无，不补零，也不显示 NaN。
              </li>
              <li>
                “近 {body.recent_failure_days} 天失败”是 UTC 日历窗口：
                从 {formatTime(body.recent_failure_since)} 起（含）到服务器当前时刻。
              </li>
              <li>
                所有时刻由服务器以 UTC 返回；面板沿用全站时间格式按浏览器本地时区显示，
                不使用浏览器时钟计算窗口或相对时间。
              </li>
            </ul>
          </details>
        </>
      )}
    </section>
  );
}
