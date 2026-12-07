"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure } from "@/lib/api";
import type {
  Member,
  Project,
  TimeMachineEvent,
  TimeMachinePage,
  TimeMachineSnapshot,
  Workspace,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const PAGE_LIMIT = 100;
const MAX_DAYS = 366;
const DAY_MS = 86_400_000;
const SNAPSHOT_STATE: Record<string, string> = {
  planned: "计划中",
  accepted: "已验收",
  archived: "已归档",
};
const SNAPSHOT_REASON: Record<string, string> = {
  version_history_not_recorded: "该对象没有按版本保存的历史",
  snapshot_not_recorded: "该事件没有记录对象状态快照",
  no_recorded_version: "当时还没有版本记录",
  not_recorded_yet: "该版本在所选时刻尚未记录",
  object_deleted: "对象已删除或不可见",
};
const KINDS = [
  ["paper", "文献"],
  ["note", "笔记"],
  ["task", "任务"],
  ["milestone", "里程碑"],
  ["meeting", "组会"],
  ["submission", "投稿"],
  ["glossary", "术语"],
  ["project", "项目"],
  ["reader", "阅读"],
] as const;

function utcToday(): string {
  return new Date().toISOString().slice(0, 10);
}

function parseDay(value: string): number | null {
  const at = Date.parse(`${value}T00:00:00.000Z`);
  return Number.isNaN(at) ? null : at;
}

function addDays(date: string, days: number): string {
  const at = parseDay(date);
  if (at === null) {
    return date;
  }
  return new Date(at + days * DAY_MS).toISOString().slice(0, 10);
}

function dayCount(since: string, until: string): number {
  const start = parseDay(since);
  const end = parseDay(until);
  if (start === null || end === null || end < start) {
    return 0;
  }
  return Math.round((end - start) / DAY_MS) + 1;
}

function asSince(date: string): string {
  return `${date}T00:00:00.000Z`;
}

function asUntil(date: string): string {
  return `${date}T23:59:59.999Z`;
}

/** Instants are stored and shown in UTC; an invalid value never becomes "NaN". */
function utcTime(iso: string): string {
  const at = Date.parse(iso);
  if (Number.isNaN(at)) {
    return "时间未知";
  }
  return `${new Date(at).toISOString().slice(11, 19)} UTC`;
}

function dayOf(iso: string): string {
  return iso.slice(0, 10);
}

function emptyPage(since: string, until: string): TimeMachinePage {
  return {
    items: [],
    since: asSince(since),
    until: asUntil(until),
    limit: PAGE_LIMIT,
    has_more: false,
    next_cursor: null,
  };
}

function EmptyTimeline() {
  return (
    <div className="empty" data-testid="time-machine-empty">
      这个时间范围内没有记录的事件。可以换一个范围或清除筛选。
    </div>
  );
}

function SnapshotView({ data }: { data: TimeMachineSnapshot }) {
  return (
    <div
      className="stack small"
      role="region"
      aria-label="当时版本快照"
      data-testid="time-machine-snapshot-view"
    >
      <span className="muted">
        事件时刻 {utcTime(data.as_of)} 已记录的版本（不根据今天的数据反推）
      </span>
      {data.items.map((item) => (
        <div className="list-item" key={`${item.object_type}:${item.object_id}`} data-testid="snapshot-version">
          <div className="row-between">
            <strong>{item.label}</strong>
            {item.state && (
              <span className="badge queued">
                {SNAPSHOT_STATE[item.state] ?? item.state}
              </span>
            )}
          </div>
          <span className="muted small">
            版本 {item.version} · 记录于 {utcTime(item.recorded_at)}
          </span>
          {item.object_route && (
            <Link href={item.object_route} className="small">
              打开这个对象
            </Link>
          )}
          {Object.keys(item.details).length > 0 && (
            <details className="small">
              <summary>当时记录的字段</summary>
              <pre className="small" style={{ whiteSpace: "pre-wrap" }}>
                {JSON.stringify(item.details, null, 2)}
              </pre>
            </details>
          )}
        </div>
      ))}
      {data.unavailable.map((item) => (
        <div className="notice warn small" key={`${item.object_type}:${item.object_id}`} data-testid="snapshot-unavailable">
          <strong>{item.label}</strong>
          <span className="muted">{SNAPSHOT_REASON[item.reason] ?? item.reason}</span>
        </div>
      ))}
    </div>
  );
}

function EventRow({
  event,
  selected,
  snapshot,
  snapshotError,
  snapshotLoading,
  onSnapshot,
}: {
  event: TimeMachineEvent;
  selected: boolean;
  snapshot: TimeMachineSnapshot | null;
  snapshotError: ApiFailure | null;
  snapshotLoading: boolean;
  onSnapshot: (event: TimeMachineEvent) => void;
}) {
  const route = event.object_route ?? `/projects/${event.project_id}`;
  return (
    <li
      className="list-item stack"
      data-testid="time-machine-event"
      data-event-type={event.event_type}
      data-project-id={event.project_id}
    >
      <div className="row-between">
        <div className="row">
          <Link href={route} data-testid="time-machine-event-link">
            {event.label}
          </Link>
          <span className="muted small">{event.project_name ?? "未知项目"}</span>
          {event.project_archived && <span className="badge cancelled">已归档（历史）</span>}
        </div>
        <time dateTime={event.created_at}>{utcTime(event.created_at)}</time>
      </div>
      <div className="row">
        <span className="muted small">{event.actor_name ?? "系统"}</span>
        <span className="muted small">{event.event_type}</span>
        <button
          type="button"
          className="small"
          data-testid="time-machine-snapshot"
          aria-expanded={selected}
          onClick={() => onSnapshot(event)}
        >
          {snapshotLoading && selected ? "读取中…" : "查看当时版本"}
        </button>
      </div>
      {selected && snapshotError && <ErrorNotice error={snapshotError} />}
      {selected && snapshot && <SnapshotView data={snapshot} />}
    </li>
  );
}

function Machine({ workspaceId }: { workspaceId: string }) {
  const router = useRouter();
  const today = utcToday();
  const [sinceDate, setSinceDate] = useState(addDays(today, -13));
  const [untilDate, setUntilDate] = useState(today);
  const [projectFilter, setProjectFilter] = useState("");
  const [kindFilter, setKindFilter] = useState("");
  const [actorFilter, setActorFilter] = useState("");
  const [selectedDay, setSelectedDay] = useState(0);
  const [extra, setExtra] = useState<TimeMachineEvent[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [moreLoading, setMoreLoading] = useState(false);
  const [moreError, setMoreError] = useState<ApiFailure | null>(null);
  const [snapshot, setSnapshot] = useState<TimeMachineSnapshot | null>(null);
  const [snapshotFor, setSnapshotFor] = useState<string | null>(null);
  const [snapshotError, setSnapshotError] = useState<ApiFailure | null>(null);
  const [snapshotLoading, setSnapshotLoading] = useState(false);

  const projects = useResource(
    () => api<Project[]>(`/workspaces/${workspaceId}/projects`),
    workspaceId,
  );
  const members = useResource(
    () => api<Member[]>(`/workspaces/${workspaceId}/members`),
    workspaceId,
  );

  const days = dayCount(sinceDate, untilDate);
  const rangeValid = days >= 1 && days <= MAX_DAYS;
  const query = useMemo(() => {
    const params = new URLSearchParams({
      since: asSince(sinceDate),
      until: asUntil(untilDate),
      limit: String(PAGE_LIMIT),
    });
    if (projectFilter) params.set("project_id", projectFilter);
    if (kindFilter) params.set("kind", kindFilter);
    if (actorFilter) params.set("actor_id", actorFilter);
    return params.toString();
  }, [sinceDate, untilDate, projectFilter, kindFilter, actorFilter]);

  const first = useResource(
    () =>
      rangeValid
        ? api<TimeMachinePage>(`/workspaces/${workspaceId}/time-machine?${query}`)
        : Promise.resolve(emptyPage(sinceDate, untilDate)),
    `${workspaceId}:${query}:${rangeValid}`,
  );

  // A new query starts a new cursor chain; appended pages belong to the old one. Bump the
  // sequence so a page already in flight is dropped instead of appended to the new chain.
  const loadSeq = useRef(0);
  const snapshotSeq = useRef(0);
  const queryRef = useRef(query);
  queryRef.current = query;
  useEffect(() => {
    loadSeq.current += 1;
    setExtra([]);
    setMoreError(null);
    setMoreLoading(false);
    setCursor(first.data?.next_cursor ?? null);
  }, [first.data]);

  useEffect(
    () => () => {
      loadSeq.current += 1;
      snapshotSeq.current += 1;
    },
    [],
  );

  useEffect(() => {
    setSelectedDay((current) => Math.min(current, Math.max(0, days - 1)));
  }, [days]);

  const items = useMemo(
    () => [...(first.data?.items ?? []), ...extra],
    [first.data, extra],
  );
  const groups = useMemo(() => {
    const byDay = new Map<string, TimeMachineEvent[]>();
    for (const item of items) {
      const key = dayOf(item.created_at);
      byDay.set(key, [...(byDay.get(key) ?? []), item]);
    }
    return [...byDay.entries()].sort(([left], [right]) => left.localeCompare(right));
  }, [items]);

  const selectedDate = addDays(sinceDate, Math.min(selectedDay, Math.max(0, days - 1)));

  const loadMore = useCallback(async () => {
    if (!cursor) {
      return;
    }
    const seq = loadSeq.current + 1;
    loadSeq.current = seq;
    const requestedQuery = query;
    const requestedCursor = cursor;
    setMoreLoading(true);
    setMoreError(null);
    const isCurrent = () => seq === loadSeq.current && requestedQuery === queryRef.current;
    try {
      const page = await api<TimeMachinePage>(
        `/workspaces/${workspaceId}/time-machine?${requestedQuery}&cursor=${encodeURIComponent(requestedCursor)}`,
      );
      if (!isCurrent()) return;
      setExtra((previous) => [...previous, ...page.items]);
      setCursor(page.next_cursor);
    } catch (failure) {
      if (!isCurrent()) return;
      if (failure instanceof ApiFailure && failure.status === 401) {
        router.replace("/login");
        return;
      }
      setMoreError(failure as ApiFailure);
    } finally {
      if (isCurrent()) setMoreLoading(false);
    }
  }, [cursor, query, router, workspaceId]);

  const showSnapshot = useCallback(
    async (event: TimeMachineEvent) => {
      const seq = snapshotSeq.current + 1;
      snapshotSeq.current = seq;
      setSnapshotFor(event.id);
      setSnapshot(null);
      setSnapshotError(null);
      setSnapshotLoading(true);
      try {
        const next = await api<TimeMachineSnapshot>(
          `/workspaces/${workspaceId}/time-machine/snapshot?event_id=${event.id}`,
        );
        if (seq !== snapshotSeq.current) return;
        setSnapshot(next);
      } catch (failure) {
        if (seq !== snapshotSeq.current) return;
        setSnapshotError(failure as ApiFailure);
      } finally {
        if (seq === snapshotSeq.current) setSnapshotLoading(false);
      }
    },
    [workspaceId],
  );

  const loading = first.loading;

  return (
    <section className="panel stack" aria-label="研究时间机器" data-testid="time-machine">
      <div className="row-between">
        <h2>研究时间机器</h2>
        <span className="muted small" role="status" aria-live="polite">
          {loading ? "加载中…" : `已加载 ${items.length} 条事件（UTC）`}
        </span>
      </div>

      <div className="row" role="group" aria-label="时间机器筛选">
        <label>
          开始日期（UTC）
          <input
            type="date"
            value={sinceDate}
            data-testid="time-machine-since"
            onChange={(event) => setSinceDate(event.target.value)}
          />
        </label>
        <label>
          结束日期（UTC）
          <input
            type="date"
            value={untilDate}
            data-testid="time-machine-until"
            onChange={(event) => setUntilDate(event.target.value)}
          />
        </label>
        <label>
          按项目筛选
          <select
            value={projectFilter}
            data-testid="time-machine-project"
            onChange={(event) => setProjectFilter(event.target.value)}
          >
            <option value="">全部项目</option>
            {projects.data?.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
                {project.status === "archived" ? "（已归档）" : ""}
              </option>
            ))}
          </select>
        </label>
        <label>
          按类型筛选
          <select
            value={kindFilter}
            data-testid="time-machine-kind"
            onChange={(event) => setKindFilter(event.target.value)}
          >
            <option value="">全部类型</option>
            {KINDS.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          按成员筛选
          <select
            value={actorFilter}
            data-testid="time-machine-actor"
            onChange={(event) => setActorFilter(event.target.value)}
          >
            <option value="">全部成员</option>
            {members.data?.map((member) => (
              <option key={member.user_id} value={member.user_id}>
                {member.display_name}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="stack">
        <label htmlFor="time-machine-slider">浏览日期（键盘左右键也可移动）</label>
        <input
          id="time-machine-slider"
          type="range"
          min={0}
          max={Math.max(0, days - 1)}
          step={1}
          value={Math.min(selectedDay, Math.max(0, days - 1))}
          disabled={days <= 1}
          data-testid="time-machine-slider"
          aria-label="浏览日期"
          aria-valuetext={`${selectedDate}（UTC）`}
          onChange={(event) => setSelectedDay(Number(event.target.value))}
        />
        <span className="muted small" data-testid="time-machine-selected-day">
          当前浏览：{selectedDate}（UTC）
        </span>
      </div>

      {!rangeValid && (
        <div className="notice error" role="alert" data-testid="time-machine-range-error">
          请选择 1 至 {MAX_DAYS} 天的有效范围，且结束日期不早于开始日期。
        </div>
      )}
      {first.error && <ErrorNotice error={first.error} onRetry={first.reload} />}
      {loading && <Loading label="加载事件…" />}

      {rangeValid && !loading && !first.error && items.length === 0 && <EmptyTimeline />}

      {groups.map(([date, events]) => (
        <section
          key={date}
          className="stack"
          data-testid="time-machine-day"
          data-date={date}
          data-selected={date === selectedDate ? "true" : "false"}
          aria-label={`${date}（UTC）的事件，共 ${events.length} 条`}
        >
          <h3>
            {date}（UTC）<span className="muted small"> · {events.length} 条</span>
          </h3>
          <ul className="list">
            {events.map((event) => (
              <EventRow
                key={event.id}
                event={event}
                selected={snapshotFor === event.id}
                snapshot={snapshotFor === event.id ? snapshot : null}
                snapshotError={snapshotFor === event.id ? snapshotError : null}
                snapshotLoading={snapshotLoading}
                onSnapshot={(item) => void showSnapshot(item)}
              />
            ))}
          </ul>
        </section>
      ))}

      {moreError && <ErrorNotice error={moreError} onRetry={() => void loadMore()} />}
      {first.data?.has_more && (
        <div className="row">
          <button
            type="button"
            onClick={() => void loadMore()}
            disabled={moreLoading || !cursor}
            data-testid="time-machine-more"
          >
            {moreLoading ? "加载中…" : "加载更多事件"}
          </button>
        </div>
      )}
    </section>
  );
}

export function TimeMachine() {
  const workspaces = useResource(() => api<Workspace[]>("/workspaces"), "workspaces");
  const [workspaceId, setWorkspaceId] = useState<string | null>(null);

  useEffect(() => {
    if (!workspaceId && workspaces.data?.length) {
      setWorkspaceId(workspaces.data[0].id);
    }
  }, [workspaces.data, workspaceId]);

  if (workspaces.loading) {
    return <Loading />;
  }
  if (workspaces.error) {
    return <ErrorNotice error={workspaces.error} onRetry={workspaces.reload} />;
  }
  if (!workspaces.data || workspaces.data.length === 0) {
    return <div className="empty">你还没有工作区。</div>;
  }

  return (
    <div className="stack">
      {workspaces.data.length > 1 && (
        <label style={{ width: "auto" }}>
          工作区
          <select
            value={workspaceId ?? workspaces.data[0].id}
            onChange={(event) => setWorkspaceId(event.target.value)}
          >
            {workspaces.data.map((workspace) => (
              <option key={workspace.id} value={workspace.id}>
                {workspace.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {workspaceId && <Machine key={workspaceId} workspaceId={workspaceId} />}
    </div>
  );
}
