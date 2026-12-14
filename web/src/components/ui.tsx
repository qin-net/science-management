"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type ReactNode, useEffect, useState } from "react";

import { NotificationBell } from "@/components/Notifications";
import { ApiFailure, describeCode, sendJson } from "@/lib/api";
import type { Job, JobStatus } from "@/lib/types";

type Theme = "dark" | "light";

const THEME_KEY = "researchos-theme";

export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>("light");

  useEffect(() => {
    const stored = window.localStorage.getItem(THEME_KEY);
    const current: Theme = stored === "dark" ? "dark" : "light";
    setTheme(current);
    document.documentElement.dataset.theme = current;
  }, []);

  function toggle() {
    const next: Theme = theme === "dark" ? "light" : "dark";
    setTheme(next);
    document.documentElement.dataset.theme = next;
    window.localStorage.setItem(THEME_KEY, next);
  }

  const label = theme === "dark" ? "切换到浅色配色" : "切换到深色配色";

  return (
    <button
      type="button"
      className="theme-toggle"
      onClick={toggle}
      aria-label={label}
      title={label}
      data-testid="theme-toggle"
    >
      {theme === "dark" ? (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
          <circle cx="12" cy="12" r="4.2" />
          <path d="M12 2.5v2.2M12 19.3v2.2M4.3 4.3l1.6 1.6M18.1 18.1l1.6 1.6M2.5 12h2.2M19.3 12h2.2M4.3 19.7l1.6-1.6M18.1 5.9l1.6-1.6" strokeLinecap="round" />
        </svg>
      ) : (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
          <path d="M20.2 14.1A8.4 8.4 0 0 1 9.9 3.8a8.4 8.4 0 1 0 10.3 10.3Z" strokeLinejoin="round" />
        </svg>
      )}
    </button>
  );
}

export function Header({ children }: { children?: ReactNode }) {
  const router = useRouter();

  async function logout() {
    await sendJson("/auth/logout", "POST").catch(() => undefined);
    router.replace("/login");
  }

  return (
    <header className="shell-header">
      <Link className="brand" href="/">
        Research<span>OS</span>
      </Link>
      <NotificationBell />
      {children}
      <div className="spacer" />
      <ThemeToggle />
      <button onClick={logout}>退出</button>
    </header>
  );
}

export function ErrorNotice({ error, onRetry }: { error: ApiFailure; onRetry?: () => void }) {
  return (
    <div className="notice error" role="alert">
      <strong>{error.status === 403 ? "拒绝访问" : "操作失败"}</strong>
      <span>{error.message}</span>
      {error.requestId && <span className="mono muted">request_id: {error.requestId}</span>}
      {onRetry && (
        <div>
          <button onClick={onRetry}>重试</button>
        </div>
      )}
    </div>
  );
}

export function Loading({ label = "加载中…" }: { label?: string }) {
  return (
    <p className="loading" role="status">
      <span className="spinner" aria-hidden="true" />
      <span>{label}</span>
    </p>
  );
}

const STATUS_LABELS: Record<JobStatus, string> = {
  queued: "排队中",
  running: "解析中",
  succeeded: "解析成功",
  failed: "解析失败",
  cancelled: "已取消",
};

export function JobBadge({ job }: { job: Job | null }) {
  if (!job) {
    return <span className="badge queued">未解析</span>;
  }
  const retrying = job.status === "queued" && job.attempts > 0;
  const label = job.cancel_requested && job.status === "running"
    ? "已请求取消"
    : retrying
      ? `等待重试（已尝试 ${job.attempts}/${job.max_attempts}）`
      : job.status === "running"
        ? `解析中（第 ${job.attempts}/${job.max_attempts} 次）`
        : STATUS_LABELS[job.status];
  return (
    <span className={`badge ${job.status}`} data-testid="job-status" data-status={job.status}>
      {label}
    </span>
  );
}

export function JobError({ job }: { job: Job | null }) {
  if (!job?.error_code) {
    return null;
  }
  return (
    <div className="notice error" data-testid="job-error" data-code={job.error_code}>
      <strong>{describeCode(job.error_code, job.error_message)}</strong>
      <span className="mono muted">{job.error_code}</span>
    </div>
  );
}

export function isActive(job: Job | null | undefined): boolean {
  return job?.status === "queued" || job?.status === "running";
}

export function formatBytes(bytes: number): string {
  return bytes < 1024 * 1024
    ? `${(bytes / 1024).toFixed(0)} KB`
    : `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function formatTime(iso: string): string {
  return new Date(iso).toLocaleString("zh-CN", { hour12: false });
}
