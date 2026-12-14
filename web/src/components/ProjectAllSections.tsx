"use client";

import { AnalysisPanel } from "@/components/AnalysisPanel";
import { BrainGraphPanel } from "@/components/BrainGraph";
import { BrainStarMap } from "@/components/BrainStarMap";
import { BrowserWorkerPanel } from "@/components/BrowserWorkerPanel";
import { CodeWorkspace } from "@/components/CodeWorkspace";
import { ConflictsPanel } from "@/components/ConflictsPanel";
import { DebatePanel } from "@/components/DebatePanel";
import { Decisions } from "@/components/Decisions";
import { DigitalTwinPanel } from "@/components/DigitalTwinPanel";
import { EvaluationPanel } from "@/components/EvaluationPanel";
import { ExperimentMemoryPanel } from "@/components/ExperimentMemory";
import { ExperimentProtocols } from "@/components/ExperimentProtocols";
import { ExperimentRuns } from "@/components/ExperimentRuns";
import { Glossary } from "@/components/Glossary";
import { IdeaGalaxy } from "@/components/IdeaGalaxy";
import { LabAutoml } from "@/components/LabAutoml";
import { LabFlowPanel } from "@/components/LabFlowPanel";
import { LabNotebook } from "@/components/LabNotebook";
import { LabOpportunityPanel } from "@/components/LabOpportunityPanel";
import { LiteratureComparison } from "@/components/LiteratureComparison";
import { LiteratureMatrix } from "@/components/LiteratureMatrix";
import { MeetingIntelligence } from "@/components/MeetingIntelligence";
import { Meetings } from "@/components/Meetings";
import { Milestones } from "@/components/Milestones";
import { Notes } from "@/components/Notes";
import { PaperAgentPanel } from "@/components/PaperAgentPanel";
import { Activity, Members, Papers, ProjectForm } from "@/components/ProjectPanels";
import { ProjectAnalytics } from "@/components/ProjectAnalytics";
import { ProjectMaterials } from "@/components/ProjectMaterials";
import { ProjectMemoryPanel } from "@/components/ProjectMemory";
import { ProjectOutcomes } from "@/components/ProjectOutcomes";
import { ProjectPlanning } from "@/components/ProjectPlanning";
import { ProjectUpdateSettings } from "@/components/ProjectUpdateSettings";
import { RadarPanel } from "@/components/RadarPanel";
import { RelatedWorkPanel } from "@/components/RelatedWorkPanel";
import { ResearchDna } from "@/components/ResearchDna";
import { ResearchQuestions } from "@/components/ResearchQuestions";
import { Submissions } from "@/components/Submissions";
import { Tasks } from "@/components/Tasks";
import { TeamRolesPanel } from "@/components/TeamRolesPanel";
import { WeeklyReport } from "@/components/WeeklyReport";
import { WorkspaceCopilot } from "@/components/WorkspaceCopilot";
import type { ProjectContext } from "@/components/ProjectFrame";

/** Every project panel in one scroll. Opt-in via the "全部" tab; also used by the acceptance build. */
export function ProjectAllSections({
  project,
  workspace,
  canWrite,
  writable,
  revision,
  bumpRevision,
  reloadProject,
}: ProjectContext) {
  return (
    <>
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
      <BrainGraphPanel key={`brain-graph:${project.id}`} projectId={project.id} />
      <BrainStarMap key={`brain-star-map:${project.id}`} projectId={project.id} />
      <ProjectAnalytics key={`analytics:${project.id}`} projectId={project.id} />
      <ProjectPlanning
        key={`planning:${project.id}`}
        projectId={project.id}
        canWrite={writable}
      />
      <ProjectUpdateSettings
        key={`update:${project.id}`}
        projectId={project.id}
        canWrite={writable}
        onChanged={reloadProject}
      />
      <ResearchDna key={`dna:${project.id}`} projectId={project.id} />
      <DigitalTwinPanel key={`twin:${project.id}`} projectId={project.id} />
      <div className="grid-2">
        <div className="stack">
          <Papers
            project={project}
            canWrite={canWrite}
            onPapersChanged={() => bumpRevision()}
          />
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
          <AnalysisPanel
            key={`analysis:${project.id}`}
            projectId={project.id}
            canWrite={writable}
          />
          <Meetings projectId={project.id} canWrite={writable} />
          <MeetingIntelligence
            projectId={project.id}
            workspaceId={project.workspace_id}
            canWrite={writable}
          />
          <Submissions projectId={project.id} canWrite={writable} />
          <ProjectOutcomes projectId={project.id} canWrite={writable} />
          <ProjectMemoryPanel projectId={project.id} canWrite={writable} />
          <DebatePanel key={`debate:${project.id}`} projectId={project.id} />
          <ExperimentMemoryPanel projectId={project.id} canWrite={writable} />
          <Decisions projectId={project.id} canWrite={writable} />
          <Glossary projectId={project.id} canWrite={writable} />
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
          <section className="panel" id="notes">
            <Notes
              projectId={project.id}
              canWrite={writable}
              refresh={revision}
              onNotesChanged={bumpRevision}
            />
          </section>
          <Activity project={project} />
        </div>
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
          <ResearchQuestions
            key={`questions:${project.id}`}
            projectId={project.id}
            canWrite={writable}
          />
          <LabOpportunityPanel
            key={`lab:${project.id}:${revision}`}
            projectId={project.id}
            canWrite={writable}
          />
          {workspace && <Members workspace={workspace} />}
          {workspace && (
            <TeamRolesPanel
              key={`team-roles:${project.id}:${revision}`}
              workspace={workspace}
              project={project}
            />
          )}
        </div>
      </div>
      <IdeaGalaxy key={`galaxy:${project.id}`} projectId={project.id} />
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
      <CodeWorkspace
        key={`code:${project.id}`}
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
      <LiteratureMatrix
        key={`matrix:${project.id}:${revision}`}
        projectId={project.id}
        canWrite={writable}
      />
      <LiteratureComparison
        key={`comparison:${project.id}:${revision}`}
        projectId={project.id}
      />
      <ConflictsPanel
        key={`conflicts:${project.id}:${revision}`}
        projectId={project.id}
        canWrite={writable}
      />
      <RelatedWorkPanel
        key={`related-work-${project.id}`}
        projectId={project.id}
        canWrite={writable}
      />
    </>
  );
}
