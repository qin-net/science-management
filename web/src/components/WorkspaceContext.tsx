"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { api, ApiFailure } from "@/lib/api";
import type { Workspace } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const STORAGE_KEY = "researchos-workspace";

type WorkspaceContextValue = {
  workspace: Workspace | null;
  workspaces: Workspace[];
  loading: boolean;
  error: ApiFailure | null;
  select: (id: string) => void;
  reload: () => Promise<void>;
};

const WorkspaceContext = createContext<WorkspaceContextValue | null>(null);

export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const workspaces = useResource(() => api<Workspace[]>("/workspaces"), "workspaces");
  const [selected, setSelected] = useState<string | null>(null);

  useEffect(() => {
    try {
      const stored = window.localStorage.getItem(STORAGE_KEY);
      if (stored) setSelected(stored);
    } catch {
      // Storage can be unavailable in private mode; the first workspace remains selected.
    }
  }, []);

  const workspace =
    workspaces.data?.find((item) => item.id === selected) ??
    workspaces.data?.[0] ??
    null;

  function select(id: string) {
    setSelected(id);
    try {
      window.localStorage.setItem(STORAGE_KEY, id);
    } catch {
      // Selection still applies for this session when storage is unavailable.
    }
  }

  return (
    <WorkspaceContext.Provider
      value={{
        workspace,
        workspaces: workspaces.data ?? [],
        loading: workspaces.loading,
        error: workspaces.error,
        select,
        reload: workspaces.reload,
      }}
    >
      {children}
    </WorkspaceContext.Provider>
  );
}

export function useWorkspace(): WorkspaceContextValue {
  const value = useContext(WorkspaceContext);
  if (!value) {
    throw new Error("useWorkspace must be used inside WorkspaceProvider");
  }
  return value;
}
