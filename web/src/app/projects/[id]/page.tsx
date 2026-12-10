"use client";

import { ProjectAllSections } from "@/components/ProjectAllSections";
import { ProjectFrame } from "@/components/ProjectFrame";
import { Activity, ProjectForm } from "@/components/ProjectPanels";
import { ProjectHashRedirect } from "@/components/ProjectHashRedirect";
import { ProjectMaterials } from "@/components/ProjectMaterials";
import { ProjectUpdateSettings } from "@/components/ProjectUpdateSettings";
import { WorkspaceCopilot } from "@/components/WorkspaceCopilot";

// The acceptance build pins the full view at this URL; production opens the focused overview.
const FULL_VIEW = process.env.NEXT_PUBLIC_PROJECT_ENTRY === "full";

export default function ProjectOverviewPage() {
  if (FULL_VIEW) {
    return (
      <ProjectFrame section="all">
        {(context) => <ProjectAllSections {...context} />}
      </ProjectFrame>
    );
  }

  return (
    <ProjectFrame section="">
      {({ project, canWrite, writable, revision, reloadProject }) => (
        <>
          <ProjectHashRedirect projectId={project.id} />
          <WorkspaceCopilot
            key={`copilot:${project.id}`}
            workspaceId={project.workspace_id}
            project={{ id: project.id, name: project.name }}
          />
          <ProjectMaterials
            key={`materials:${project.id}`}
            projectId={project.id}
            canWrite={writable}
            refresh={revision}
          />
          <div className="overview-columns">
            <div className="stack">
              <section className="panel" id="project-information">
                <h2>项目信息</h2>
                {canWrite ? (
                  <ProjectForm project={project} onSaved={reloadProject} />
                ) : (
                  <>
                    <p className="muted">{project.goal || "未填写研究目标"}</p>
                    <p className="muted">{project.background || "未填写研究背景"}</p>
                  </>
                )}
              </section>
              <Activity project={project} />
            </div>
            <div className="stack">
              <ProjectUpdateSettings
                key={`update:${project.id}`}
                projectId={project.id}
                canWrite={writable}
                onChanged={reloadProject}
              />
            </div>
          </div>
        </>
      )}
    </ProjectFrame>
  );
}
