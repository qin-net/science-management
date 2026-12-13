"use client";

import Link from "next/link";

import { PageHead } from "@/components/PageHead";
import { ProjectDirectory } from "@/components/ProjectDirectory";
import { ErrorNotice, Loading } from "@/components/ui";
import { useWorkspace } from "@/components/WorkspaceContext";

export default function ProjectsPage() {
  const { workspace, loading, error, reload } = useWorkspace();

  if (loading) return <Loading />;
  if (error) return <ErrorNotice error={error} onRetry={() => void reload()} />;
  if (!workspace) return <div className="empty">你还没有工作区。</div>;

  return (
    <>
      <PageHead
        title="研究项目"
        description="每个项目有自己的文献、任务、组会和实验记录。"
        actions={
          <Link className="page-action" href="/time-machine">
            时间机器
          </Link>
        }
      />
      <ProjectDirectory workspace={workspace} showTotals />
    </>
  );
}
