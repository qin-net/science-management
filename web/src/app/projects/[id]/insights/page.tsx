"use client";

import { BrainGraphPanel } from "@/components/BrainGraph";
import { BrainStarMap } from "@/components/BrainStarMap";
import { DebatePanel } from "@/components/DebatePanel";
import { DigitalTwinPanel } from "@/components/DigitalTwinPanel";
import { IdeaGalaxy } from "@/components/IdeaGalaxy";
import { ProjectAnalytics } from "@/components/ProjectAnalytics";
import { ProjectFrame } from "@/components/ProjectFrame";
import { ProjectMemoryPanel } from "@/components/ProjectMemory";
import { ResearchDna } from "@/components/ResearchDna";

export default function ProjectInsightsPage() {
  return (
    <ProjectFrame section="insights">
      {({ project, writable }) => (
        <>
          <ProjectAnalytics
            key={`analytics:${project.id}`}
            projectId={project.id}
          />
          <div className="grid-2">
            <div className="stack">
              <ResearchDna
                key={`dna:${project.id}`}
                projectId={project.id}
              />
              <DigitalTwinPanel
                key={`twin:${project.id}`}
                projectId={project.id}
              />
              <BrainGraphPanel
                key={`brain-graph:${project.id}`}
                projectId={project.id}
              />
            </div>
            <div className="stack">
              <BrainStarMap
                key={`brain-star-map:${project.id}`}
                projectId={project.id}
              />
              <ProjectMemoryPanel
                projectId={project.id}
                canWrite={writable}
              />
              <DebatePanel
                key={`debate:${project.id}`}
                projectId={project.id}
              />
            </div>
          </div>
          <IdeaGalaxy key={`galaxy:${project.id}`} projectId={project.id} />
        </>
      )}
    </ProjectFrame>
  );
}
