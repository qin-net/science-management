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
        title="研究记忆"
        description="长期保存的研究偏好、事实和约束，只有你自己能看到。"
      />
      <Memories key={`memories:${workspace.id}`} workspaceId={workspace.id} />
    </>
  );
}
