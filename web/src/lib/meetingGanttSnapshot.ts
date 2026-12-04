import { overlaps, taskSpan, type Span } from "./taskDates";
import type { Task } from "./types";

type SnapshotTask = Pick<Task, "id" | "version" | "title" | "status" | "start_date" | "due_date">;

type SnapshotInput = {
  reportId: string;
  reportVersion: number;
  generatedAt: string;
  window: Span;
  tasks: readonly SnapshotTask[];
  totalTaskCount: number;
};

type ScheduledTask = SnapshotTask & {
  visible: Span;
  clippedStart: boolean;
  clippedDue: boolean;
};

export function buildMeetingGanttSnapshot(input: SnapshotInput) {
  const { start, due } = input.window;
  if (start > due) throw new RangeError("The schedule window must start on or before its end.");

  const scheduled: ScheduledTask[] = [];
  const undated: SnapshotTask[] = [];
  let outsideWindow = 0;

  for (const task of [...input.tasks].sort((left, right) => left.id.localeCompare(right.id, "en"))) {
    const record = {
      id: task.id,
      version: task.version,
      title: task.title,
      status: task.status,
      start_date: task.start_date,
      due_date: task.due_date,
    };
    const span = taskSpan(record);
    if (span === null) {
      undated.push(record);
      continue;
    }
    if (!overlaps(span, start, due)) {
      outsideWindow += 1;
      continue;
    }
    const clippedStart = span.start < start;
    const clippedDue = span.due > due;
    scheduled.push({
      ...record,
      visible: { start: clippedStart ? start : span.start, due: clippedDue ? due : span.due },
      clippedStart,
      clippedDue,
    });
  }

  return {
    reportId: input.reportId,
    reportVersion: input.reportVersion,
    generatedAt: input.generatedAt,
    window: { start, due },
    scheduled,
    undated,
    outsideWindow,
    omittedTaskCount: Math.max(0, input.totalTaskCount - input.tasks.length),
  };
}

export type MeetingGanttSnapshot = ReturnType<typeof buildMeetingGanttSnapshot>;

export type MeetingGanttArchiveSnapshot = Omit<MeetingGanttSnapshot, "generatedAt"> & {
  schemaVersion: 1;
  projectId: string;
  sourceUpdatedAt: string;
};
