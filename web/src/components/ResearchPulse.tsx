"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { useResource } from "@/lib/useResource";

type Severity = "critical" | "warning" | "info";
type PulseKind = "risk" | "opportunity";
type EvidenceKind =
  | "task"
  | "milestone"
  | "submission"
  | "experiment_run"
  | "project"
  | "paper_version"
  | "manuscript"
  | "experiment_input";

type Evidence = {
  kind: EvidenceKind;
  id: string;
  name: string;
  status: string | null;
  link: string;
  at: string | null;
};

type PulseItem = {
  id: string;
  rule_id: string;
  kind: PulseKind;
  severity: Severity;
  project_id: string;
  project_name: string;
  project_link: string;
  message_zh: string;
  count: number;
  window_days: number | null;
  threshold: number | null;
  today: string;
  facts: Record<string, string | number | null>;
  evidence: Evidence[];
};

type PulseData = {
  generated_at: string;
  today: string;
  cap: number;
  truncated: boolean;
  items: PulseItem[];
  empty_reason: "no_active_projects" | "no_signals" | null;
};

type Explanation = {
  item_id: string;
  rule_id: string;
  explanation: string;
  source: "model" | "fallback";
  model: string | null;
  why_fallback: "model_not_configured" | "model_failed" | "invalid_output" | null;
};

type Feedback = "helpful" | "unhelpful" | "dismissed";

const SEVERITY: Record<Severity, { label: string; className: string }> = {
  critical: { label: "严重", className: "badge failed" },
  warning: { label: "提醒", className: "badge queued" },
  info: { label: "提示", className: "badge cancelled" },
};

const RULE_LABELS: Record<string, string> = {
  overdue_tasks: "任务逾期",
  overdue_milestones: "里程碑逾期",
  repeated_experiment_failures: "实验连续失败",
  stalled_project: "项目停滞",
  submission_due_soon: "投稿临近",
  workload_spike: "工作量集中",
  reading_momentum: "阅读推进",
  manuscript_submission_window: "稿件可投稿",
  reusable_dataset: "可复用数据集",
};

const KIND_LABELS: Record<PulseKind, string> = {
  risk: "风险",
  opportunity: "机会",
};

const FACT_LABELS: Record<string, string> = {
  overdue_tasks: "逾期任务",
  overdue_milestones: "逾期里程碑",
  failed_runs: "失败运行",
  window_days: "窗口（天）",
  threshold: "阈值",
  today: "UTC 日期",
  earliest_due_date: "最早期限",
  latest_failed_at: "最近失败",
  last_activity_at: "最近活动",
  days_since_activity: "停滞天数",
  due_soon_submissions: "临期投稿",
  days_left: "剩余天数",
  earliest_deadline_at: "最早截止",
  open_tasks_created: "新建未完成任务",
  read_versions: "已读论文",
  latest_read_at: "最近标记",
  manuscripts: "稿件",
  due_submissions: "临期投稿",
  reusable_datasets: "可复用数据集",
};

const EVIDENCE_LABELS: Record<EvidenceKind, string> = {
  task: "任务",
  milestone: "里程碑",
  submission: "投稿",
  experiment_run: "实验运行",
  project: "项目",
  paper_version: "论文版本",
  manuscript: "稿件",
  experiment_input: "实验输入",
};

function storageKey(workspaceId: string): string {
  return `research-pulse-feedback:${workspaceId}`;
}

function readFeedback(workspaceId: string): Record<string, Feedback> {
  try {
    const raw = window.sessionStorage.getItem(storageKey(workspaceId));
    return raw ? (JSON.parse(raw) as Record<string, Feedback>) : {};
  } catch {
    // A browser that blocks storage simply gets in-memory feedback for this page render.
    return {};
  }
}

export function ResearchPulse({ workspaceId }: { workspaceId: string }) {
  const endpoint = `/workspaces/${workspaceId}/research-pulse`;
  const data = useResource(() => api<PulseData>(endpoint), endpoint);
  const [feedback, setFeedback] = useState<Record<string, Feedback>>({});
  const [explanations, setExplanations] = useState<Record<string, Explanation>>({});
  const [explaining, setExplaining] = useState<string | null>(null);
  const [explainErrors, setExplainErrors] = useState<Record<string, string>>({});

  useEffect(() => {
    setFeedback(readFeedback(workspaceId));
    setExplanations({});
    setExplainErrors({});
  }, [workspaceId]);

  function mark(itemId: string, value: Feedback) {
    const next = { ...feedback, [itemId]: value };
    setFeedback(next);
    try {
      window.sessionStorage.setItem(storageKey(workspaceId), JSON.stringify(next));
    } catch {
      // Session storage is a convenience only; the in-memory state above already applied.
    }
  }

  async function explain(itemId: string) {
    setExplaining(itemId);
    setExplainErrors((current) => {
      const next = { ...current };
      delete next[itemId];
      return next;
    });
    try {
      const result = await sendJson<Explanation>(
        `/workspaces/${workspaceId}/research-pulse/explain`,
        "POST",
        { item_id: itemId },
      );
      setExplanations((current) => ({ ...current, [itemId]: result }));
    } catch (failure) {
      setExplainErrors((current) => ({
        ...current,
        [itemId]: failure instanceof ApiFailure ? failure.message : "解释生成失败",
      }));
    } finally {
      setExplaining(null);
    }
  }

  const items = data.data?.items ?? [];
  const visible = items.filter((item) => feedback[item.id] !== "dismissed");
  const risks = visible.filter((item) => item.kind !== "opportunity");
  const opportunities = visible.filter((item) => item.kind === "opportunity");

  function renderItem(item: PulseItem) {
    const severity = SEVERITY[item.severity] ?? SEVERITY.info;
    const explanation = explanations[item.id];
    const feedbackValue = feedback[item.id];
    return (
      <li
        className="list-item stack"
        key={item.id}
        data-testid="pulse-item"
        data-rule={item.rule_id}
        data-kind={item.kind}
        data-severity={item.severity}
        data-item-id={item.id}
      >
        <div className="row-between">
          <span
            className={item.kind === "opportunity" ? "badge succeeded" : severity.className}
            data-testid="pulse-severity"
          >
            {KIND_LABELS[item.kind] ?? item.kind} · {severity.label} ·{" "}
            {RULE_LABELS[item.rule_id] ?? item.rule_id}
          </span>
          <Link href={item.project_link} data-testid="pulse-project">
            {item.project_name}
          </Link>
        </div>
        <span className="small" data-testid="pulse-message">
          {item.message_zh}
        </span>
        <span className="muted small" data-testid="pulse-facts">
          计算事实：
          {Object.entries(item.facts)
            .filter(([, value]) => value !== null)
            .map(([key, value]) => `${FACT_LABELS[key] ?? key} ${String(value)}`)
            .join(" · ")}
          （UTC）
        </span>
        <span className="muted small" data-testid="pulse-evidence">
          证据：
          {item.evidence.map((ref, index) => (
            <span key={`${ref.kind}:${ref.id}`}>
              {index > 0 ? "、" : ""}
              <Link href={ref.link}>
                {EVIDENCE_LABELS[ref.kind] ?? ref.kind}「{ref.name}」
              </Link>
            </span>
          ))}
        </span>
        <div className="row-between">
          <div className="row">
            {!explanation && (
              <button
                data-testid="pulse-explain"
                onClick={() => void explain(item.id)}
                disabled={explaining === item.id}
              >
                {explaining === item.id ? "生成中…" : "AI 解释"}
              </button>
            )}
            <button
              data-testid="pulse-feedback-helpful"
              aria-pressed={feedbackValue === "helpful"}
              onClick={() => mark(item.id, "helpful")}
            >
              有帮助
            </button>
            <button
              data-testid="pulse-feedback-unhelpful"
              aria-pressed={feedbackValue === "unhelpful"}
              onClick={() => mark(item.id, "unhelpful")}
            >
              没帮助
            </button>
            <button
              data-testid="pulse-feedback-dismiss"
              onClick={() => mark(item.id, "dismissed")}
            >
              忽略
            </button>
          </div>
          {feedbackValue && feedbackValue !== "dismissed" && (
            <span className="muted small" data-testid="pulse-feedback-state">
              {feedbackValue === "helpful" ? "已标记有帮助" : "已标记没帮助"}（仅本会话）
            </span>
          )}
        </div>
        {explainErrors[item.id] && (
          <div className="notice error" data-testid="pulse-explain-error">
            {explainErrors[item.id]}
          </div>
        )}
        {explanation && (
          <div
            className="small"
            data-testid="pulse-explanation"
            data-source={explanation.source}
          >
            <strong>{explanation.source === "model" ? "AI 解释" : "规则解释"}</strong>
            <span> · {explanation.explanation}</span>
            {explanation.source === "fallback" && (
              <span className="muted"> （模型未配置、不可用或输出未通过校验）</span>
            )}
          </div>
        )}
      </li>
    );
  }

  return (
    <section className="panel stack" data-testid="research-pulse" aria-label="Research Pulse 风险与提醒">
      <div className="row-between">
        <h2>Research Pulse</h2>
        {data.data && items.length > 0 && (
          <span className="muted small" data-testid="research-pulse-count">
            规则命中 {items.length} 项
            {data.data.truncated ? `（最多显示 ${data.data.cap} 项）` : ""}
          </span>
        )}
      </div>
      {data.loading && <Loading />}
      {data.error && <ErrorNotice error={data.error} onRetry={data.reload} />}
      {data.data && items.length === 0 && (
        <div className="empty" data-testid="pulse-empty">
          {data.data.empty_reason === "no_active_projects"
            ? "没有进行中的项目，暂无可计算的提醒。"
            : "规则没有发现需要提醒的风险信号。"}
        </div>
      )}
      {data.data && items.length > 0 && visible.length === 0 && (
        <div className="empty" data-testid="pulse-empty">
          全部提醒已忽略（仅本会话，刷新页面数据仍会重新计算）。
        </div>
      )}
      {risks.length > 0 && (
        <div className="stack" data-testid="pulse-risks-section">
          <h3>风险</h3>
          <ul className="list" data-testid="pulse-list">
            {risks.map(renderItem)}
          </ul>
        </div>
      )}
      {opportunities.length > 0 && (
        <div className="stack" data-testid="pulse-opportunities-section">
          <h3>机会</h3>
          <ul className="list" data-testid="pulse-opportunities">
            {opportunities.map(renderItem)}
          </ul>
        </div>
      )}
      <p className="muted small" data-testid="pulse-note">
        提醒由确定性规则根据任务、里程碑、投稿和实验记录计算；生成解释时才可选调用模型，模型不会改写事实。
        反馈（有帮助/没帮助/忽略）仅保存在当前浏览器会话，不会上传服务器，也不会改变接口返回的证据。
      </p>
    </section>
  );
}
