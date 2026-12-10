"use client";

import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { Sidebar } from "@/components/Sidebar";
import { Header } from "@/components/ui";
import { useWorkspace, WorkspaceProvider } from "@/components/WorkspaceContext";

function Frame({ children }: { children: ReactNode }) {
  const { workspaces, workspace, select } = useWorkspace();

  return (
    <>
      <Header>
        {workspaces.length > 1 && (
          <select
            className="header-workspace"
            aria-label="切换工作区"
            value={workspace?.id ?? ""}
            onChange={(event) => select(event.target.value)}
          >
            {workspaces.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        )}
      </Header>
      <div className="app-body">
        <Sidebar />
        <main className="page app-main">{children}</main>
      </div>
    </>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  if (pathname === "/login") {
    return <>{children}</>;
  }
  return (
    <WorkspaceProvider>
      <Frame>{children}</Frame>
    </WorkspaceProvider>
  );
}
