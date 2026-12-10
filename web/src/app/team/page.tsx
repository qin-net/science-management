"use client";

import { PageHead } from "@/components/PageHead";
import { TeamHub } from "@/components/TeamHub";
import { ErrorNotice, Loading } from "@/components/ui";
import { useWorkspace } from "@/components/WorkspaceContext";

export default function TeamPage() {
  const { workspace, loading, error, reload } = useWorkspace();

  if (loading) return <Loading />;
  if (error) return <ErrorNotice error={error} onRetry={() => void reload()} />;
  if (!workspace) return <div className="empty">你还没有工作区。</div>;

  return (
    <>
      <PageHead
        eyebrow="COLLABORATION"
        title="团队协作"
        description="项目、组会、成果、资源与成员推荐集中在这里，只聚合当前工作区内共享的内容。"
      />
      <TeamHub key={`team:${workspace.id}`} workspaceId={workspace.id} />
    </>
  );
}
