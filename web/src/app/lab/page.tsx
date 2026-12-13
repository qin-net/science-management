"use client";

import { DailyReport } from "@/components/DailyReport";
import { ExperimentProgress } from "@/components/ExperimentProgress";
import { PageHead } from "@/components/PageHead";
import { ErrorNotice, Loading } from "@/components/ui";
import { useWorkspace } from "@/components/WorkspaceContext";

export default function LabPage() {
  const { workspace, loading, error, reload } = useWorkspace();

  if (loading) return <Loading />;
  if (error) return <ErrorNotice error={error} onRetry={() => void reload()} />;
  if (!workspace) return <div className="empty">你还没有工作区。</div>;

  return (
    <>
      <PageHead
        title="科研实验室"
        description="各项目的实验进度和每日日报。"
      />
      <ExperimentProgress
        key={`experiments:${workspace.id}`}
        workspaceId={workspace.id}
      />
      <DailyReport key={`daily:${workspace.id}`} workspaceId={workspace.id} />
    </>
  );
}
