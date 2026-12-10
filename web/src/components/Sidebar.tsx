"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { useWorkspace } from "@/components/WorkspaceContext";
import type { Role } from "@/lib/types";

const ROLE_LABELS: Record<Role, string> = {
  owner: "所有者",
  admin: "管理员",
  member: "成员",
  viewer: "只读",
};

type IconName =
  | "overview"
  | "analysis"
  | "lab"
  | "copilot"
  | "team"
  | "memories"
  | "projects"
  | "time";

function Icon({ name }: { name: IconName }) {
  const common = {
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.7,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    "aria-hidden": true,
  };
  switch (name) {
    case "overview":
      return (
        <svg {...common}>
          <rect x="3.5" y="3.5" width="7" height="7" rx="1.6" />
          <rect x="13.5" y="3.5" width="7" height="7" rx="1.6" />
          <rect x="3.5" y="13.5" width="7" height="7" rx="1.6" />
          <rect x="13.5" y="13.5" width="7" height="7" rx="1.6" />
        </svg>
      );
    case "analysis":
      return (
        <svg {...common}>
          <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />
        </svg>
      );
    case "lab":
      return (
        <svg {...common}>
          <path d="M9 3h6M10 3v5.2L4.8 17a2.4 2.4 0 0 0 2.1 3.6h10.2a2.4 2.4 0 0 0 2.1-3.6L14 8.2V3" />
          <path d="M7.4 14h9.2" />
        </svg>
      );
    case "copilot":
      return (
        <svg {...common}>
          <path d="M12 3.5 13.6 9l5.4 1.6-5.4 1.6L12 17.6l-1.6-5.4L5 10.6 10.4 9 12 3.5Z" />
          <path d="M18.5 16.5 19.3 19l2.5.8-2.5.8-.8 2.5" />
        </svg>
      );
    case "team":
      return (
        <svg {...common}>
          <circle cx="9" cy="8" r="3.2" />
          <path d="M3.5 20a5.5 5.5 0 0 1 11 0M16.5 5.4a3.2 3.2 0 0 1 0 5.2M17 14.2a5.5 5.5 0 0 1 3.5 5.1" />
        </svg>
      );
    case "memories":
      return (
        <svg {...common}>
          <path d="M6.5 3.5h11v17l-5.5-3.6-5.5 3.6v-17Z" />
          <path d="M9.5 8h5" />
        </svg>
      );
    case "projects":
      return (
        <svg {...common}>
          <path d="M3.5 7.5A2 2 0 0 1 5.5 5.5h4l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2v-11Z" />
          <path d="M3.5 10.5h17" />
        </svg>
      );
    case "time":
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="8.5" />
          <path d="M12 7.5V12l3 1.8" />
        </svg>
      );
  }
}

const GROUPS: { label: string; items: { href: string; label: string; icon: IconName }[] }[] = [
  {
    label: "工作台",
    items: [
      { href: "/", label: "概览", icon: "overview" },
      { href: "/analysis", label: "科研分析", icon: "analysis" },
      { href: "/lab", label: "科研实验室", icon: "lab" },
    ],
  },
  {
    label: "协作",
    items: [
      { href: "/copilot", label: "科研助手", icon: "copilot" },
      { href: "/team", label: "团队协作", icon: "team" },
      { href: "/memories", label: "研究记忆", icon: "memories" },
    ],
  },
  {
    label: "项目",
    items: [
      { href: "/projects", label: "研究项目", icon: "projects" },
      { href: "/time-machine", label: "时间机器", icon: "time" },
    ],
  },
];

export function Sidebar({ children }: { children?: ReactNode }) {
  const pathname = usePathname();
  const { workspace } = useWorkspace();

  return (
    <aside className="app-sidebar" aria-label="主导航">
      <div className="sidebar-scroll">
        {GROUPS.map((group) => (
          <div className="sidebar-group" key={group.label}>
            <span className="sidebar-label">{group.label}</span>
            {group.items.map((item) => {
              const active =
                item.href === "/"
                  ? pathname === "/"
                  : pathname === item.href || pathname.startsWith(`${item.href}/`);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className="sidebar-link"
                  aria-current={active ? "page" : undefined}
                >
                  <Icon name={item.icon} />
                  <span>{item.label}</span>
                </Link>
              );
            })}
          </div>
        ))}
      </div>
      {workspace && (
        <div className="sidebar-foot">
          <span className="sidebar-label">当前工作区</span>
          <strong>{workspace.name}</strong>
          <span className="muted small">{ROLE_LABELS[workspace.role]}</span>
        </div>
      )}
      {children}
    </aside>
  );
}
