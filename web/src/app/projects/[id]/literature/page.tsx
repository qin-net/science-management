"use client";

import { AnalysisPanel } from "@/components/AnalysisPanel";
import { BrowserWorkerPanel } from "@/components/BrowserWorkerPanel";
import { ConflictsPanel } from "@/components/ConflictsPanel";
import { LiteratureComparison } from "@/components/LiteratureComparison";
import { LiteratureMatrix } from "@/components/LiteratureMatrix";
import { PaperAgentPanel } from "@/components/PaperAgentPanel";
import { Papers } from "@/components/ProjectPanels";
import { ProjectFrame } from "@/components/ProjectFrame";
import { RadarPanel } from "@/components/RadarPanel";
import { RelatedWorkPanel } from "@/components/RelatedWorkPanel";

export default function ProjectLiteraturePage() {
  return (
    <ProjectFrame section="literature">
      {({ project, writable, revision, bumpRevision }) => (
        <>
          <Papers
            project={project}
            canWrite={writable}
            onPapersChanged={() => bumpRevision()}
          />
          <div className="grid-2">
            <div className="stack">
              <BrowserWorkerPanel
                key={`browser:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
              <PaperAgentPanel
                key={`paperagent:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
              <RadarPanel
                key={`radar:${project.id}:${revision}`}
                projectId={project.id}
                canWrite={writable}
              />
              <LiteratureMatrix
                key={`matrix:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
            </div>
            <div className="stack">
              <AnalysisPanel
                key={`analysis:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
              <LiteratureComparison
                key={`comparison:${project.id}`}
                projectId={project.id}
              />
              <ConflictsPanel
                key={`conflicts:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
              <RelatedWorkPanel
                key={`related-work-${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
            </div>
          </div>
        </>
      )}
    </ProjectFrame>
  );
}
