import { api } from "./api";
import type { Milestone, MilestonesPage, Task, TasksPage } from "./types";

export const MEETING_TASK_PAGE_LIMIT = 200;
const MILESTONE_PAGE_LIMIT = 100;
const EDGE_LIMIT = 120;
type MilestoneNode = Pick<Milestone, "id" | "title" | "version" | "updated_at" | "state" | "due_date">;
type TaskNode = Pick<Task, "id" | "title" | "status"> & { version?: number; updated_at?: string };

export type MeetingProjectDiagrams = {
  projectId: string;
  reportId: string;
  reportVersion: number;
  readAt: string;
  milestones: MilestoneNode[];
  milestoneTotal: number;
  taskCount: number;
  taskTotal: number;
  edges: { before: TaskNode; after: TaskNode }[];
  edgeCount: number;
};

export async function listRoadmapMilestones(projectId: string): Promise<MilestonesPage | null> {
  const page = await api<MilestonesPage>(
    `/projects/${projectId}/milestones?included=active&limit=${MILESTONE_PAGE_LIMIT}`, { cache: "no-store" },
  ).catch(() => null);
  if (!page || !Array.isArray(page.items) || !Number.isInteger(page.total) || page.total < page.items.length ||
      page.items.some(({ project_id, state }) => project_id !== projectId || state === "archived")) return null;
  return page;
}

export function buildMeetingProjectDiagrams(
  projectId: string, report: { id: string; version: number }, readAt: string,
  milestonePage: MilestonesPage, taskPage: TasksPage,
): MeetingProjectDiagrams {
  const milestones = milestonePage.items.map(({ id, title, version, updated_at, state, due_date }) => ({
    id, title, version, updated_at, state, due_date,
  })).sort((left, right) => (left.due_date ?? "9999").localeCompare(right.due_date ?? "9999") ||
    left.id.localeCompare(right.id));
  const taskNode = ({ id, title, status, version, updated_at }: Task): TaskNode => ({
    id, title, status, version, updated_at,
  });
  const nodes = new Map(taskPage.items.map((task) => [task.id, taskNode(task)]));
  const edges: MeetingProjectDiagrams["edges"] = [];
  let edgeCount = 0;
  for (const task of taskPage.items) {
    const after = taskNode(task);
    for (const prerequisite of task.dependencies) {
      edgeCount++;
      if (edges.length === EDGE_LIMIT) continue;
      edges.push({ before: nodes.get(prerequisite.id) ?? prerequisite, after });
    }
  }
  return {
    projectId, reportId: report.id, reportVersion: report.version, readAt, milestones,
    milestoneTotal: milestonePage.total, taskCount: taskPage.items.length, taskTotal: taskPage.total, edges, edgeCount,
  };
}
