"use client";

import { CapabilityProfile } from "@/components/CapabilityProfile";
import { DigitalTwinPanel } from "@/components/DigitalTwinPanel";
import { PageHead } from "@/components/PageHead";
import { RadarSummary } from "@/components/RadarSummary";
import { ResearchDna } from "@/components/ResearchDna";
import { ResearchPulse } from "@/components/ResearchPulse";
import { ErrorNotice, Loading } from "@/components/ui";
import { useWorkspace } from "@/components/WorkspaceContext";

const ANCHORS = [
  { href: "#capability", label: "能力画像" },
  { href: "#dna", label: "科研 DNA" },
  { href: "#twin", label: "数字孪生" },
  { href: "#pulse", label: "研究脉搏" },
  { href: "#radar", label: "热点雷达" },
];

export default function AnalysisPage() {
  const { workspace, loading, error, reload } = useWorkspace();

  if (loading) return <Loading />;
  if (error) return <ErrorNotice error={error} onRetry={() => void reload()} />;
  if (!workspace) return <div className="empty">你还没有工作区。</div>;

  return (
    <>
      <PageHead
        eyebrow="INSIGHTS"
        title="科研分析"
        description="把能力覆盖、研究构成与工作节奏放在同一页，所有指标都标注数据窗口与样本量。"
        anchors={ANCHORS}
      />
      <div id="capability" className="anchor-section">
        <CapabilityProfile workspaceId={workspace.id} />
      </div>
      <div id="dna" className="anchor-section">
        <ResearchDna key={`dna:${workspace.id}`} workspaceId={workspace.id} />
      </div>
      <div id="twin" className="anchor-section">
        <DigitalTwinPanel key={`twin:${workspace.id}`} workspaceId={workspace.id} />
      </div>
      <div id="pulse" className="anchor-section">
        <ResearchPulse key={`pulse:${workspace.id}`} workspaceId={workspace.id} />
      </div>
      <div id="radar" className="anchor-section">
        <RadarSummary key={`radar:${workspace.id}`} workspaceId={workspace.id} />
      </div>
    </>
  );
}
