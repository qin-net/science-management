// HOME-12 research capability profile (specs/research-capability-profile.md, V1-V4).
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

const KEYS = ["reading", "notes", "writing", "tasks", "experiments", "collaboration"];

async function signUp(page: Page, name = "Capability user"): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill(name);
  await page.getByLabel("邮箱").fill(`e2e-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

async function seed(page: Page) {
  const me = await (await page.request.get("/api/v1/auth/me")).json();
  const workspaces = await (await page.request.get("/api/v1/workspaces")).json();
  return { userId: me.id as string, workspaceId: workspaces[0].id as string };
}

async function createProject(page: Page, workspaceId: string, name: string) {
  const response = await page.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
    data: { name },
  });
  expect(response.ok()).toBeTruthy();
  return response.json() as Promise<{ id: string; version: number }>;
}

async function createTask(page: Page, projectId: string, assigneeId: string) {
  const response = await page.request.post(`/api/v1/projects/${projectId}/tasks`, {
    data: { title: "Capability task", assignee_id: assigneeId },
  });
  expect(response.ok()).toBeTruthy();
  return response.json() as Promise<{ id: string; version: number }>;
}

async function finishTask(page: Page, projectId: string, task: { id: string; version: number }) {
  const response = await page.request.patch(`/api/v1/projects/${projectId}/tasks/${task.id}`, {
    data: { expected_version: task.version, status: "done" },
  });
  expect(response.ok()).toBeTruthy();
}

async function createRun(page: Page, projectId: string, outcome: "completed" | "failed") {
  const response = await page.request.post(`/api/v1/projects/${projectId}/experiment-runs`, {
    data: {
      title: `${outcome} run`,
      commit: "a".repeat(40),
      seed: 0,
      result: "observed",
      dataset_version: "d1",
      environment: "CPU",
      outcome,
    },
  });
  expect(response.ok()).toBeTruthy();
}

async function createManuscript(page: Page, projectId: string, confirmed: number, planned: number) {
  const question = await page.request.post(
    `/api/v1/projects/${projectId}/research-questions`,
    { data: { question: "How do the results compare?" } },
  );
  expect(question.ok()).toBeTruthy();
  const chapters = [
    ...Array.from({ length: confirmed }, (_, index) => ({
      title: `C${index}`,
      status: "confirmed",
    })),
    ...Array.from({ length: planned }, (_, index) => ({
      title: `P${index}`,
      status: "planned",
    })),
  ];
  const saved = await page.request.put(
    `/api/v1/projects/${projectId}/research-questions/${(await question.json()).id}/manuscript`,
    { data: { title: "Draft", draft: "Body", expected_version: 0, chapters } },
  );
  expect(saved.ok()).toBeTruthy();
}

async function createMeeting(page: Page, projectId: string) {
  const response = await page.request.post(`/api/v1/projects/${projectId}/meetings`, {
    data: { title: "Weekly", starts_at: new Date(Date.now() + 86_400_000).toISOString() },
  });
  expect(response.ok()).toBeTruthy();
}

async function saveReport(page: Page, projectId: string) {
  const response = await page.request.put(
    `/api/v1/projects/${projectId}/weekly-report?start=2026-11-29&end=2026-11-29&timezone=UTC`,
    { data: { expected_version: 0, results: "Checked" } },
  );
  expect(response.ok()).toBeTruthy();
}

async function archive(page: Page, project: { id: string; version: number }) {
  const response = await page.request.patch(`/api/v1/projects/${project.id}`, {
    data: { status: "archived", expected_version: project.version },
  });
  expect(response.ok()).toBeTruthy();
}

function row(page: Page, key: string) {
  return page.locator(`[data-testid="capability-dimension"][data-key="${key}"]`);
}

async function expectDimensionTable(page: Page) {
  const rows = page.getByTestId("capability-dimension");
  await expect(rows).toHaveCount(KEYS.length);
  for (const key of KEYS) {
    const item = row(page, key);
    await expect(item.getByTestId("capability-value")).toContainText("/");
    await expect(item.getByTestId("capability-window")).not.toBeEmpty();
    await expect(item.getByTestId("capability-sample")).toContainText("最小");
    await expect(item.getByTestId("capability-evidence")).not.toBeEmpty();
    await expect(item.getByTestId("capability-rule")).not.toBeEmpty();
  }
}

test("V1: a seeded workspace shows every dimension with its window, denominator and evidence", async ({
  page,
}) => {
  await signUp(page);
  const { userId, workspaceId } = await seed(page);
  const first = await createProject(page, workspaceId, "First");
  const second = await createProject(page, workspaceId, "Second");
  await createProject(page, workspaceId, "Third");

  // Tasks: 3 eligible, 1 done -> an honest 33%.
  const done = await createTask(page, first.id, userId);
  await finishTask(page, first.id, done);
  await createTask(page, first.id, userId);
  await createTask(page, first.id, userId);
  // Writing: 2 of 3 chapters confirmed.
  await createManuscript(page, first.id, 2, 1);
  // Experiments: 1 completed and 1 failed -> 50%.
  await createRun(page, first.id, "completed");
  await createRun(page, first.id, "failed");
  // Collaboration: 2 of 3 active projects have recorded work.
  await createMeeting(page, first.id);
  await saveReport(page, second.id);

  await page.goto("/analysis");
  const panel = page.getByTestId("capability-profile");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("capability-summary")).toBeVisible();
  await expectDimensionTable(page);

  await expect(row(page, "tasks")).toHaveAttribute("data-status", "ok");
  await expect(row(page, "tasks").getByTestId("capability-value")).toContainText("1 / 3 个任务");
  await expect(row(page, "writing").getByTestId("capability-value")).toContainText("2 / 3 个章节");
  await expect(row(page, "experiments").getByTestId("capability-value")).toContainText(
    "1 / 2 次运行",
  );
  await expect(row(page, "collaboration").getByTestId("capability-value")).toContainText(
    "2 / 3 个活跃项目",
  );
  await expect(row(page, "reading").getByTestId("capability-value")).toContainText(
    "0 / 0 篇当前 PDF",
  );
  await expect(panel.getByTestId("capability-radar")).toBeVisible();
});

test("V2: an empty workspace shows explicit insufficient states without NaN or Infinity", async ({
  page,
}) => {
  await signUp(page);
  await page.goto("/analysis");
  const panel = page.getByTestId("capability-profile");
  await expect(panel.getByTestId("capability-summary")).toBeVisible();
  await expectDimensionTable(page);
  for (const key of KEYS) {
    await expect(row(page, key)).toHaveAttribute("data-status", "insufficient");
    await expect(row(page, key).getByTestId("capability-insufficient")).not.toBeEmpty();
    await expect(row(page, key).getByTestId("capability-percent")).toHaveCount(0);
  }
  await expect(panel.getByTestId("capability-radar")).toHaveCount(0);
  await expect(panel.getByTestId("capability-radar-skip")).toBeVisible();
  const text = (await page.locator("body").innerText()).replaceAll("不补零，也不显示 NaN", "").replaceAll("否则为 null", "");
  expect(text).not.toContain("NaN");
  expect(text).not.toContain("Infinity");
  expect(text).not.toContain("undefined");
});

test("V3: archived projects do not inflate the active denominators", async ({ page }) => {
  await signUp(page);
  const { userId, workspaceId } = await seed(page);
  const active = await createProject(page, workspaceId, "Active");
  const retired = await createProject(page, workspaceId, "Retired");

  for (let index = 0; index < 3; index += 1) {
    await createTask(page, active.id, userId);
  }
  const done = await createTask(page, active.id, userId);
  await finishTask(page, active.id, done); // active: 1 / 4
  for (let index = 0; index < 5; index += 1) {
    const old = await createTask(page, retired.id, userId);
    await finishTask(page, retired.id, old); // archived: 5 / 5 must not count
  }
  await createManuscript(page, retired.id, 3, 0);
  await archive(page, retired);

  await page.goto("/analysis");
  const tasks = row(page, "tasks");
  await expect(tasks.getByTestId("capability-value")).toContainText("1 / 4 个任务");
  await expect(tasks.getByTestId("capability-evidence")).toContainText("已完成 1");
  await expect(row(page, "writing").getByTestId("capability-value")).toContainText(
    "0 / 0 个章节",
  );
  // One active project remains, so the archived project is not in the collaboration denominator.
  await expect(row(page, "collaboration").getByTestId("capability-value")).toContainText(
    "0 / 1 个活跃项目",
  );
});

test("V4: fewer than three measured dimensions skip the radar but keep the table", async ({
  page,
}) => {
  await signUp(page);
  const { userId, workspaceId } = await seed(page);
  const project = await createProject(page, workspaceId, "Only tasks");
  const done = await createTask(page, project.id, userId);
  await finishTask(page, project.id, done);
  await createTask(page, project.id, userId);
  await createTask(page, project.id, userId);

  await page.goto("/analysis");
  await expectDimensionTable(page);
  await expect(row(page, "tasks")).toHaveAttribute("data-status", "ok");
  await expect(page.getByTestId("capability-radar")).toHaveCount(0);
  await expect(page.getByTestId("capability-radar-skip")).toBeVisible();
});
