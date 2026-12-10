"use client";

import { Milestones } from "@/components/Milestones";
import { Notes } from "@/components/Notes";
import { ProjectFrame } from "@/components/ProjectFrame";
import { ProjectPlanning } from "@/components/ProjectPlanning";
import { ResearchQuestions } from "@/components/ResearchQuestions";
import { Tasks } from "@/components/Tasks";

export default function ProjectPlanningPage() {
  return (
    <ProjectFrame section="planning">
      {({ project, writable, revision, bumpRevision }) => (
        <>
          <ProjectPlanning
            key={`planning:${project.id}`}
            projectId={project.id}
            canWrite={writable}
          />
          <div className="grid-2">
            <div className="stack">
              <Tasks
                projectId={project.id}
                workspaceId={project.workspace_id}
                canWrite={writable}
                refresh={revision}
              />
              <Milestones
                key={`milestones:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
            </div>
            <div className="stack">
              <ResearchQuestions
                key={`questions:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
              <section className="panel" id="notes">
                <Notes
                  projectId={project.id}
                  canWrite={writable}
                  refresh={revision}
                  onNotesChanged={bumpRevision}
                />
              </section>
            </div>
          </div>
        </>
      )}
    </ProjectFrame>
  );
}
