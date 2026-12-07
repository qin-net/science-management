"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { api, ApiFailure, describeCode, sendJson } from "@/lib/api";
import type {
  NotificationEventType,
  NotificationItem,
  NotificationPreferences,
  NotificationsPage,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const EVENT_LABELS: Record<NotificationEventType, string> = {
  meeting_reminder: "组会提醒",
  task_assignment: "任务分配",
  task_deadline: "任务到期",
  task_overdue: "任务逾期",
  experiment_completed: "实验完成",
  experiment_failed: "实验失败",
  advisor_feedback: "导师反馈",
  daily_report: "科研日报",
};

const EVENT_ORDER = Object.keys(EVENT_LABELS) as NotificationEventType[];

function formatWhen(iso: string): string {
  return new Date(iso).toLocaleString("zh-CN", { hour12: false });
}

function objectHref(item: NotificationItem): string | null {
  if (!item.content_available) {
    return null;
  }
  if (item.object_type === "workspace") {
    return "/";
  }
  if (item.project_id === null) {
    return null;
  }
  if (item.object_type === "task" && item.object_id) {
    return `/projects/${item.project_id}#task-${item.object_id}`;
  }
  if (item.object_type === "meeting" && item.object_id) {
    return `/projects/${item.project_id}#meeting-${item.object_id}`;
  }
  return `/projects/${item.project_id}`;
}

function minutesFromInput(value: string): number | null {
  if (!value) {
    return null;
  }
  const [hour, minute] = value.split(":").map(Number);
  if (!Number.isInteger(hour) || !Number.isInteger(minute)) {
    return null;
  }
  return hour * 60 + minute;
}

function inputFromMinutes(value: number | null): string {
  if (value === null) {
    return "";
  }
  return `${String(Math.floor(value / 60)).padStart(2, "0")}:${String(value % 60).padStart(2, "0")}`;
}

function PreferencesForm({
  initial,
  onSaved,
}: {
  initial: NotificationPreferences;
  onSaved: (saved: NotificationPreferences) => void;
}) {
  const [inapp, setInapp] = useState(initial.inapp_enabled);
  const [email, setEmail] = useState(initial.email_enabled);
  const [quietStart, setQuietStart] = useState(inputFromMinutes(initial.quiet_start_minute));
  const [quietEnd, setQuietEnd] = useState(inputFromMinutes(initial.quiet_end_minute));
  const [timezone, setTimezone] = useState(
    initial.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
  );
  const [optOuts, setOptOuts] = useState<NotificationEventType[]>(initial.event_opt_outs);
  const [unsubscribed, setUnsubscribed] = useState(initial.unsubscribed);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  function toggleOptOut(eventType: NotificationEventType, next: boolean) {
    setOptOuts((current) =>
      next ? [...new Set([...current, eventType])] : current.filter((item) => item !== eventType),
    );
    setSaved(false);
  }

  async function submit() {
    setError(null);
    setSaved(false);
    const start = minutesFromInput(quietStart);
    const end = minutesFromInput(quietEnd);
    if ((start === null) !== (end === null)) {
      setError("免打扰的开始和结束时间必须同时填写，或同时留空。");
      return;
    }
    if (start !== null && start === end) {
      setError("免打扰的开始和结束时间不能相同。");
      return;
    }
    setBusy(true);
    try {
      const savedPreferences = await sendJson<NotificationPreferences>(
        "/notifications/preferences",
        "PUT",
        {
          inapp_enabled: inapp,
          email_enabled: email,
          quiet_start_minute: start,
          quiet_end_minute: end,
          timezone: timezone.trim() || "UTC",
          event_opt_outs: optOuts,
          unsubscribed,
        },
      );
      setSaved(true);
      onSaved(savedPreferences);
    } catch (failure) {
      setError(
        failure instanceof ApiFailure
          ? describeCode(failure.code, failure.message)
          : "保存失败，请重试。",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack notification-preferences" data-testid="notification-preferences">
      <h3>通知偏好</h3>
      <label className="row">
        <input
          type="checkbox"
          checked={inapp}
          disabled={unsubscribed}
          onChange={(event) => {
            setInapp(event.target.checked);
            setSaved(false);
          }}
        />
        站内通知
      </label>
      <label className="row">
        <input
          type="checkbox"
          checked={email}
          disabled={unsubscribed}
          onChange={(event) => {
            setEmail(event.target.checked);
            setSaved(false);
          }}
        />
        邮件通知（服务器配置 SMTP 后才投递）
      </label>
      <div className="row">
        <label>
          免打扰开始
          <input
            type="time"
            value={quietStart}
            disabled={unsubscribed}
            onChange={(event) => {
              setQuietStart(event.target.value);
              setSaved(false);
            }}
          />
        </label>
        <label>
          免打扰结束
          <input
            type="time"
            value={quietEnd}
            disabled={unsubscribed}
            onChange={(event) => {
              setQuietEnd(event.target.value);
              setSaved(false);
            }}
          />
        </label>
        <label>
          时区
          <input
            list="notification-timezones"
            value={timezone}
            maxLength={128}
            disabled={unsubscribed}
            onChange={(event) => {
              setTimezone(event.target.value);
              setSaved(false);
            }}
          />
        </label>
      </div>
      <datalist id="notification-timezones">
        <option value="UTC" />
        <option value="Asia/Shanghai" />
        <option value="Asia/Tokyo" />
        <option value="Europe/London" />
        <option value="America/New_York" />
      </datalist>
      <fieldset>
        <legend>不接收这些事件</legend>
        <div className="grid-2">
          {EVENT_ORDER.map((eventType) => (
            <label className="row" key={eventType}>
              <input
                type="checkbox"
                checked={optOuts.includes(eventType)}
                disabled={unsubscribed}
                onChange={(event) => toggleOptOut(eventType, event.target.checked)}
              />
              {EVENT_LABELS[eventType]}
            </label>
          ))}
        </div>
      </fieldset>
      <label className="row">
        <input
          type="checkbox"
          checked={unsubscribed}
          onChange={(event) => {
            setUnsubscribed(event.target.checked);
            setSaved(false);
          }}
        />
        退订所有通知
      </label>
      {error && (
        <div className="notice error" role="alert" data-testid="notification-prefs-error">
          {error}
        </div>
      )}
      {saved && (
        <div className="notice info" role="status" data-testid="notification-prefs-saved">
          通知偏好已保存。
        </div>
      )}
      <div>
        <button className="primary" disabled={busy} onClick={() => void submit()}>
          {busy ? "保存中…" : "保存通知偏好"}
        </button>
      </div>
    </div>
  );
}

/** The notification bell and its inbox panel (AUDIT-08, specs/notifications.md). */
export function NotificationBell() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [showPreferences, setShowPreferences] = useState(false);
  const [preferences, setPreferences] = useState<NotificationPreferences | null>(null);
  const [preferenceError, setPreferenceError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [limit, setLimit] = useState(20);
  const [actionError, setActionError] = useState<string | null>(null);
  const inbox = useResource(
    () => api<NotificationsPage>(`/notifications?limit=${limit}`),
    `notifications:${limit}`,
  );

  useEffect(() => {
    const timer = window.setInterval(() => void inbox.reload(), 30_000);
    return () => window.clearInterval(timer);
  }, [inbox.reload]);

  const unread = inbox.data?.unread_count ?? 0;

  async function markRead(item: NotificationItem) {
    if (item.read_at || item.status === "read") {
      return;
    }
    setBusy(true);
    setActionError(null);
    try {
      await sendJson(`/notifications/${item.id}/read`, "POST");
      await inbox.reload();
    } catch (failure) {
      // Opening the object is still useful, but the user must know the unread state did
      // not change instead of silently seeing it later.
      setActionError(
        failure instanceof ApiFailure
          ? describeCode(failure.code, failure.message)
          : "标记已读失败，请稍后重试。",
      );
    } finally {
      setBusy(false);
    }
  }

  async function openItem(item: NotificationItem) {
    await markRead(item);
    const href = objectHref(item);
    if (href) {
      router.push(href);
      setOpen(false);
    }
  }

  async function markAll() {
    setBusy(true);
    setActionError(null);
    try {
      await sendJson("/notifications/read-all", "POST");
      await inbox.reload();
    } catch (failure) {
      setActionError(
        failure instanceof ApiFailure
          ? describeCode(failure.code, failure.message)
          : "全部标为已读失败，请稍后重试。",
      );
    } finally {
      setBusy(false);
    }
  }

  async function loadPreferences() {
    setShowPreferences(true);
    setPreferenceError(null);
    if (preferences) {
      return;
    }
    try {
      setPreferences(await api<NotificationPreferences>("/notifications/preferences"));
    } catch (failure) {
      setPreferenceError(
        failure instanceof ApiFailure
          ? describeCode(failure.code, failure.message)
          : "通知偏好加载失败。",
      );
    }
  }

  return (
    <div className="notification-shell">
      <button
        type="button"
        className="notification-bell"
        aria-label={unread > 0 ? `通知中心，${unread} 条未读` : "通知中心"}
        aria-expanded={open}
        data-testid="notification-bell"
        onClick={() => setOpen((value) => !value)}
      >
        通知
        {unread > 0 && (
          <span className="notification-count" data-testid="notification-unread-count">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>
      {open && (
        <section
          className="panel notification-panel"
          role="dialog"
          aria-label="通知中心"
          aria-modal="false"
          data-testid="notification-panel"
        >
          <div className="row-between">
            <h2>通知中心</h2>
            <div className="row">
              <button
                type="button"
                disabled={busy || unread === 0}
                onClick={() => void markAll()}
                data-testid="notification-read-all"
              >
                全部标为已读
              </button>
              <button type="button" onClick={() => void loadPreferences()}>
                通知偏好
              </button>
              <button
                type="button"
                aria-label="关闭通知中心"
                onClick={() => setOpen(false)}
                data-testid="notification-close"
              >
                关闭
              </button>
            </div>
          </div>

          {actionError && (
            <div className="notice error small" role="alert" data-testid="notification-action-error">
              {actionError}
            </div>
          )}
          {inbox.loading && <p className="muted">加载中…</p>}
          {inbox.error && (
            <div className="notice error" role="alert">
              <strong>通知加载失败</strong>
              <span>{describeCode(inbox.error.code, inbox.error.message)}</span>
              <div>
                <button type="button" onClick={() => void inbox.reload()}>
                  重试
                </button>
              </div>
            </div>
          )}
          {inbox.data && inbox.data.items.length === 0 && (
            <div className="empty" data-testid="notification-empty">
              暂时没有通知。
            </div>
          )}
          {inbox.data && inbox.data.items.length > 0 && (
            <ul className="list" data-testid="notification-list">
              {inbox.data.items.map((item) => {
                const href = objectHref(item);
                const isUnread = item.read_at === null;
                return (
                  <li
                    className="list-item"
                    key={item.id}
                    data-testid="notification-item"
                    data-unread={isUnread}
                    data-event-type={item.event_type}
                  >
                    <div className="row-between">
                      <div className="row">
                        <span className={`badge ${isUnread ? "running" : "queued"}`}>
                          {EVENT_LABELS[item.event_type] ?? item.event_type}
                        </span>
                        {isUnread && <span className="badge failed">未读</span>}
                        {!item.content_available && (
                          <span className="badge cancelled">内容不可用</span>
                        )}
                      </div>
                      <span className="muted small">{formatWhen(item.created_at)}</span>
                    </div>
                    <strong data-testid="notification-title">{item.title}</strong>
                    {item.body && <span className="note-body small">{item.body}</span>}
                    {href && (
                      <div>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void openItem(item)}
                          data-testid="notification-open"
                        >
                          打开对象
                        </button>
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
          {inbox.data?.has_more && (
            <div className="row small" data-testid="notification-more">
              {limit < 100 ? (
                <button type="button" disabled={busy} onClick={() => setLimit(100)}>
                  加载更多（最多 100 条）
                </button>
              ) : (
                <span className="muted">仅显示最近 100 条通知。</span>
              )}
            </div>
          )}

          {showPreferences && (
            <>
              {preferenceError && (
                <div className="notice error" role="alert">
                  <strong>通知偏好加载失败</strong>
                  <span>{preferenceError}</span>
                  <div>
                    <button
                      type="button"
                      onClick={() => {
                        setPreferences(null);
                        void loadPreferences();
                      }}
                    >
                      重试
                    </button>
                  </div>
                </div>
              )}
              {preferences && (
                <PreferencesForm
                  initial={preferences}
                  onSaved={(saved) => {
                    setPreferences(saved);
                    void inbox.reload();
                  }}
                />
              )}
            </>
          )}
        </section>
      )}
    </div>
  );
}
