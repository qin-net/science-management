"use client";

import { type FormEvent, useEffect, useState } from "react";

import { MeetingRecordingPanel } from "@/components/MeetingRecordingPanel";
import { MeetingPptImport } from "@/components/MeetingPptImport";
import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { meetingZoneLabel, toMeetingLocalInput } from "@/lib/meetingTime";
import type { Meeting, MeetingOccurrence, MeetingsPage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

type Fields = {
  title: string; starts_at: string; location: string; timezone: string;
  repeat: "" | "1" | "2"; repeat_until: string; duration: string;
};

const EMPTY: Fields = {
  title: "", starts_at: "", location: "", timezone: "", repeat: "", repeat_until: "", duration: "",
};

function meetingFields(meeting: Meeting): Fields {
  return {
    title: meeting.title, starts_at: toMeetingLocalInput(meeting.starts_at, meeting.timezone),
    location: meeting.location ?? "", timezone: meeting.timezone ?? "",
    repeat: meeting.repeat_weeks === 1 ? "1" : meeting.repeat_weeks === 2 ? "2" : "",
    repeat_until: meeting.repeat_until ?? "", duration: meeting.duration_minutes?.toString() ?? "",
  };
}

function timingChanged(draft: Fields, previous: Fields) {
  return draft.starts_at !== previous.starts_at || draft.timezone.trim() !== previous.timezone.trim() ||
    (draft.repeat !== "" && previous.timezone === "");
}

function body(draft: Fields, previous?: Fields) {
  return {
    title: draft.title,
    location: draft.location.trim() || null,
    ...(!previous || timingChanged(draft, previous) ? {
      starts_local: draft.starts_at, timezone: draft.timezone.trim() || Intl.DateTimeFormat().resolvedOptions().timeZone,
    } : {}),
    repeat_weeks: draft.repeat ? Number(draft.repeat) : null,
    repeat_until: draft.repeat ? draft.repeat_until : null,
    duration_minutes: draft.duration ? Number(draft.duration) : null,
  };
}

function FieldInputs({
  value,
  onChange,
  disabled,
}: {
  value: Fields;
  onChange: (next: Fields) => void;
  disabled: boolean;
}) {
  const set = <K extends keyof Fields>(key: K, next: Fields[K]) => onChange({ ...value, [key]: next });
  return (
    <>
      <label>
        标题
        <input
          name="title"
          value={value.title}
          maxLength={200}
          required
          disabled={disabled}
          onChange={(event) => set("title", event.target.value)}
        />
      </label>
      <div className="row">
        <label>
          {value.repeat ? "开始时间（首场，组会时区）" : "开始时间（组会时区）"}
          <input
            name="starts_at"
            type="datetime-local"
            value={value.starts_at}
            required
            disabled={disabled}
            onChange={(event) => set("starts_at", event.target.value)}
          />
        </label>
        <label>
          组会时区
          <input
            list="meeting-timezones"
            value={value.timezone}
            maxLength={128}
            placeholder="浏览器时区"
            disabled={disabled}
            onChange={(event) => set("timezone", event.target.value)}
          />
        </label>
        <label>
          地点（文字）
          <input
            name="location"
            value={value.location}
            maxLength={200}
            disabled={disabled}
            onChange={(event) => set("location", event.target.value)}
          />
        </label>
      </div>
      <div className="row">
        <label>
          重复频率
          <select value={value.repeat} disabled={disabled}
            onChange={(event) => set("repeat", event.target.value as Fields["repeat"])}>
            <option value="">仅一次</option>
            <option value="1">每周</option>
            <option value="2">每两周</option>
          </select>
        </label>
        {value.repeat && <label>
          周期结束日期
          <input type="date" value={value.repeat_until} min={value.starts_at.slice(0, 10)} required
            disabled={disabled} onChange={(event) => set("repeat_until", event.target.value)} />
        </label>}
        <label>
          时长（分钟）
          <input type="number" min={1} max={1440} value={value.duration} disabled={disabled}
            onChange={(event) => set("duration", event.target.value)} />
        </label>
      </div>
      {value.repeat && <p className="muted small">按组会时区重复。夏令时跳过的钟表时间将略过该场，重叠时间选较早的一次。</p>}
    </>
  );
}

function MeetingRow({
  meeting,
  projectId,
  onChanged,
}: {
  meeting: Meeting;
  projectId: string;
  onChanged: () => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Fields>(EMPTY);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const [moving, setMoving] = useState<{ id: string; local: string } | null>(null);
  const [recordingOpen, setRecordingOpen] = useState(false);
  const url = `/projects/${projectId}/meetings/${meeting.id}`;
  const zone = meeting.timezone;
  const next = meeting.occurrences[0];
  const displayedStart = next?.starts_at ?? meeting.starts_at;

  async function send(method: "PATCH" | "DELETE" | "POST", payload?: Record<string, unknown>, suffix = ""): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      await sendJson(`${url}${suffix}`, method, payload);
      await onChanged();
      return true;
    } catch (failure) {
      // The draft stays: a conflict must not cost the user what they typed.
      setError(failure as ApiFailure);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    const previous = meetingFields(meeting);
    if ((previous.repeat || draft.repeat) && (timingChanged(draft, previous) ||
        draft.repeat !== previous.repeat || draft.repeat_until !== previous.repeat_until) &&
        !window.confirm("按新规则重新安排未来场次？原定时间仍符合新规则的单次改动会保留。")) return;
    const done = await send("PATCH", {
      expected_version: meeting.version,
      ...body(draft, previous),
    });
    if (done) {
      setEditing(false);
    }
  }

  async function remove() {
    if (window.confirm("删除这个组会？此操作不可恢复。")) {
      await send("DELETE");
    }
  }

  async function cancel() {
    if (window.confirm(meeting.repeat_weeks ? "取消这个组会系列的所有未来场次？" : "取消这个组会？")) {
      await send("POST", { expected_version: meeting.version }, "/cancel");
    }
  }

  async function cancelOccurrence(occurrence: MeetingOccurrence) {
    if (window.confirm("取消这一场组会？")) {
      await send("PATCH", { expected_version: meeting.version, action: "cancel" }, `/occurrences/${occurrence.id}`);
    }
  }

  async function moveOccurrence(event: FormEvent) {
    event.preventDefault();
    if (moving && await send("PATCH", {
      expected_version: meeting.version, action: "move", starts_local: moving.local,
    }, `/occurrences/${moving.id}`)) setMoving(null);
  }

  return (
    <li
      id={`meeting-${meeting.id}`}
      className="list-item"
      data-testid="meeting"
      data-past={meeting.past}
    >
      {editing ? (
        <form className="stack" onSubmit={(event) => void save(event)}>
          <FieldInputs value={draft} onChange={setDraft} disabled={busy} />
          <div className="row">
            <button className="primary" disabled={busy || draft.title.trim() === "" || draft.starts_at === ""}>
              保存
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setEditing(false);
                setError(null);
              }}
            >
              取消
            </button>
          </div>
        </form>
      ) : (
        <>
          <div className="row">
            <strong className="note-body" data-testid="meeting-title">
              {meeting.title}
            </strong>
            {meeting.cancelled_at ? <span className="badge queued">已取消</span> : meeting.past && (
              <span className="badge queued" data-testid="meeting-past">
                已结束
              </span>
            )}
          </div>
          <span className="muted small" data-testid="meeting-time">
            {formatTime(displayedStart)}
          </span>
          {zone && <span className="muted small">{meetingZoneLabel(displayedStart, zone)}</span>}
          {meeting.repeat_weeks && <span className="muted small">
            {meeting.repeat_weeks === 1 ? "每周" : "每两周"} · 至 {meeting.repeat_until}
          </span>}
          {meeting.duration_minutes && <span className="muted small">时长 {meeting.duration_minutes} 分钟</span>}
          {meeting.location && (
            <span className="note-body small" data-testid="meeting-location">
              地点：{meeting.location}
            </span>
          )}
          <span className="muted small">登记人 {meeting.created_by_name}</span>
          {zone && meeting.occurrences.length > 0 && <details>
            <summary>未来场次</summary>
            <ul className="list">
              {meeting.occurrences.map((occurrence) => <li key={occurrence.id} className="stack" data-testid="meeting-occurrence">
                <time dateTime={occurrence.starts_at}>{meetingZoneLabel(occurrence.starts_at, zone)}</time>
                {occurrence.starts_at !== occurrence.original_starts_at && <span className="muted small">
                  原定 {meetingZoneLabel(occurrence.original_starts_at, zone)}
                </span>}
                {moving?.id === occurrence.id ? <form className="row" onSubmit={(event) => void moveOccurrence(event)}>
                  <label>这一场的新时间<input type="datetime-local" required value={moving.local} disabled={busy}
                    onChange={(event) => setMoving({ id: occurrence.id, local: event.target.value })} /></label>
                  <button disabled={busy}>保存改期</button>
                  <button type="button" disabled={busy} onClick={() => setMoving(null)}>取消编辑</button>
                </form> : meeting.editable && <div className="row">
                  <button type="button" disabled={busy} onClick={() => {
                    setMoving({ id: occurrence.id, local: toMeetingLocalInput(occurrence.starts_at, meeting.timezone) });
                  }}>改期这一场</button>
                  <button type="button" disabled={busy} onClick={() => void cancelOccurrence(occurrence)}>取消这一场</button>
                </div>}
              </li>)}
            </ul>
          </details>}
          <details onToggle={(event) => setRecordingOpen(event.currentTarget.open)}>
            <summary>录音、转写、纪要与虚拟导师</summary>
            {recordingOpen && (
              <MeetingRecordingPanel
                projectId={projectId}
                meetingId={meeting.id}
                canWrite={meeting.editable}
              />
            )}
          </details>
        </>
      )}
      {error && <ErrorNotice error={error} />}
      {meeting.editable && !editing && (
        <div className="row">
          {!meeting.cancelled_at && <button
            disabled={busy}
            data-testid="meeting-edit"
            onClick={() => {
              setMoving(null);
              setDraft(meetingFields(meeting));
              setEditing(true);
            }}
          >
            编辑
          </button>}
          {!meeting.past && !meeting.cancelled_at && <button type="button" disabled={busy} onClick={() => void cancel()}>
            {meeting.repeat_weeks ? "取消系列" : "取消组会"}
          </button>}
          {meeting.deletable && (
            <button className="danger" disabled={busy} data-testid="meeting-delete" onClick={() => void remove()}>
              删除
            </button>
          )}
        </div>
      )}
    </li>
  );
}

export function Meetings({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const PAGE = 100;
  const [offset, setOffset] = useState(0);
  const [loaded, setLoaded] = useState<Meeting[]>([]);
  // canWrite is part of the key: archiving the project on this page changes every row's editable flag.
  const page = useResource(
    () => api<MeetingsPage>(`/projects/${projectId}/meetings?limit=${PAGE}&offset=${offset}`),
    `${projectId}:${canWrite}:${offset}`,
  );
  useEffect(() => {
    if (!page.data) return;
    setLoaded((previous) => {
      if (offset === 0) return page.data!.items;
      const seen = new Set(previous.map((meeting) => meeting.id));
      return [...previous, ...page.data!.items.filter((meeting) => !seen.has(meeting.id))];
    });
  }, [page.data, offset]);
  useEffect(() => {
    setOffset(0);
  }, [projectId]);
  const [draft, setDraft] = useState<Fields>(EMPTY);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/meetings`, "POST", body(draft));
      setDraft(EMPTY);
      if (offset === 0) await page.reload();
      else setOffset(0);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  // Upcoming first, soonest on top; finished ones after, newest on top.
  const items = loaded;
  const starts = (meeting: Meeting) => Date.parse(meeting.occurrences[0]?.starts_at ?? meeting.starts_at);
  const upcoming = items.filter((meeting) => !meeting.past && !meeting.cancelled_at).sort((a, b) => starts(a) - starts(b));
  const finished = items.filter((meeting) => meeting.past || meeting.cancelled_at).sort((a, b) => starts(b) - starts(a));

  return (
    <>
    <section className="panel" id="project-meetings" data-testid="meetings-panel">
      <div className="row-between">
        <h2>组会</h2>
        {/* Read-only, so it stays for viewers and archived projects. */}
        <a
          data-testid="export-calendar"
          href={`/api/v1/projects/${projectId}/meetings/calendar.ics`}
          download="meetings.ics"
        >
          导出日历 (.ics)
        </a>
      </div>
      <datalist id="meeting-timezones">
        {["Asia/Shanghai", "Asia/Tokyo", "Europe/London", "Europe/Berlin", "America/New_York",
          "America/Los_Angeles", "Australia/Sydney", "UTC"].map((zone) => <option key={zone} value={zone} />)}
      </datalist>
      {canWrite && (
        <form className="stack" data-testid="meeting-form" onSubmit={(event) => void create(event)}>
          <FieldInputs value={draft} onChange={setDraft} disabled={busy} />
          <div>
            <button className="primary" disabled={busy || draft.title.trim() === "" || draft.starts_at === ""}>
              登记组会
            </button>
          </div>
        </form>
      )}
      {error && <ErrorNotice error={error} />}
      {page.loading && <Loading />}
      {page.error && <ErrorNotice error={page.error} onRetry={page.reload} />}
      {page.data && items.length === 0 && (
        <div className="empty" data-testid="meetings-empty">
          还没有登记组会。
        </div>
      )}
      {page.data && items.length > 0 && (
        <ul className="list">
          {[...upcoming, ...finished].map((meeting) => (
            <MeetingRow
              key={meeting.id}
              meeting={meeting}
              projectId={projectId}
              onChanged={async () => {
                if (offset === 0) await page.reload();
                else setOffset(0);
              }}
            />
          ))}
        </ul>
      )}
      {page.data && page.data.total > items.length && (
        <div className="row small" data-testid="meetings-truncated">
          <span className="muted">
            已显示 {items.length} / {page.data.total} 场组会。
          </span>
          <button
            type="button"
            data-testid="meetings-load-more"
            disabled={page.loading}
            onClick={() => setOffset(items.length)}
          >
            {page.loading ? "加载中…" : "加载更多"}
          </button>
        </div>
      )}
    </section>
    <MeetingPptImport projectId={projectId} canWrite={canWrite} meetings={items} />
    </>
  );
}
