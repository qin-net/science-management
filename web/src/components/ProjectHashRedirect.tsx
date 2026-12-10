"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

/**
 * Old links, including ones built by the API, point at the project overview with a section
 * anchor. The overview is now the entry of a multi-page project, so send those anchors to the
 * page that owns the panel instead of dropping the reader at the top.
 */
const SECTION_BY_HASH: Record<string, string> = {
  "goal-plan": "planning",
  "milestones": "planning",
  "notes": "planning",
  "project-questions": "planning",
  "tasks": "planning",
  "literature-matrix": "literature",
  "literature-radar": "literature",
  "project-paperagent": "literature",
  "project-papers": "literature",
  "project-web-materials": "literature",
  "agent-evaluation": "experiments",
  "code-workspace": "experiments",
  "experiment-memory": "experiments",
  "lab-automl": "experiments",
  "lab-flow": "experiments",
  "lab-notebook": "experiments",
  "project-experiments": "experiments",
  "project-reports": "experiments",
  "glossary": "meetings",
  "meeting-intelligence": "meetings",
  "meeting-ppt-import": "meetings",
  "project-decisions": "meetings",
  "project-meetings": "meetings",
  "project-outcomes": "meetings",
  "project-submissions": "meetings",
  "brain-graph": "insights",
  "brain-star-map": "insights",
  "debate": "insights",
  "digital-twin": "insights",
  "idea-galaxy": "insights",
  "project-memory": "insights",
  "research-dna": "insights",
  "members": "team",
  "team-roles": "team",
};

function sectionFor(hash: string): string | null {
  if (hash.startsWith("decision-")) return "meetings";
  return SECTION_BY_HASH[hash] ?? null;
}

export function ProjectHashRedirect({ projectId }: { projectId: string }) {
  const router = useRouter();

  useEffect(() => {
    const { hash, search } = window.location;
    if (!hash) return;
    const section = sectionFor(hash.slice(1));
    if (!section) return;
    router.replace(`/projects/${projectId}/${section}${search}${hash}`);
  }, [projectId, router]);

  return null;
}
