"use client";

import { type FormEvent, useEffect, useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type {
  ProjectUpdateAction,
  ProjectUpdatePolicy,
  ProjectUpdateProposal,
  ProjectUpdateProposals,
  ProjectUpdateResult,
  ProjectUpdateSettings,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const ACTION_LABELS: Record<ProjectUpdateAction, string> = {
  update_summary: "更新摘要",
  refresh_statistics: "刷新统计",
  create_tasks: "创建任务",
  update_goal: "修改研究目标",
  start_paid_experiment: "启动付费实验",
  widen_sharing: "扩大共享范围",
  archive_project: "归档项目",
  delete_project: "删除项目",
};

const STATUS_LABELS: Record<ProjectUpdateProposal["status"], string> = {
  pending_confirmation: "待确认",
  confirmed: "已确认",
  rejected: "已拒绝",
  expired: "已过期",
};

const RESTRICTED = ["goal", "sharing", "paid_experiment", "archive", "delete"] as const;

function fieldText(value: unknown): string {
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.map(fieldText).join("、");
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return Object.entries(record)
      .map(([key, item]) => `${key}: ${fieldText(item)}`)
      .join("；");
  }
  return value == null ? "" : String(value);
}

function proposalSummary(proposal: ProjectUpdateProposal): string {
  const fields = proposal.proposed_fields;
  if (proposal.action === "update_goal") return `新目标：${fieldText(fields.goal)}`;
  if (proposal.action === "widen_sharing") return `共享范围：${fieldText(fields.sharing_scope)}`;
  if (proposal.action === "start_paid_experiment") {
    return `实验：${fieldText(fields.experiment)}`;
  }
  if (proposal.action === "create_tasks") {
    const tasks = Array.isArray(fields.tasks) ? fields.tasks : [];
    return `将创建 ${tasks.length} 个任务：${fieldText(tasks)}`;
  }
  if (proposal.action === "update_summary") {
    return `摘要：${fieldText(fields.summary || fields.description)}`;
  }
  return "该动作不会自动执行，详见下方说明。";
}

function ProposalItem({
  proposal,
  projectId,
  version,
  canWrite,
  onChanged,
}: {
  proposal: ProjectUpdateProposal;
  projectId: string;
  version: number;
  canWrite: boolean;
  onChanged: () => Promise<void>;
}) {
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = proposal.status === "pending_confirmation";

  async function decide(kind: "confirm" | "reject") {
    setError(null);
    setBusy(true);
    try {
      if (kind === "confirm") {
        await sendJson<ProjectUpdateResult>(
          `/projects/${projectId}/update-proposals/${proposal.id}/confirm`,
          "POST",
          { expected_version: version },
        );
      } else {
        await sendJson(
          `/projects/${projectId}/update-proposals/${proposal.id}/reject`,
          "POST",
          { reason: "在项目更新面板中拒绝" },
        );
      }
      await onChanged();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li
      className="list-item stack"
      data-testid="project-update-proposal"
      data-action={proposal.action}
      data-status={proposal.status}
    >
      <div className="row-between">
        <strong>{ACTION_LABELS[proposal.action]}</strong>
        <span className={`badge ${pending ? "queued" : "cancelled"}`}>
          {STATUS_LABELS[proposal.status]}
        </span>
      </div>
      <span className="muted small" data-testid="project-update-proposal-summary">
        {proposalSummary(proposal)}
      </span>
      <span className="muted small">
        由 {proposal.requested_by_name ?? "未知成员"} 于 {formatTime(proposal.created_at)} 提出
        {pending && `，${formatTime(proposal.expires_at)} 前有效`}
        {proposal.decision_reason && ` · 原因：${proposal.decision_reason}`}
      </span>
      {proposal.effect_zh && (
        <span className="muted small" data-testid="project-update-proposal-effect">
          {proposal.effect_zh}
        </span>
      )}
      {error && <ErrorNotice error={error} />}
      {canWrite && pending && (
        <div className="row">
          <button
            className="primary"
            data-testid="project-update-proposal-confirm"
            disabled={busy}
            onClick={() => void decide("confirm")}
          >
            确认
          </button>
          <button
            data-testid="project-update-proposal-reject"
            disabled={busy}
            onClick={() => void decide("reject")}
          >
            拒绝
          </button>
        </div>
      )}
    </li>
  );
}

export function ProjectUpdateSettings({
  projectId,
  canWrite,
  onChanged,
}: {
  projectId: string;
  canWrite: boolean;
  onChanged: () => Promise<void>;
}) {
  const settings = useResource(
    () => api<ProjectUpdateSettings>(`/projects/${projectId}/update-settings`),
    projectId,
  );
  const PAGE = 50;
  const [proposalOffset, setProposalOffset] = useState(0);
  const [proposalItems, setProposalItems] = useState<ProjectUpdateProposal[]>([]);
  const proposals = useResource(
    () =>
      api<ProjectUpdateProposals>(
        `/projects/${projectId}/update-proposals?status=pending_confirmation&limit=${PAGE}&offset=${proposalOffset}`,
      ),
    `${projectId}:${proposalOffset}`,
  );
  useEffect(() => {
    if (!proposals.data) return;
    setProposalItems((previous) => {
      if (proposalOffset === 0) return proposals.data!.items;
      const seen = new Set(previous.map((item) => item.id));
      return [...previous, ...proposals.data!.items.filter((item) => !seen.has(item.id))];
    });
  }, [proposals.data, proposalOffset]);
  useEffect(() => {
    setProposalOffset(0);
  }, [projectId]);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(action: () => Promise<string>) {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      setNotice(await action());
      await settings.reload();
      if (proposalOffset === 0) await proposals.reload();
      else setProposalOffset(0);
      await onChanged();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  function saveSummary(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!settings.data) return;
    const form = new FormData(event.currentTarget);
    void run(async () => {
      const result = await sendJson<ProjectUpdateResult>(
        `/projects/${projectId}/updates`,
        "POST",
        {
          action: "update_summary",
          expected_version: settings.data!.project_version,
          summary: form.get("summary"),
          description: form.get("description"),
        },
      );
      return result.applied ? "摘要已保存。" : result.message_zh;
    });
  }

  function savePolicy(
    autoSummary: boolean,
    autoTasks: boolean,
    event: FormEvent<HTMLFormElement>,
  ) {
    event.preventDefault();
    if (!settings.data) return;
    const form = new FormData(event.currentTarget);
    const checkedSummary =
      form.get("auto_summary") !== null ? form.get("auto_summary") === "on" : autoSummary;
    const checkedTasks =
      form.get("auto_tasks") !== null ? form.get("auto_tasks") === "on" : autoTasks;
    void run(async () => {
      await sendJson<ProjectUpdateSettings>(`/projects/${projectId}/update-policy`, "PUT", {
        expected_version: settings.data!.project_version,
        auto_summary: checkedSummary,
        auto_tasks: checkedTasks,
        require_confirmation: [...RESTRICTED],
      });
      return "授权策略已保存。";
    });
  }

  const data = settings.data;
  const policy: ProjectUpdatePolicy | undefined = data?.update_policy;
  const readOnly = data?.read_only ?? false;

  return (
    <section className="panel stack" id="project-update" data-testid="project-update">
      <div className="row-between">
        <div className="row">
          <h2>项目更新与授权</h2>
          {data?.policy_default && <span className="badge queued">保守默认策略</span>}
          {readOnly && <span className="badge cancelled">已归档，只读</span>}
        </div>
        <button
          onClick={() => {
            void settings.reload();
            void proposals.reload();
          }}
        >
          刷新
        </button>
      </div>

      <p className="muted small">
        摘要和统计可直接更新；修改目标、付费实验、扩大共享、归档或删除只会生成待确认提议。
        任务创建遵循下方授权策略；每个任务使用客户端幂等键，重试不会重复创建。
      </p>

      {settings.loading && <Loading />}
      {settings.error && <ErrorNotice error={settings.error} onRetry={settings.reload} />}

      {data && (
        <>
          <form className="stack" onSubmit={saveSummary} key={`summary:${data.updated_at}`}>
            <label>
              项目摘要
              <textarea
                name="summary"
                data-testid="project-update-summary"
                defaultValue={data.summary}
                maxLength={2000}
                rows={3}
                disabled={!canWrite || readOnly}
              />
            </label>
            <label>
              补充说明
              <textarea
                name="description"
                data-testid="project-update-description"
                defaultValue={data.description}
                maxLength={20000}
                rows={4}
                disabled={!canWrite || readOnly}
              />
            </label>
            <div className="row">
              <button
                className="primary"
                data-testid="project-update-save-summary"
                disabled={!canWrite || readOnly || busy}
              >
                保存摘要
              </button>
              {data.policy_default && (
                <span className="muted small">
                  尚无项目级策略，当前使用保守默认值。
                </span>
              )}
            </div>
          </form>

          {policy && (
            <form
              className="stack"
              onSubmit={(event) =>
                savePolicy(policy.auto_summary, policy.auto_tasks, event)
              }
              key={`policy:${data.project_version}:${policy.auto_summary}:${policy.auto_tasks}`}
            >
              <h3>授权策略</h3>
              <label className="row">
                <input
                  type="checkbox"
                  name="auto_summary"
                  data-testid="project-update-auto-summary"
                  defaultChecked={policy.auto_summary}
                  disabled={!canWrite || readOnly}
                />
                摘要更新可直接执行
              </label>
              <label className="row">
                <input
                  type="checkbox"
                  name="auto_tasks"
                  data-testid="project-update-auto-tasks"
                  defaultChecked={policy.auto_tasks}
                  disabled={!canWrite || readOnly}
                />
                信息完整时可直接创建任务
              </label>
              <p className="muted small">
                以下动作始终需要人工确认，不能通过策略改为自动执行：
                改研究目标、付费实验、扩大共享范围、归档、删除。
              </p>
              <div className="row">
                <button
                  data-testid="project-update-save-policy"
                  disabled={!canWrite || readOnly || busy}
                >
                  保存策略
                </button>
              </div>
            </form>
          )}

          {error && <ErrorNotice error={error} />}
          {notice && (
            <span className="muted small" role="status" data-testid="project-update-notice">
              {notice}
            </span>
          )}
        </>
      )}

      <div className="stack" data-testid="project-update-proposals">
        <h3>待确认提议</h3>
        {proposals.loading && <Loading />}
        {proposals.error && (
          <ErrorNotice error={proposals.error} onRetry={proposals.reload} />
        )}
        {proposals.data && proposalItems.length === 0 && (
          <div className="empty" data-testid="project-update-proposals-empty">
            没有待确认的提议。
          </div>
        )}
        <ul className="list">
          {proposalItems.map((proposal) => (
            <ProposalItem
              key={proposal.id}
              proposal={proposal}
              projectId={projectId}
              version={data?.project_version ?? 1}
              canWrite={canWrite && !readOnly}
              onChanged={async () => {
                await settings.reload();
                if (proposalOffset === 0) await proposals.reload();
                else setProposalOffset(0);
                await onChanged();
              }}
            />
          ))}
        </ul>
        {proposals.data && proposals.data.total > proposalItems.length && (
          <div className="row small" data-testid="project-update-proposals-truncated">
            <span className="muted">
              已显示 {proposalItems.length} / {proposals.data.total} 条待确认提议。
            </span>
            <button
              type="button"
              data-testid="project-update-proposals-load-more"
              disabled={proposals.loading}
              onClick={() => setProposalOffset(proposalItems.length)}
            >
              {proposals.loading ? "加载中…" : "加载更多"}
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
