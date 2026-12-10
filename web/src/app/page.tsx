"use client";

import Link from "next/link";

import {
  Activity,
  Basis,
  MyTasks,
  NextMeeting,
  NextSubmission,
  RecentEvents,
  Totals,
} from "@/components/Overview";
import { PageHead } from "@/components/PageHead";
import { ProjectDirectory } from "@/components/ProjectDirectory";
import { NextSteps } from "@/components/NextSteps";
import { WorkspaceCopilot } from "@/components/WorkspaceCopilot";
import { WorkspaceReminders } from "@/components/WorkspaceReminders";
import { ErrorNotice, Loading } from "@/components/ui";
import { useWorkspace } from "@/components/WorkspaceContext";
import { api } from "@/lib/api";
import type { Overview, Workspace } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const ROLE_LABELS = {
  owner: "所有者",
  admin: "管理员",
  member: "成员",
  viewer: "只读",
} as const;

const SHORTCUTS = [
  {
    href: "/analysis",
    title: "科研分析",
    detail: "能力画像、科研 DNA、数字孪生",
    tone: "violet",
  },
  {
    href: "/lab",
    title: "科研实验室",
    detail: "实验进度与 AI 科研日报",
    tone: "green",
  },
  {
    href: "/team",
    title: "团队协作",
    detail: "组会、成果、资源与成员推荐",
    tone: "amber",
  },
  {
    href: "/copilot",
    title: "科研助手",
    detail: "带证据的全局问答与下一步建议",
    tone: "cyan",
  },
];

function Shortcuts() {
  return (
    <section className="panel shortcuts">
      <h2>快速入口</h2>
      <div className="shortcut-list">
        {SHORTCUTS.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            className="shortcut"
            data-tone={item.tone}
          >
            <span className="shortcut-mark" aria-hidden="true" />
            <span className="shortcut-copy">
              <strong>{item.title}</strong>
              <small>{item.detail}</small>
            </span>
            <span className="shortcut-arrow" aria-hidden="true">
              →
            </span>
          </Link>
        ))}
      </div>
    </section>
  );
}

function HomeContent({ workspace }: { workspace: Workspace }) {
  const overview = useResource(
    () => api<Overview>(`/workspaces/${workspace.id}/overview`),
    workspace.id,
  );

  return (
    <>
      <PageHead
        eyebrow="WORKSPACE"
        title={workspace.name}
        description={`${ROLE_LABELS[workspace.role]} · 研究概览与今天要处理的事`}
        actions={
          <Link className="page-action" href="/projects">
            项目一览
            <span aria-hidden="true">→</span>
          </Link>
        }
      />
      {overview.error && (
        <ErrorNotice error={overview.error} onRetry={overview.reload} />
      )}
      {overview.loading && <Loading />}
      {overview.data && (
        <>
          {overview.data.projects.length > 0 && <Totals data={overview.data} />}
          <div className="quick-grid">
            <NextMeeting data={overview.data} />
            <NextSubmission data={overview.data} />
            <MyTasks data={overview.data} />
            <WorkspaceReminders key={workspace.id} workspaceId={workspace.id} />
          </div>
          <div className="overview-columns">
            <div className="stack">
              <Activity data={overview.data} />
              <NextSteps key={`next:${workspace.id}`} workspaceId={workspace.id} />
            </div>
            <div className="stack">
              <RecentEvents data={overview.data} />
              <Basis
                today={overview.data.today}
                taskProgressAt={overview.data.task_progress_at}
              />
              <Shortcuts />
            </div>
          </div>
          <WorkspaceCopilot
            key={`copilot:${workspace.id}`}
            workspaceId={workspace.id}
          />
        </>
      )}
      <ProjectDirectory workspace={workspace} />
    </>
  );
}

export default function HomePage() {
  const { workspace, loading, error, reload } = useWorkspace();

  if (loading) return <Loading />;
  if (error) return <ErrorNotice error={error} onRetry={() => void reload()} />;
  if (!workspace) {
    return <div className="empty">你还没有工作区。</div>;
  }
  return <HomeContent key={workspace.id} workspace={workspace} />;
}
