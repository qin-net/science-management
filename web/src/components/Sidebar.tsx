"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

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
  | "time"
  | "more";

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
          <path d="M20.5 11.6a7.6 7.6 0 0 1-8.2 7.5 9 9 0 0 1-2.6-.5L4.5 20l1.4-3.9a7.4 7.4 0 0 1-1.4-4.4 7.6 7.6 0 0 1 7.6-7.5h.6a7.6 7.6 0 0 1 7.8 7.4Z" />
          <path d="M8.8 10.6h6.4M8.8 14h4" />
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
    case "more":
      return (
        <svg {...common}>
          <circle cx="5.5" cy="12" r="1.1" fill="currentColor" />
          <circle cx="12" cy="12" r="1.1" fill="currentColor" />
          <circle cx="18.5" cy="12" r="1.1" fill="currentColor" />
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

/** Pages kept in the phone bottom bar; the rest live behind "更多". */
const PRIMARY = new Set(["/", "/projects", "/lab", "/copilot"]);

function isActive(pathname: string, href: string) {
  return href === "/"
    ? pathname === "/"
    : pathname === href || pathname.startsWith(`${href}/`);
}

export function Sidebar({ children }: { children?: ReactNode }) {
  const pathname = usePathname();
  const { workspace } = useWorkspace();
  const [moreOpen, setMoreOpen] = useState(false);

  useEffect(() => {
    setMoreOpen(false);
  }, [pathname]);

  return (
    <aside className="app-sidebar" aria-label="主导航">
      <nav className="sidebar-scroll">
        {GROUPS.map((group) => (
          <div className="sidebar-group" key={group.label}>
            <span className="sidebar-label">{group.label}</span>
            {group.items.map((item) => {
              const active = isActive(pathname, item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className="sidebar-link"
                  data-primary={PRIMARY.has(item.href) ? "true" : "false"}
                  aria-current={active ? "page" : undefined}
                >
                  <Icon name={item.icon} />
                  <span>{item.label}</span>
                </Link>
              );
            })}
          </div>
        ))}
      </nav>
      <button
        type="button"
        className="sidebar-more"
        aria-expanded={moreOpen}
        onClick={() => setMoreOpen((open) => !open)}
      >
        <Icon name="more" />
        <span>更多</span>
      </button>
      {moreOpen && (
        <div className="sidebar-sheet-backdrop" onClick={() => setMoreOpen(false)}>
          <nav
            className="sidebar-sheet"
            aria-label="全部页面"
            onClick={(event) => event.stopPropagation()}
          >
            {GROUPS.map((group) => (
              <div className="sidebar-sheet-group" key={group.label}>
                <span className="sidebar-label">{group.label}</span>
                {group.items.map((item) => (
                  <Link
                    key={item.href}
                    href={item.href}
                    className="sidebar-sheet-link"
                    aria-current={isActive(pathname, item.href) ? "page" : undefined}
                    onClick={() => setMoreOpen(false)}
                  >
                    <Icon name={item.icon} />
                    <span>{item.label}</span>
                  </Link>
                ))}
              </div>
            ))}
          </nav>
        </div>
      )}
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
