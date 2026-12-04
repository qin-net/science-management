"use client";

// TEAM-01 dedicated lab view. Local types only: web/src/lib/types.ts is outside this slice.
// Every number comes from the server's stored rows; this panel makes no model call.

import Link from "next/link";
import { useState } from "react";

import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { useResource } from "@/lib/useResource";

type ResearchRole = "student" | "advisor" | "admin" | "owner" | "external";
type Status = "active" | "archived";

const ROLE_LABELS: Record<ResearchRole, string> = {
  student: "学生",
  advisor: "导师",
  admin: "管理员",
  owner: "负责人",
  external: "外部协作者",
};
const CAPABILITY_LABELS: Record<string, string> = {
  view: "查看",
  edit: "编辑",
  run: "运行",
  share: "分享",
  manage: "管理",
};

type LabMember = {
  user_id: string;
  display_name: string;
  email: string;
  role: string;
  research_role: ResearchRole;
  capabilities: string[];
  expires_at: string | null;
  expired: boolean;
  is_active: boolean;
  open_tasks: number;
  open_experiments: number;
};

type LabActivity = {
  event_id: string;
  event_type: string;
  label: string;
  title: string | null;
  project_id: string;
  project_name: string;
  project_status: Status;
  actor_id: string | null;
  actor_name: string;
  object_type: string;
  object_id: string;
  href: string;
  created_at: string;
};

type LabViewData = {
  workspace: { id: string; name: string };
  generated_at: string;
  summary: {
    members: number;
    active_members: number;
    external_members: number;
    expired_members: number;
    projects: number;
    active_projects: number;
    archived_projects: number;
    open_tasks: number;
    open_experiments: number;
  };
  members: LabMember[];
  members_truncated: boolean;
  projects: {
    total: number;
    active: number;
    archived: number;
    items: {
      id: string;
      name: string;
      status: Status;
      updated_at: string;
      read_only: boolean;
      href: string;
    }[];
    truncated: boolean;
  };
  shared_resources: {
    papers: number;
    datasets: number;
    environments: number;
    artifacts: number;
    manuscripts: number;
    meetings: number;
  };
  recent_activity: LabActivity[];
  recent_activity_limit: number;
  recent_activity_truncated: boolean;
  privacy_note: string;
};

type AdminConfig = { enabled: boolean };

function StatusBadge({ status }: { status: Status }) {
  return (
    <span className={`badge ${status === "archived" ? "cancelled" : "queued"}`}>
      {status === "archived" ? "已归档" : "进行中"}
    </span>
  );
}

export function LabView({ workspaceId }: { workspaceId: string }) {
  const endpoint = `/workspaces/${workspaceId}/lab-view?recent_limit=20`;
  const view = useResource(() => api<LabViewData>(endpoint), endpoint);
  const admin = useResource(() => api<AdminConfig>("/auth/admin/config"), "admin-config");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [adminError, setAdminError] = useState<ApiFailure | null>(null);

  async function toggleAccount(member: LabMember) {
    if (busyId) return;
    setBusyId(member.user_id);
    setAdminError(null);
    try {
      await sendJson(
        `/auth/admin/users/${member.user_id}/${member.is_active ? "disable" : "enable"}`,
        "POST",
        {},
      );
      await view.reload();
    } catch (failure) {
      setAdminError(failure as ApiFailure);
    } finally {
      setBusyId(null);
    }
  }

  return (
    <section className="panel stack" aria-label="实验室视图" data-testid="lab-view">
      <h2>实验室视图</h2>
      <p className="muted small" data-testid="lab-view-privacy">
        {view.data?.privacy_note ??
          "只聚合本工作区内共享的成员、项目、资源与最近活动；归档项目只读，不读取私人内容。"}
      </p>
      {view.loading && <Loading label="正在加载实验室视图…" />}
      {view.error && <ErrorNotice error={view.error} onRetry={view.reload} />}
      {adminError && <ErrorNotice error={adminError} />}
      {view.data && (
        <div className="stack" data-testid="lab-view-content">
          <div className="row-between">
            <h3>{view.data.workspace.name}</h3>
            <span className="muted small" data-testid="lab-view-generated">
              生成于 {formatTime(view.data.generated_at)}
            </span>
          </div>
          <p className="small" data-testid="lab-view-summary">
            成员 {view.data.summary.members}（有效 {view.data.summary.active_members}，外部{" "}
            {view.data.summary.external_members}）· 项目 {view.data.summary.projects}（进行中{" "}
            {view.data.summary.active_projects}，已归档 {view.data.summary.archived_projects}）·
            未完成任务 {view.data.summary.open_tasks} · 运行中实验{" "}
            {view.data.summary.open_experiments}
          </p>

          <div className="stack">
            <h3>成员与负载</h3>
            {view.data.members.length === 0 ? (
              <div className="empty" data-testid="lab-view-members-empty">
                这个工作区还没有成员。
              </div>
            ) : (
              <ul className="list">
                {view.data.members.map((member) => (
                  <li className="list-item" key={member.user_id} data-testid="lab-view-member">
                    <div className="row-between">
                      <strong>{member.display_name}</strong>
                      <span className="muted small">{member.email}</span>
                    </div>
                    <div className="row">
                      <span className="badge queued">
                        {ROLE_LABELS[member.research_role] ?? member.research_role}
                      </span>
                      {member.capabilities.map((capability) => (
                        <span className="badge" key={capability}>
                          {CAPABILITY_LABELS[capability] ?? capability}
                        </span>
                      ))}
                      {member.expired && <span className="badge cancelled">已过期</span>}
                      {!member.is_active && <span className="badge cancelled">账号已停用</span>}
                    </div>
                    <span className="muted small" data-testid="lab-view-member-load">
                      未完成任务 {member.open_tasks} · 运行中实验 {member.open_experiments}
                      {member.expires_at ? ` · 有效期至 ${formatTime(member.expires_at)}` : ""}
                    </span>
                    {admin.data?.enabled && (
                      <button
                        type="button"
                        disabled={busyId === member.user_id}
                        onClick={() => void toggleAccount(member)}
                      >
                        {member.is_active ? "停用账号" : "启用账号"}
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {view.data.members_truncated && (
              <p className="muted small">成员较多，只显示前 500 位。</p>
            )}
          </div>

          <div className="stack">
            <h3>项目状态</h3>
            {view.data.projects.items.length === 0 ? (
              <div className="empty" data-testid="lab-view-projects-empty">
                这个工作区还没有项目。
              </div>
            ) : (
              <ul className="list">
                {view.data.projects.items.map((project) => (
                  <li className="list-item" key={project.id} data-testid="lab-view-project">
                    <div className="row-between">
                      <Link href={project.href}>{project.name}</Link>
                      <StatusBadge status={project.status} />
                    </div>
                    <span className="muted small">
                      更新于 {formatTime(project.updated_at)}
                      {project.read_only ? " · 只读" : ""}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {view.data.projects.truncated && (
              <p className="muted small">项目较多，列表只显示最近 50 个。</p>
            )}
          </div>

          <div className="stack">
            <h3>共享资源</h3>
            <p className="small" data-testid="lab-view-resources">
              文献 {view.data.shared_resources.papers} · 数据集 {view.data.shared_resources.datasets} ·
              环境 {view.data.shared_resources.environments} · 结果附件{" "}
              {view.data.shared_resources.artifacts} · 稿件{" "}
              {view.data.shared_resources.manuscripts} · 组会{" "}
              {view.data.shared_resources.meetings}
            </p>
          </div>

          <div className="stack">
            <h3>最近活动</h3>
            {view.data.recent_activity.length === 0 ? (
              <div className="empty" data-testid="lab-view-activity-empty">
                还没有共享的项目活动。
              </div>
            ) : (
              <ul className="list">
                {view.data.recent_activity.map((item) => (
                  <li className="list-item" key={item.event_id} data-testid="lab-view-activity">
                    <div className="row-between">
                      <Link href={item.href}>
                        {item.label}
                        {item.title ? ` · ${item.title}` : ""}
                      </Link>
                      <StatusBadge status={item.project_status} />
                    </div>
                    <span className="muted small">
                      {item.project_name} · {item.actor_name}
                    </span>
                    <time className="muted small" dateTime={item.created_at}>
                      {formatTime(item.created_at)}
                    </time>
                  </li>
                ))}
              </ul>
            )}
            {view.data.recent_activity_truncated && (
              <p className="muted small">
                活动较多，只显示最近 {view.data.recent_activity_limit} 条。
              </p>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
