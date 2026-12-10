"use client";

import { NextSteps } from "@/components/NextSteps";
import { PageHead } from "@/components/PageHead";
import { WorkspaceCopilot } from "@/components/WorkspaceCopilot";
import { ErrorNotice, Loading } from "@/components/ui";
import { useWorkspace } from "@/components/WorkspaceContext";

export default function CopilotPage() {
  const { workspace, loading, error, reload } = useWorkspace();

  if (loading) return <Loading />;
  if (error) return <ErrorNotice error={error} onRetry={() => void reload()} />;
  if (!workspace) return <div className="empty">你还没有工作区。</div>;

  return (
    <>
      <PageHead
        eyebrow="ASSISTANT"
        title="科研助手"
        description="基于工作区内已记录的项目、文献、任务与组会回答，每个结论都附带可核对的依据。"
      />
      <WorkspaceCopilot
        key={`copilot:${workspace.id}`}
        workspaceId={workspace.id}
      />
      <NextSteps key={`next:${workspace.id}`} workspaceId={workspace.id} />
    </>
  );
}
