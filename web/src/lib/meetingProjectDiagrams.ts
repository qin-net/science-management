import { api } from "./api";
import type { Milestone, MilestonesPage, Task, TasksPage } from "./types";

export const MEETING_TASK_PAGE_LIMIT = 200;
const MILESTONE_PAGE_LIMIT = 100;
const EDGE_LIMIT = 120;
const PAPER_PAGE_LIMIT = 25;
const PAPER_PAGES = 3;
const PAPER_EDGE_LIMIT = 20;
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

type MatrixCell = { dimension: string; text: string };
type MatrixRow = { paper_id: string; title: string | null; cells: MatrixCell[] };
type MatrixPage = { rows: MatrixRow[]; has_more: boolean };
type PaperNode = { id: string; title: string };
type PaperRelation = {
  left: PaperNode;
  right: PaperNode;
  relation: "共享方法" | "共享数据集";
  evidence: string;
};

export type MeetingPaperRelations = {
  projectId: string;
  readAt: string;
  papers: PaperNode[];
  paperCount: number;
  edges: PaperRelation[];
  edgeCount: number;
};

const PAPER_RELATION_DIMENSIONS: Record<string, PaperRelation["relation"]> = {
  method: "共享方法",
  dataset: "共享数据集",
};

function normalizeEvidence(text: string): string {
  return text.normalize("NFKC").toLowerCase().replace(/\s+/g, " ").trim().slice(0, 120);
}

function pairKey(left: string, right: string): string {
  return left < right ? `${left}\u0000${right}` : `${right}\u0000${left}`;
}

export async function listPaperRelations(projectId: string): Promise<MeetingPaperRelations | null> {
  const rows: MatrixRow[] = [];
  let more = true;
  for (let page = 0; more && page < PAPER_PAGES; page++) {
    const data = await api<MatrixPage>(
      `/projects/${projectId}/literature-matrix?offset=${page * PAPER_PAGE_LIMIT}&limit=${PAPER_PAGE_LIMIT}`,
      { cache: "no-store" },
    ).catch(() => null);
    if (!data || !Array.isArray(data.rows) || typeof data.has_more !== "boolean") return null;
    if (data.rows.some((row) => typeof row.paper_id !== "string" || !Array.isArray(row.cells))) return null;
    rows.push(...data.rows);
    more = data.has_more;
  }
  const papers = new Map(rows.map((row) => [row.paper_id, {
    id: row.paper_id,
    title: row.title?.trim() || "（未命名文献）",
  } satisfies PaperNode]));
  const byEvidence = new Map<string, { relation: PaperRelation["relation"]; paperIds: string[] }>();
  for (const row of rows) {
    if (!papers.has(row.paper_id)) continue;
    for (const cell of row.cells) {
      const relation = PAPER_RELATION_DIMENSIONS[cell.dimension];
      const evidence = normalizeEvidence(cell.text);
      if (!relation || evidence.length < 3) continue;
      const key = `${relation}\u0000${evidence}`;
      const group = byEvidence.get(key) ?? { relation, paperIds: [] };
      if (!group.paperIds.includes(row.paper_id)) group.paperIds.push(row.paper_id);
      byEvidence.set(key, group);
    }
  }
  const edges: PaperRelation[] = [];
  const seen = new Set<string>();
  let edgeCount = 0;
  for (const [key, group] of [...byEvidence.entries()].sort(([left], [right]) => left.localeCompare(right))) {
    const evidence = key.split("\u0000").slice(1).join("\u0000");
    for (let left = 0; left < group.paperIds.length; left++) {
      for (let right = left + 1; right < group.paperIds.length; right++) {
        const dedupe = `${group.relation}\u0000${pairKey(group.paperIds[left], group.paperIds[right])}`;
        if (seen.has(dedupe)) continue;
        seen.add(dedupe);
        edgeCount++;
        if (edges.length === PAPER_EDGE_LIMIT) continue;
        edges.push({
          left: papers.get(group.paperIds[left])!,
          right: papers.get(group.paperIds[right])!,
          relation: group.relation,
          evidence,
        });
      }
    }
  }
  return {
    projectId,
    readAt: new Date().toISOString(),
    papers: [...papers.values()],
    paperCount: papers.size,
    edges,
    edgeCount,
  };
}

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
