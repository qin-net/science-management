"use client";

import { Memories } from "@/components/Memories";
import { PageHead } from "@/components/PageHead";
import { ErrorNotice, Loading } from "@/components/ui";
import { useWorkspace } from "@/components/WorkspaceContext";

export default function MemoriesPage() {
  const { workspace, loading, error, reload } = useWorkspace();

  if (loading) return <Loading />;
  if (error) return <ErrorNotice error={error} onRetry={() => void reload()} />;
  if (!workspace) return <div className="empty">你还没有工作区。</div>;

  return (
    <>
      <PageHead
        eyebrow="MEMORY"
        title="研究记忆"
        description="长期保存的研究偏好、事实与约束；只有你自己能查看，也不会混入团队视图。"
      />
      <Memories key={`memories:${workspace.id}`} workspaceId={workspace.id} />
    </>
  );
}
