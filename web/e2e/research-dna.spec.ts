// EXTRA-04 Research DNA (specs/research-dna.md): radar, definitions, evidence, self-assessment.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

const KEYS = [
  "reading",
  "experiment",
  "code",
  "writing",
  "expression",
  "management",
  "method",
];

async function signUp(page: Page): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("DNA user");
  await page.getByLabel("邮箱").fill(`e2e-dna-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

async function seedWorkspace(page: Page) {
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
    data: { title: "DNA task", assignee_id: assigneeId },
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
  return response.json() as Promise<{ id: string }>;
}

async function addArtifact(page: Page, projectId: string, runId: string) {
  const response = await page.request.post(
    `/api/v1/projects/${projectId}/experiment-runs/${runId}/artifacts?filename=result.txt`,
    { data: "artifact body" },
  );
  expect(response.ok()).toBeTruthy();
}

async function createManuscript(page: Page, projectId: string) {
  const question = await page.request.post(
    `/api/v1/projects/${projectId}/research-questions`,
    { data: { question: "How do the results compare?" } },
  );
  expect(question.ok()).toBeTruthy();
  const saved = await page.request.put(
    `/api/v1/projects/${projectId}/research-questions/${(await question.json()).id}/manuscript`,
    { data: { title: "Draft", draft: "Body text", expected_version: 0 } },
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

function row(page: Page, key: string) {
  return page.locator(`[data-testid="dna-dimension"][data-key="${key}"]`);
}

async function expand(page: Page, key: string) {
  await row(page, key).locator("summary").click();
}

test("seeded activity shows the radar, definitions and evidence; self-assessment stays response-only", async ({
  page,
}) => {
  await signUp(page);
  const { userId, workspaceId } = await seedWorkspace(page);
  const project = await createProject(page, workspaceId, "DNA project");

  // Management: two managed tasks, one done.
  const done = await createTask(page, project.id, userId);
  await finishTask(page, project.id, done);
  await createTask(page, project.id, userId);
  // Experiment and code/artefacts.
  const completed = await createRun(page, project.id, "completed");
  await createRun(page, project.id, "failed");
  await addArtifact(page, project.id, completed.id);
  // Expression: meeting and weekly report.
  await createMeeting(page, project.id);
  await saveReport(page, project.id);
  // Writing: one current draft authored by the signed-in user.
  await createManuscript(page, project.id);

  await page.goto("/analysis");
  const panel = page.getByTestId("research-dna");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("dna-summary")).toContainText("7 个维度");
  await expect(panel.getByTestId("dna-disclaimer")).toContainText("不是能力判断");
  await expect(page.getByTestId("dna-radar")).toBeVisible();
  await expect(page.getByTestId("dna-dimension")).toHaveCount(7);

  await expect(row(page, "management")).toHaveAttribute("data-status", "measured");
  await expect(row(page, "management").getByTestId("dna-value")).toContainText("/ 100");
  await expect(row(page, "method")).toHaveAttribute("data-status", "no_data");
  await expect(row(page, "method").getByTestId("dna-value")).toContainText("无记录");

  await expand(page, "management");
  await expect(row(page, "management").getByTestId("dna-definition")).toBeVisible();
  await expect(row(page, "management").getByTestId("dna-formula")).toContainText("min(100");
  await expect(row(page, "management").getByTestId("dna-window")).toContainText("近 90 天");
  await expect(row(page, "management").getByTestId("dna-evidence")).toContainText("管理的任务");

  // Self-assessment is validated and shown, but never written.
  await page.getByTestId("dna-self-score-reading").selectOption("3");
  await page.getByTestId("dna-self-notes-reading").fill("still learning");
  await page.getByTestId("dna-self-score-method").selectOption("5");
  await page.getByRole("button", { name: "应用自评（仅本次展示）" }).click();
  const applied = page.getByTestId("dna-self-applied");
  await expect(applied).toBeVisible();
  await expect(applied).toContainText("阅读 3（still learning）");
  await expect(applied).toContainText("方法 5");
  await expect(applied).toContainText("未写入数据库");

  await page.reload();
  await expect(page.getByTestId("research-dna")).toBeVisible();
  await expect(page.getByTestId("dna-self-applied")).toHaveCount(0);
});

test("an empty workspace is explicit and never shows zero scores or NaN", async ({ page }) => {
  await signUp(page);
  await page.goto("/analysis");
  const panel = page.getByTestId("research-dna");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("dna-empty")).toBeVisible();
  await expect(panel.getByTestId("dna-radar")).toHaveCount(0);
  await expect(panel.getByTestId("dna-radar-skip")).toBeVisible();
  await expect(page.getByTestId("dna-dimension")).toHaveCount(KEYS.length);
  for (const key of KEYS) {
    await expect(row(page, key)).toHaveAttribute("data-status", "no_data");
    await expect(row(page, key).getByTestId("dna-value")).toContainText("无记录");
    await expect(row(page, key).getByTestId("dna-value")).not.toContainText("0 / 100");
  }
  const text = (await page.locator("body").innerText()).replaceAll("不补零，也不显示 NaN", "").replaceAll("否则为 null", "");
  expect(text).not.toContain("NaN");
  expect(text).not.toContain("Infinity");
  expect(text).not.toContain("undefined");
});

test("the project page uses the project-scoped DNA endpoint", async ({ page }) => {
  await signUp(page);
  const { userId, workspaceId } = await seedWorkspace(page);
  const project = await createProject(page, workspaceId, "Scoped DNA");
  const task = await createTask(page, project.id, userId);
  await finishTask(page, project.id, task);

  await page.goto(`/projects/${project.id}/insights`);
  const panel = page.getByTestId("research-dna");
  await expect(panel).toBeVisible();
  await expect(panel).toContainText("项目视角");
  await expect(page.getByTestId("dna-dimension")).toHaveCount(7);
  await expect(row(page, "management")).toHaveAttribute("data-status", "measured");
});
