"use client";

import { type FormEvent, type PointerEvent as ReactPointerEvent, useMemo, useRef, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import {
  addDays,
  daysBetween,
  endOfMonth,
  mondayOf,
  monthCells,
  overlaps,
  shiftMonth,
  shortDate,
  spanFromFields,
  startOfMonth,
  taskSpan,
  thisMonth,
  todayIso,
} from "@/lib/taskDates";
import { STATUS_LABELS } from "@/lib/taskLabels";
import type { Task, TasksPage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const DAYS = 56; // eight Monday-first weeks
const SHIFT = 28; // half a window
const MAX_CHIPS = 3;
const LIMIT = 200;

type DragMode = "move" | "start" | "due";
type Drag = {
  task: Task;
  mode: DragMode;
  startX: number;
  dayWidth: number;
  originStart: string;
  originDue: string;
  delta: number;
  pointerId: number;
};
type Preview = { id: string; start: string; due: string };

function datesOf(fields: { start: string | null; due: string | null }) {
  const span = spanFromFields(fields.start, fields.due);
  return span ? `${shortDate(span.start)} → ${shortDate(span.due)}` : "没有日期";
}

function fieldsFor(drag: Drag, delta: number): { start: string | null; due: string | null } {
  if (drag.mode === "move") {
    return {
      start: drag.task.start_date ? addDays(drag.task.start_date, delta) : null,
      due: drag.task.due_date ? addDays(drag.task.due_date, delta) : null,
    };
  }
  if (drag.mode === "start") {
    const next = addDays(drag.originStart, delta);
    return { start: next > drag.originDue ? drag.originDue : next, due: drag.task.due_date };
  }
  const next = addDays(drag.originDue, delta);
  return { start: drag.task.start_date, due: next < drag.originStart ? drag.originStart : next };
}

function DateEditor({
  task,
  projectId,
  onSaved,
  onCancel,
}: {
  task: Task;
  projectId: string;
  onSaved: () => Promise<void>;
  onCancel: () => void;
}) {
  const [start, setStart] = useState(task.start_date ?? "");
  const [due, setDue] = useState(task.due_date ?? "");
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/tasks/${task.id}`, "PATCH", {
        expected_version: task.version,
        start_date: start || null,
        due_date: due || null,
      });
      await onSaved();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack small schedule-dates" onSubmit={(event) => void submit(event)}>
      <div className="row">
        <label>
          开始日期
          <input
            type="date"
            value={start}
            disabled={busy}
            onChange={(event) => setStart(event.target.value)}
          />
        </label>
        <label>
          期限
          <input
            type="date"
            value={due}
            disabled={busy}
            onChange={(event) => setDue(event.target.value)}
          />
        </label>
      </div>
      <div className="row">
        <button className="primary" disabled={busy}>
          保存日期
        </button>
        <button type="button" disabled={busy} onClick={onCancel}>
          取消
        </button>
      </div>
      {error && <ErrorNotice error={error} />}
    </form>
  );
}

type ScheduleProps = {
  view: "timeline" | "calendar";
  projectId: string;
  assignee: string;
  canWrite: boolean;
  refresh: string;
  onChanged: () => Promise<void>;
};

export function TaskSchedule({ view, projectId, assignee, canWrite, refresh, onChanged }: ScheduleProps) {
  const query = `/projects/${projectId}/tasks?limit=${LIMIT}${assignee ? `&assignee=${assignee}` : ""}`;
  const page = useResource(
    () => api<TasksPage>(query),
    `${projectId}:${assignee}:${refresh}:${view}`,
  );
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [saving, setSaving] = useState<string | null>(null);
  const [windowStart, setWindowStart] = useState(() => mondayOf(todayIso()));
  const [month, setMonth] = useState(thisMonth);
  const [selectedDay, setSelectedDay] = useState<string | null>(null);
  const drag = useRef<Drag | null>(null);
  const today = todayIso();

  const tasks = page.data?.items ?? [];
  const timed = useMemo(
    () => tasks.flatMap((task) => {
      const span = taskSpan(task);
      return span ? [{ task, span }] : [];
    }),
    [tasks],
  );
  const undated = tasks.filter((task) => taskSpan(task) === null);

  function displaySpan(task: Task) {
    if (preview?.id === task.id) {
      return { start: preview.start, due: preview.due };
    }
    return taskSpan(task);
  }

  async function saved() {
    setEditing(null);
    await page.reload();
    await onChanged();
  }

  async function saveDates(task: Task, start: string | null, due: string | null) {
    setSaving(task.id);
    setError(null);
    setMessage(null);
    try {
      await sendJson(`/projects/${projectId}/tasks/${task.id}`, "PATCH", {
        expected_version: task.version,
        start_date: start,
        due_date: due,
      });
      setPreview(null);
      await saved();
    } catch (failure) {
      setPreview(null);
      if (failure instanceof ApiFailure && failure.code === "version_conflict") {
        setMessage("任务已被他人修改，已重新加载。");
        await page.reload();
      } else {
        setError(failure as ApiFailure);
      }
    } finally {
      setSaving(null);
    }
  }

  function beginDrag(event: ReactPointerEvent<HTMLDivElement>, task: Task, mode: DragMode) {
    if (event.button !== 0 || !canWrite || !task.editable) return;
    const span = taskSpan(task);
    const track = event.currentTarget.parentElement;
    if (!span || !track) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = {
      task,
      mode,
      startX: event.clientX,
      dayWidth: Math.max(track.getBoundingClientRect().width / DAYS, 1),
      originStart: span.start,
      originDue: span.due,
      delta: 0,
      pointerId: event.pointerId,
    };
    setPreview({ id: task.id, start: span.start, due: span.due });
  }

  function moveDrag(event: ReactPointerEvent<HTMLDivElement>) {
    const current = drag.current;
    if (!current || event.pointerId !== current.pointerId) return;
    const delta = Math.round((event.clientX - current.startX) / current.dayWidth);
    if (delta === current.delta) return;
    current.delta = delta;
    const fields = fieldsFor(current, delta);
    const span = spanFromFields(fields.start, fields.due);
    if (span) setPreview({ id: current.task.id, start: span.start, due: span.due });
  }

  function endDrag(event: ReactPointerEvent<HTMLDivElement>) {
    const current = drag.current;
    if (!current || event.pointerId !== current.pointerId) return;
    drag.current = null;
    const fields = fieldsFor(current, current.delta);
    if (current.delta === 0) {
      setPreview(null);
      return;
    }
    void saveDates(current.task, fields.start, fields.due);
  }

  function cancelDrag() {
    drag.current = null;
    setPreview(null);
  }

  const total = page.data?.total ?? 0;
  return (
    <div className="stack schedule" data-testid="task-schedule">
      {message && (
        <p className="badge queued" role="status" data-testid="schedule-message">
          {message}
        </p>
      )}
      {error && <ErrorNotice error={error} />}
      {page.loading && <Loading />}
      {page.error && <ErrorNotice error={page.error} onRetry={page.reload} />}
      {page.data && total > LIMIT && (
        <p className="small" data-testid="schedule-truncated">
          项目有 {total} 个符合条件的任务，这两个视图只显示前 {LIMIT} 个。
        </p>
      )}
      {page.data && tasks.length === 0 && <div className="empty">还没有任务。</div>}
      {page.data && tasks.length > 0 && view === "timeline" && (
        <TimelineView
          projectId={projectId}
          timed={timed}
          undated={undated}
          windowStart={windowStart}
          today={today}
          onPrev={() => setWindowStart(addDays(windowStart, -SHIFT))}
          onNext={() => setWindowStart(addDays(windowStart, SHIFT))}
          onToday={() => setWindowStart(mondayOf(today))}
          displaySpan={displaySpan}
          canDrag={canWrite}
          saving={saving}
          editing={editing}
          onEdit={setEditing}
          onSaved={saved}
          onCancel={() => setEditing(null)}
          beginDrag={beginDrag}
          moveDrag={moveDrag}
          endDrag={endDrag}
          cancelDrag={cancelDrag}
        />
      )}
      {page.data && tasks.length > 0 && view === "calendar" && (
        <CalendarView
          projectId={projectId}
          tasks={tasks}
          month={month}
          today={today}
          selectedDay={selectedDay}
          onSelectDay={setSelectedDay}
          onShiftMonth={(delta) => {
            setMonth((value) => shiftMonth(value, delta));
            setSelectedDay(null);
          }}
          onToday={() => {
            setMonth(thisMonth());
            setSelectedDay(todayIso());
          }}
          displaySpan={displaySpan}
          canWrite={canWrite}
          editing={editing}
          onEdit={setEditing}
          onSaved={saved}
          onCancel={() => setEditing(null)}
        />
      )}
    </div>
  );
}

function TaskDates({ task, projectId, editing, onEdit, onSaved, onCancel }: {
  task: Task;
  projectId: string;
  editing: string | null;
  onEdit: (id: string | null) => void;
  onSaved: () => Promise<void>;
  onCancel: () => void;
}) {
  if (editing === task.id && task.editable) {
    return <DateEditor task={task} projectId={projectId} onSaved={onSaved} onCancel={onCancel} />;
  }
  if (!task.editable) return null;
  return (
    <button type="button" className="small" data-testid="task-dates-edit" onClick={() => onEdit(task.id)}>
      调整日期
    </button>
  );
}

function Undated({ tasks, projectId, editing, canWrite, onEdit, onSaved, onCancel }: {
  tasks: Task[];
  projectId: string;
  editing: string | null;
  canWrite: boolean;
  onEdit: (id: string | null) => void;
  onSaved: () => Promise<void>;
  onCancel: () => void;
}) {
  if (tasks.length === 0) return null;
  return (
    <section className="stack" data-testid="task-undated">
      <h3>未安排日期</h3>
      <ul className="list">
        {tasks.map((task) => (
          <li className="list-item" key={task.id}>
            <strong>{task.title}</strong>
            <div className="row small muted">
              {STATUS_LABELS[task.status]}
              {task.overdue && <span className="badge failed">已逾期</span>}
            </div>
            {canWrite && (
              <TaskDates task={task} projectId={projectId} editing={editing} onEdit={onEdit} onSaved={onSaved} onCancel={onCancel} />
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

type TimelineProps = {
  projectId: string;
  timed: { task: Task; span: { start: string; due: string } }[];
  undated: Task[];
  windowStart: string;
  today: string;
  onPrev: () => void;
  onNext: () => void;
  onToday: () => void;
  displaySpan: (task: Task) => { start: string; due: string } | null;
  canDrag: boolean;
  saving: string | null;
  editing: string | null;
  onEdit: (id: string | null) => void;
  onSaved: () => Promise<void>;
  onCancel: () => void;
  beginDrag: (event: ReactPointerEvent<HTMLDivElement>, task: Task, mode: DragMode) => void;
  moveDrag: (event: ReactPointerEvent<HTMLDivElement>) => void;
  endDrag: (event: ReactPointerEvent<HTMLDivElement>) => void;
  cancelDrag: () => void;
};

function TimelineView({
  projectId,
  timed,
  undated,
  windowStart,
  today,
  onPrev,
  onNext,
  onToday,
  displaySpan,
  canDrag,
  saving,
  editing,
  onEdit,
  onSaved,
  onCancel,
  beginDrag,
  moveDrag,
  endDrag,
  cancelDrag,
}: TimelineProps) {
  const windowEnd = addDays(windowStart, DAYS - 1);
  const rows = timed
    .filter(({ span }) => overlaps(span, windowStart, windowEnd))
    .sort(
      (left, right) =>
        left.span.start.localeCompare(right.span.start) ||
        right.task.created_at.localeCompare(left.task.created_at),
    );
  const todayLeft = daysBetween(windowStart, today) / DAYS;
  const weeks = Array.from({ length: 8 }, (_, index) => addDays(windowStart, index * 7));

  return (
    <>
      <div className="row-between">
        <strong>
          {shortDate(windowStart)} — {shortDate(windowEnd)}
        </strong>
        <div className="row small">
          <button type="button" onClick={onPrev} data-testid="timeline-prev">上一段</button>
          <button type="button" onClick={onToday} data-testid="timeline-today">回到本周</button>
          <button type="button" onClick={onNext} data-testid="timeline-next">下一段</button>
        </div>
      </div>
      <div className="gantt" data-testid="gantt">
        <div className="gantt-row gantt-head">
          <div className="gantt-label muted small">任务</div>
          <div className="gantt-track">
            {weeks.map((week) => (
              <span
                key={week}
                className="gantt-week"
                style={{ left: `${(daysBetween(windowStart, week) / DAYS) * 100}%` }}
              >
                {shortDate(week)}
              </span>
            ))}
            {todayLeft >= 0 && todayLeft < 1 && (
              <span className="gantt-today" style={{ left: `${todayLeft * 100}%` }} aria-hidden="true" />
            )}
          </div>
        </div>
        {rows.map(({ task, span }) => {
          const shown = displaySpan(task) ?? span;
          const from = shown.due < windowStart ? windowStart : shown.start < windowStart ? windowStart : shown.start;
          const to = shown.start > windowEnd ? windowEnd : shown.due > windowEnd ? windowEnd : shown.due;
          const left = (daysBetween(windowStart, from) / DAYS) * 100;
          const width = ((daysBetween(from, to) + 1) / DAYS) * 100;
          const editable = canDrag && task.editable;
          return (
            <div className="gantt-row" key={task.id} data-testid="gantt-row" data-task-id={task.id}>
              <div className="gantt-label">
                <strong>{task.title}</strong>
                <span className="muted small">
                  {STATUS_LABELS[task.status]}
                  {task.overdue && " · 已逾期"}
                </span>
                <span className="muted small">
                  {task.assignee_id ? task.assignee_name ?? "未知用户" : "未分配"}
                </span>
                <span className="muted small" data-testid="gantt-dates">
                  {datesOf(shown)}
                  {saving === task.id && " · 保存中"}
                </span>
                {editable && (
                  <TaskDates task={task} projectId={projectId} editing={editing} onEdit={onEdit} onSaved={onSaved} onCancel={onCancel} />
                )}
              </div>
              <div className="gantt-track">
                <div
                  className={`gantt-bar status-${task.status}${editable ? "" : " readonly"}`}
                  style={{ left: `${left}%`, width: `${width}%` }}
                  data-testid="task-bar"
                  data-task-id={task.id}
                  data-start={shown.start}
                  data-due={shown.due}
                  data-editable={editable ? "true" : "false"}
                  aria-label={`${task.title}，${shown.start} 至 ${shown.due}${editable ? "，可拖动调整" : ""}`}
                  onPointerDown={(event) => {
                    const mode = ((event.target as HTMLElement).dataset.mode ?? "move") as DragMode;
                    beginDrag(event, task, mode);
                  }}
                  onPointerMove={moveDrag}
                  onPointerUp={endDrag}
                  onPointerCancel={cancelDrag}
                >
                  {editable && <span className="gantt-handle left" data-mode="start" aria-hidden="true" />}
                  <span className="gantt-bar-title">
                    {shown.start < windowStart && "‹ "}
                    {task.title}
                    {shown.due > windowEnd && " ›"}
                  </span>
                  {editable && <span className="gantt-handle right" data-mode="due" aria-hidden="true" />}
                </div>
              </div>
            </div>
          );
        })}
        {rows.length === 0 && <div className="empty">这个时间窗口没有排期任务。</div>}
      </div>
      <Undated tasks={undated} projectId={projectId} editing={editing} canWrite={canDrag} onEdit={onEdit} onSaved={onSaved} onCancel={onCancel} />
    </>
  );
}

type CalendarProps = {
  projectId: string;
  tasks: Task[];
  month: { year: number; month: number };
  today: string;
  selectedDay: string | null;
  onSelectDay: (day: string | null) => void;
  onShiftMonth: (delta: number) => void;
  onToday: () => void;
  displaySpan: (task: Task) => { start: string; due: string } | null;
  canWrite: boolean;
  editing: string | null;
  onEdit: (id: string | null) => void;
  onSaved: () => Promise<void>;
  onCancel: () => void;
};

function CalendarView({
  projectId,
  tasks,
  month,
  today,
  selectedDay,
  onSelectDay,
  onShiftMonth,
  onToday,
  displaySpan,
  canWrite,
  editing,
  onEdit,
  onSaved,
  onCancel,
}: CalendarProps) {
  const cells = monthCells(month);
  const first = startOfMonth(month);
  const last = endOfMonth(month);
  const byDay = new Map<string, Task[]>();
  for (const task of tasks) {
    const span = taskSpan(task);
    if (!span) continue;
    const from = span.start < first ? first : span.start;
    const to = span.due > last ? last : span.due;
    if (from > to) continue;
    for (let day = from; day <= to; day = addDays(day, 1)) {
      const list = byDay.get(day) ?? [];
      list.push(task);
      byDay.set(day, list);
    }
  }
  const selected = selectedDay ? byDay.get(selectedDay) ?? [] : [];
  const undated = tasks.filter((task) => taskSpan(task) === null);

  return (
    <>
      <div className="row-between">
        <strong data-testid="calendar-title">
          {month.year} 年 {month.month + 1} 月
        </strong>
        <div className="row small">
          <button type="button" onClick={() => onShiftMonth(-1)} data-testid="calendar-prev">上个月</button>
          <button type="button" onClick={onToday} data-testid="calendar-today">今天</button>
          <button type="button" onClick={() => onShiftMonth(1)} data-testid="calendar-next">下个月</button>
        </div>
      </div>
      <div className="calendar" data-testid="calendar">
        {["一", "二", "三", "四", "五", "六", "日"].map((name) => (
          <div key={name} className="calendar-weekday">{name}</div>
        ))}
        {cells.map((day) => {
          const items = byDay.get(day) ?? [];
          const inMonth = day >= first && day <= last;
          return (
            <div
              key={day}
              className={`calendar-cell${inMonth ? "" : " outside"}${day === today ? " today" : ""}`}
              data-testid="calendar-cell"
              data-date={day}
            >
              <button
                type="button"
                className="calendar-day"
                aria-label={`${day}${items.length ? `，${items.length} 个任务` : ""}`}
                onClick={() => onSelectDay(day)}
              >
                {Number(day.slice(8))}
              </button>
              {items.slice(0, MAX_CHIPS).map((task) => {
                const span = displaySpan(task) ?? taskSpan(task);
                return (
                  <button
                    key={task.id}
                    type="button"
                    className={`calendar-chip status-${task.status}`}
                    data-testid="calendar-chip"
                    title={span ? datesOf(span) : undefined}
                    onClick={() => onSelectDay(day)}
                  >
                    {task.title}
                  </button>
                );
              })}
              {items.length > MAX_CHIPS && (
                <button type="button" className="small" onClick={() => onSelectDay(day)}>
                  还有 {items.length - MAX_CHIPS} 个
                </button>
              )}
            </div>
          );
        })}
      </div>
      {selectedDay && (
        <section className="stack" data-testid="calendar-day-detail">
          <h3>{shortDate(selectedDay)} · {selected.length} 个任务</h3>
          {selected.length === 0 && <p className="muted small">这一天没有任务。</p>}
          <ul className="list">
            {selected.map((task) => {
              const span = displaySpan(task) ?? taskSpan(task);
              return (
                <li className="list-item" key={task.id}>
                  <strong>{task.title}</strong>
                  <span className="muted small">
                    {STATUS_LABELS[task.status]}
                    {span && ` · ${datesOf(span)}`}
                    {task.assignee_id ? ` · ${task.assignee_name ?? "未知用户"}` : ""}
                  </span>
                  {canWrite && (
                    <TaskDates task={task} projectId={projectId} editing={editing} onEdit={onEdit} onSaved={onSaved} onCancel={onCancel} />
                  )}
                </li>
              );
            })}
          </ul>
        </section>
      )}
      <Undated tasks={undated} projectId={projectId} editing={editing} canWrite={canWrite} onEdit={onEdit} onSaved={onSaved} onCancel={onCancel} />
    </>
  );
}
