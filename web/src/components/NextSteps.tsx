"use client";

import Link from "next/link";

import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { api } from "@/lib/api";
import { useResource } from "@/lib/useResource";

type Evidence = {
  kind: "task" | "prerequisite" | "milestone" | "submission" | "project";
  id: string;
  name: string;
  status: string | null;
};

type NextStep = {
  kind: "task" | "milestone" | "submission" | "writing" | "reading";
  priority: "high" | "medium" | "low";
  signals: string[];
  title: string;
  rationale: string;
  project_id: string;
  project_name: string;
  link: string;
  evidence: Evidence[];
  due_date: string | null;
  deadline_at: string | null;
};

type NextStepsData = {
  generated_at: string;
  today: string;
  items: NextStep[];
};

const PRIORITY: Record<NextStep["priority"], { label: string; className: string }> = {
  high: { label: "高优先级", className: "badge failed" },
  medium: { label: "中优先级", className: "badge queued" },
  low: { label: "低优先级", className: "badge cancelled" },
};

const KIND_LABELS: Record<NextStep["kind"], string> = {
  task: "任务",
  milestone: "里程碑",
  submission: "投稿",
  writing: "写作",
  reading: "阅读",
};

const EVIDENCE_LABELS: Record<Evidence["kind"], string> = {
  task: "任务",
  prerequisite: "前置任务",
  milestone: "里程碑",
  submission: "投稿目标",
  project: "项目",
};

export function NextSteps({ workspaceId }: { workspaceId: string }) {
  const endpoint = `/workspaces/${workspaceId}/next-steps`;
  const data = useResource(() => api<NextStepsData>(endpoint), endpoint);
  return (
    <section className="panel stack" data-testid="next-steps" aria-label="下一步科研建议">
      <div className="row-between">
        <h2>下一步科研建议</h2>
        {data.data && data.data.items.length > 0 && (
          <span className="muted small" data-testid="next-steps-count">
            按规则排出 {data.data.items.length} 项
          </span>
        )}
      </div>
      {data.loading && <Loading />}
      {data.error && <ErrorNotice error={data.error} onRetry={data.reload} />}
      {data.data && data.data.items.length === 0 && (
        <div className="empty" data-testid="next-steps-empty">
          没有需要立刻处理的事项
        </div>
      )}
      {data.data && data.data.items.length > 0 && (
        <ol className="list" data-testid="next-steps-list">
          {data.data.items.map((item, index) => {
            const priority = PRIORITY[item.priority] ?? PRIORITY.low;
            return (
              <li
                className="list-item"
                key={`${item.kind}:${item.evidence[0]?.id ?? "item"}:${index}`}
                data-testid="next-step"
                data-kind={item.kind}
                data-priority={item.priority}
              >
                <div className="row-between">
                  <Link href={item.link} data-testid="next-step-title">
                    {item.title}
                  </Link>
                  <span className={priority.className} data-testid="next-step-priority">
                    {priority.label}
                  </span>
                </div>
                <span className="muted small" data-testid="next-step-meta">
                  {KIND_LABELS[item.kind] ?? item.kind} · {item.project_name}
                  {item.deadline_at
                    ? ` · 截止 ${formatTime(item.deadline_at)}`
                    : item.due_date
                      ? ` · 期限 ${item.due_date}`
                      : ""}
                </span>
                <span className="small" data-testid="next-step-rationale">
                  {item.rationale}
                </span>
                <span className="muted small" data-testid="next-step-evidence">
                  依据：
                  {item.evidence
                    .map((ref) => `${EVIDENCE_LABELS[ref.kind] ?? ref.kind}「${ref.name}」`)
                    .join("、")}
                </span>
              </li>
            );
          })}
        </ol>
      )}
      {data.data && data.data.items.length > 0 && (
        <p className="muted small" data-testid="next-steps-note">
          建议由规则根据任务期限、前置任务、里程碑、投稿、写作和阅读数据计算；不自动改动计划，也不保存。
        </p>
      )}
    </section>
  );
}
