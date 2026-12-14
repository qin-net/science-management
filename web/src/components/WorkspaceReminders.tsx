"use client";

import Link from "next/link";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api } from "@/lib/api";
import type { WorkspaceRemindersPage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

/** Decisions whose review date is due or near, across the workspace's active projects
 * (specs BRAIN-10). A read-only query; no notification is sent. */
export function WorkspaceReminders({ workspaceId }: { workspaceId: string }) {
  const page = useResource(
    () =>
      api<WorkspaceRemindersPage>(
        `/workspaces/${workspaceId}/reminders?horizon_days=30`,
      ),
    workspaceId,
  );

  return (
    <section className="panel" data-testid="workspace-reminders">
      <h2>长期提醒</h2>
      {page.loading && <Loading />}
      {page.error && <ErrorNotice error={page.error} onRetry={page.reload} />}
      {page.data && page.data.items.length === 0 && (
        <div className="empty" data-testid="workspace-reminders-empty">
          没有到期的长期提醒。
        </div>
      )}
      {page.data && page.data.items.length > 0 && (
        <ul className="list">
          {page.data.items.map((item) => (
            <li className="list-item" key={item.id} data-testid="workspace-reminder">
              <div className="row">
                <span className={`badge ${item.due ? "failed" : "queued"}`}>
                  {item.due ? "已到期" : "即将到期"}
                </span>
                <Link href={`/projects/${item.project_id}/meetings#decision-${item.id}`}>
                  {item.title}
                </Link>
              </div>
              <span className="muted small">
                {item.project_name} · 复查时间{" "}
                {item.review_at ? formatTime(item.review_at) : "未设置"}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
