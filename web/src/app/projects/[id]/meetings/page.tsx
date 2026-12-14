"use client";

import { Decisions } from "@/components/Decisions";
import { Glossary } from "@/components/Glossary";
import { MeetingIntelligence } from "@/components/MeetingIntelligence";
import { Meetings } from "@/components/Meetings";
import { ProjectFrame } from "@/components/ProjectFrame";
import { ProjectOutcomes } from "@/components/ProjectOutcomes";
import { Submissions } from "@/components/Submissions";

export default function ProjectMeetingsPage() {
  return (
    <ProjectFrame section="meetings">
      {({ project, writable }) => (
        <div className="grid-2">
          <div className="stack">
            <Meetings projectId={project.id} canWrite={writable} />
            <MeetingIntelligence
              projectId={project.id}
              workspaceId={project.workspace_id}
              canWrite={writable}
            />
            <Submissions projectId={project.id} canWrite={writable} />
            <ProjectOutcomes projectId={project.id} canWrite={writable} />
          </div>
          <div className="stack">
            <Decisions projectId={project.id} canWrite={writable} />
            <Glossary projectId={project.id} canWrite={writable} />
          </div>
        </div>
      )}
    </ProjectFrame>
  );
}
