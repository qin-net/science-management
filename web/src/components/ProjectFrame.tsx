"use client";

import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import { type ReactNode, useEffect, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { useWorkspace } from "@/components/WorkspaceContext";
import { api } from "@/lib/api";
import type { Project, Workspace } from "@/lib/types";
import { useResource } from "@/lib/useResource";

export const PROJECT_SECTIONS = [
  { slug: "", label: "概览" },
  { slug: "planning", label: "计划与任务" },
  { slug: "literature", label: "文献" },
  { slug: "experiments", label: "实验" },
  { slug: "meetings", label: "组会与成果" },
  { slug: "insights", label: "洞察" },
  { slug: "team", label: "团队" },
  { slug: "all", label: "全部" },
] as const;

export type ProjectSectionSlug = (typeof PROJECT_SECTIONS)[number]["slug"];

export type ProjectContext = {
  project: Project;
  workspace: Workspace | undefined;
  canWrite: boolean;
  /** Owner/admin/member on an active (not archived) project. */
  writable: boolean;
  /** Bumped when papers or notes change so dependent panels can refetch. */
  revision: number;
  bumpRevision: () => void;
  reloadProject: () => Promise<void>;
};

export function ProjectFrame({
  section,
  children,
}: {
  section: ProjectSectionSlug;
  children: (context: ProjectContext) => ReactNode;
}) {
  const { id } = useParams<{ id: string }>();
  const pathname = usePathname();
  const project = useResource(() => api<Project>(`/projects/${id}`), id);
  const workspaces = useResource(() => api<Workspace[]>("/workspaces"), "workspaces");
  const { select, workspace: selectedWorkspace } = useWorkspace();
  const workspace = workspaces.data?.find(
    (item) => item.id === project.data?.workspace_id,
  );
  const canWrite = workspace !== undefined && workspace.role !== "viewer";
  const [revision, setRevision] = useState(0);
  const bumpRevision = () => setRevision((value) => value + 1);
  const projectWorkspaceId = project.data?.workspace_id;

  // Opening a project from another workspace keeps the shell's workspace switch in sync.
  useEffect(() => {
    if (projectWorkspaceId && selectedWorkspace?.id !== projectWorkspaceId) {
      select(projectWorkspaceId);
    }
  }, [projectWorkspaceId, selectedWorkspace?.id, select]);

  if (project.loading) return <Loading />;
  if (project.error?.status === 404) {
    return (
      <div className="empty" data-testid="not-found">
        项目不存在，或你无权访问。
      </div>
    );
  }
  if (project.error) {
    return <ErrorNotice error={project.error} onRetry={project.reload} />;
  }
  if (!project.data) return null;

  const base = `/projects/${project.data.id}`;
  const writable = canWrite && project.data.status === "active";
  const context: ProjectContext = {
    project: project.data,
    workspace,
    canWrite,
    writable,
    revision,
    bumpRevision,
    reloadProject: project.reload,
  };

  return (
    <>
      <div className="project-head">
        <div className="row">
          <h1>{project.data.name}</h1>
          {project.data.status === "archived" && (
            <span className="badge cancelled" data-testid="project-archived">已归档，只读</span>
          )}
        </div>
        {project.data.goal && <p className="muted project-goal">{project.data.goal}</p>}
      </div>
      <nav className="project-tabs" aria-label="项目分区">
        {PROJECT_SECTIONS.map((item) => {
          const href = item.slug ? `${base}/${item.slug}` : base;
          const active =
            item.slug === ""
              ? pathname === base
              : pathname === href || pathname.startsWith(`${href}/`);
          return (
            <Link
              key={item.slug || "overview"}
              href={href}
              className="project-tab"
              aria-current={active ? "page" : undefined}
            >
              {item.label}
            </Link>
          );
        })}
      </nav>
      <div className="project-section" data-section={section}>
        {children(context)}
      </div>
    </>
  );
}
