/** Calendar dates for tasks. They are plain YYYY-MM-DD labels, not instants (specs/004 2.4). */

import type { Task } from "./types";

const DAY_MS = 24 * 60 * 60 * 1000;

export function pad(value: number): string {
  return String(value).padStart(2, "0");
}

export function isoDate(date: Date): string {
  return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())}`;
}

export function parseIso(value: string): Date {
  return new Date(`${value}T00:00:00Z`);
}

export function addDays(value: string, days: number): string {
  const date = parseIso(value);
  return isoDate(new Date(date.getTime() + days * DAY_MS));
}

export function daysBetween(from: string, to: string): number {
  return Math.round((parseIso(to).getTime() - parseIso(from).getTime()) / DAY_MS);
}

export function todayIso(): string {
  const now = new Date();
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** Monday of the week containing the date. */
export function mondayOf(value: string): string {
  const date = parseIso(value);
  const offset = (date.getUTCDay() + 6) % 7;
  return addDays(value, -offset);
}

export function startOfMonth(value: { year: number; month: number }): string {
  return `${value.year}-${pad(value.month + 1)}-01`;
}

export function endOfMonth(value: { year: number; month: number }): string {
  return isoDate(new Date(Date.UTC(value.year, value.month + 1, 0)));
}

export function shiftMonth(value: { year: number; month: number }, delta: number) {
  const date = new Date(Date.UTC(value.year, value.month + delta, 1));
  return { year: date.getUTCFullYear(), month: date.getUTCMonth() };
}

export function thisMonth(): { year: number; month: number } {
  const now = new Date();
  return { year: now.getFullYear(), month: now.getMonth() };
}

/** Six Monday-first weeks covering the month, as YYYY-MM-DD. */
export function monthCells(value: { year: number; month: number }): string[] {
  const first = mondayOf(startOfMonth(value));
  return Array.from({ length: 42 }, (_, index) => addDays(first, index));
}

export type Span = { start: string; due: string };

/** A task's occupied dates: a single date when only one end is set, null when undated. */
export function taskSpan(task: Pick<Task, "start_date" | "due_date">): Span | null {
  const start = task.start_date ?? task.due_date;
  const due = task.due_date ?? task.start_date;
  if (!start || !due) return null;
  return { start, due };
}

export function spanFromFields(start: string | null, due: string | null): Span | null {
  return taskSpan({ start_date: start, due_date: due });
}

export function overlaps(span: Span, from: string, to: string): boolean {
  return span.start <= to && span.due >= from;
}

/** Short label for a single date, without the year. */
export function shortDate(value: string): string {
  const date = parseIso(value);
  return `${date.getUTCMonth() + 1}月${date.getUTCDate()}日`;
}
