"use client";

import { Members } from "@/components/ProjectPanels";
import { ProjectFrame } from "@/components/ProjectFrame";
import { TeamRolesPanel } from "@/components/TeamRolesPanel";

export default function ProjectTeamPage() {
  return (
    <ProjectFrame section="team">
      {({ project, workspace }) =>
        workspace ? (
          <div className="grid-2">
            <div className="stack">
              <Members workspace={workspace} />
            </div>
            <div className="stack">
              <TeamRolesPanel workspace={workspace} project={project} />
            </div>
          </div>
        ) : (
          <div className="empty">正在读取工作区权限…</div>
        )
      }
    </ProjectFrame>
  );
}
