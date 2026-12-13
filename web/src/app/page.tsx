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

function HomeContent({ workspace }: { workspace: Workspace }) {
  const overview = useResource(
    () => api<Overview>(`/workspaces/${workspace.id}/overview`),
    workspace.id,
  );

  return (
    <>
      <PageHead
        title={workspace.name}
        description={ROLE_LABELS[workspace.role]}
        actions={
          <Link className="page-action" href="/projects">
            全部项目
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
            </div>
          </div>
        </>
      )}
      <ProjectDirectory workspace={workspace} />
      {overview.data && (
        <WorkspaceCopilot
          key={`copilot:${workspace.id}`}
          workspaceId={workspace.id}
        />
      )}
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
