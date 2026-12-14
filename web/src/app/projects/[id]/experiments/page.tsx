"use client";

import { CodeWorkspace } from "@/components/CodeWorkspace";
import { EvaluationPanel } from "@/components/EvaluationPanel";
import { ExperimentMemoryPanel } from "@/components/ExperimentMemory";
import { ExperimentProtocols } from "@/components/ExperimentProtocols";
import { ExperimentRuns } from "@/components/ExperimentRuns";
import { LabAutoml } from "@/components/LabAutoml";
import { LabFlowPanel } from "@/components/LabFlowPanel";
import { LabNotebook } from "@/components/LabNotebook";
import { LabOpportunityPanel } from "@/components/LabOpportunityPanel";
import { ProjectFrame } from "@/components/ProjectFrame";
import { WeeklyReport } from "@/components/WeeklyReport";

export default function ProjectExperimentsPage() {
  return (
    <ProjectFrame section="experiments">
      {({ project, writable }) => (
        <>
          <LabOpportunityPanel
            key={`lab:${project.id}`}
            projectId={project.id}
            canWrite={writable}
          />
          <div className="grid-2">
            <div className="stack">
              <ExperimentProtocols
                key={`protocols:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
              <ExperimentRuns
                key={`experiment:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
              <LabNotebook
                key={`lab-notebook:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
              <ExperimentMemoryPanel
                projectId={project.id}
                canWrite={writable}
              />
            </div>
            <div className="stack">
              <LabAutoml
                key={`lab-automl:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
              <LabFlowPanel
                key={`lab-flow:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
              <EvaluationPanel
                key={`agent-evaluation:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
              <WeeklyReport
                key={`weekly:${project.id}`}
                projectId={project.id}
                canWrite={writable}
              />
            </div>
          </div>
          <CodeWorkspace
            key={`code:${project.id}`}
            projectId={project.id}
            canWrite={writable}
          />
        </>
      )}
    </ProjectFrame>
  );
}
