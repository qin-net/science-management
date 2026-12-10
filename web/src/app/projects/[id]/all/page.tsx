"use client";

import { ProjectAllSections } from "@/components/ProjectAllSections";
import { ProjectFrame } from "@/components/ProjectFrame";

export default function ProjectAllPage() {
  return (
    <ProjectFrame section="all">
      {(context) => <ProjectAllSections {...context} />}
    </ProjectFrame>
  );
}
