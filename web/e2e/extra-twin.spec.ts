// EXTRA-09 academic digital twin (specs/extra-twin.md, V1-V4).
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";

import { expect, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

const PAPER_FILES = [
  "multipage.pdf",
  "rotate-0.pdf",
  "figures.pdf",
  "crop-rotate-90.pdf",
  "unicode-range.pdf",
];

async function signUp(page: Page, name = "Twin user"): Promise<void> {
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
  return {
    userId: me.id as string,
    email: me.email as string,
    workspaceId: workspaces[0].id as string,
    workspaceName: workspaces[0].name as string,
  };
}

async function createProject(page: Page, workspaceId: string, name: string) {
  const response = await page.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
    data: { name },
  });
  expect(response.ok()).toBeTruthy();
  return response.json() as Promise<{ id: string; version: number }>;
}

async function uploadPaper(page: Page, projectId: string, file: string, index: number) {
  const buffer = await readFile(fixture(file));
  const response = await page.request.post(
    `/api/v1/projects/${projectId}/papers?filename=paper-${index}.pdf`,
    { headers: { "Content-Type": "application/pdf" }, data: buffer },
  );
  expect(response.status()).toBe(202);
}

async function createNote(page: Page, projectId: string) {
  const response = await page.request.post(`/api/v1/projects/${projectId}/notes`, {
    data: { body: "Twin note" },
  });
  expect(response.ok()).toBeTruthy();
}

async function createTask(page: Page, projectId: string, assigneeId: string) {
  const response = await page.request.post(`/api/v1/projects/${projectId}/tasks`, {
    data: { title: "Twin task", assignee_id: assigneeId },
  });
  expect(response.ok()).toBeTruthy();
}

async function createMeeting(page: Page, projectId: string) {
  const response = await page.request.post(`/api/v1/projects/${projectId}/meetings`, {
    data: { title: "Twin meeting", starts_at: new Date(Date.now() + 86_400_000).toISOString() },
  });
  expect(response.ok()).toBeTruthy();
}

async function createRun(page: Page, projectId: string) {
  const response = await page.request.post(`/api/v1/projects/${projectId}/experiment-runs`, {
    data: {
      title: "Twin run",
      commit: "a".repeat(40),
      seed: 0,
      result: "observed",
      dataset_version: "d1",
      environment: "CPU",
      outcome: "completed",
    },
  });
  expect(response.ok()).toBeTruthy();
}

async function createManuscript(page: Page, projectId: string) {
  const base = `/api/v1/projects/${projectId}/research-questions`;
  const question = await page.request.post(base, {
    data: { question: "How do the results compare?" },
  });
  expect(question.ok()).toBeTruthy();
  const saved = await page.request.put(
    `${base}/${(await question.json()).id}/manuscript`,
    {
      data: {
        title: "Draft",
        draft: "Body",
        expected_version: 0,
        chapters: [{ title: "C1", status: "confirmed" }],
      },
    },
  );
  expect(saved.ok()).toBeTruthy();
}

async function archive(page: Page, project: { id: string; version: number }) {
  const response = await page.request.patch(`/api/v1/projects/${project.id}`, {
    data: { status: "archived", expected_version: project.version },
  });
  expect(response.ok()).toBeTruthy();
}

const source = (page: Page, key: string) =>
  page.locator(`[data-testid="digital-twin-source"][data-key="${key}"]`);

test("V1: a seeded workspace shows behaviour, coverage, rhythm and evidence", async ({
  page,
}) => {
  await signUp(page);
  const { userId, workspaceId } = await seed(page);
  const project = await createProject(page, workspaceId, "Twin project");
  for (let index = 0; index < PAPER_FILES.length; index += 1) {
    await uploadPaper(page, project.id, PAPER_FILES[index], index);
  }
  await createNote(page, project.id);
  await createTask(page, project.id, userId);
  await createMeeting(page, project.id);
  await createRun(page, project.id);
  await createManuscript(page, project.id);

  await page.goto("/analysis");
  const panel = page.getByTestId("digital-twin");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("digital-twin-disclaimer")).not.toBeEmpty();
  await expect(panel.getByTestId("digital-twin-status")).toBeVisible();

  const activity = panel.getByTestId("digital-twin-activity");
  await expect(activity).toHaveAttribute("data-status", "ok");
  await expect(panel.getByTestId("digital-twin-source")).toHaveCount(6);
  await expect(source(page, "papers")).toHaveAttribute("data-count", "5");
  await expect(source(page, "notes")).toHaveAttribute("data-count", "1");
  await expect(source(page, "tasks")).toHaveAttribute("data-count", "1");
  await expect(source(page, "meetings")).toHaveAttribute("data-count", "1");
  await expect(source(page, "experiments")).toHaveAttribute("data-count", "1");
  await expect(source(page, "manuscripts")).toHaveAttribute("data-count", "1");

  await expect(panel.getByTestId("digital-twin-coverage-summary")).toContainText("扫描 5 篇");
  await expect(panel.getByTestId("digital-twin-venue")).not.toHaveCount(0);
  await expect(panel.getByTestId("digital-twin-rhythm")).toHaveAttribute("data-status", "ok");
  await expect(panel.getByTestId("digital-twin-peak")).not.toBeEmpty();
  await expect(panel.getByTestId("digital-twin-evidence-item").first()).toBeVisible();

  const text = (await page.locator("body").innerText()).replaceAll("不补零，也不显示 NaN", "").replaceAll("否则为 null", "");
  expect(text).not.toContain("NaN");
  expect(text).not.toContain("Infinity");
  expect(text).not.toContain("undefined");
});

test("V2: an empty workspace shows explicit insufficient states", async ({ page }) => {
  await signUp(page);
  await page.goto("/analysis");
  const panel = page.getByTestId("digital-twin");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("digital-twin-activity")).toHaveAttribute(
    "data-status",
    "insufficient",
  );
  await expect(panel.getByTestId("digital-twin-coverage")).toHaveAttribute(
    "data-status",
    "insufficient",
  );
  await expect(panel.getByTestId("digital-twin-rhythm")).toHaveAttribute(
    "data-status",
    "insufficient",
  );
  await expect(panel.getByTestId("digital-twin-activity-window")).toContainText("近 90 天");
  await expect(panel.getByTestId("digital-twin-venue-empty")).toBeVisible();
  await expect(panel.getByTestId("digital-twin-weekday-empty")).toBeVisible();
  await expect(panel.getByTestId("digital-twin-evidence-empty")).toBeVisible();
  const text = (await page.locator("body").innerText()).replaceAll("不补零，也不显示 NaN", "").replaceAll("否则为 null", "");
  expect(text).not.toContain("NaN");
  expect(text).not.toContain("Infinity");
  expect(text).not.toContain("undefined");
});

test("V3: archived project activity stays readable", async ({ page }) => {
  await signUp(page);
  const { userId, workspaceId } = await seed(page);
  const project = await createProject(page, workspaceId, "Retired twin");
  await createNote(page, project.id);
  await createTask(page, project.id, userId);
  await createMeeting(page, project.id);
  await archive(page, project);

  await page.goto("/analysis");
  await expect(page.getByTestId("digital-twin")).toBeVisible();
  await expect(source(page, "notes")).toHaveAttribute("data-count", "1");
  await expect(source(page, "tasks")).toHaveAttribute("data-count", "1");
  await expect(source(page, "meetings")).toHaveAttribute("data-count", "1");

  await page.goto(`/projects/${project.id}/insights`);
  await expect(page.getByTestId("digital-twin")).toBeVisible();
  await expect(page.getByTestId("digital-twin-read-only")).toBeVisible();
  await expect(source(page, "notes")).toHaveAttribute("data-count", "1");
});

test("V4: a viewer sees personal counts and shared coverage", async ({ page, browser }) => {
  await signUp(page, "Owner user");
  const owner = await seed(page);
  const project = await createProject(page, owner.workspaceId, "Shared twin");
  for (let index = 0; index < PAPER_FILES.length; index += 1) {
    await uploadPaper(page, project.id, PAPER_FILES[index], index);
  }
  await createNote(page, project.id);

  const context = await browser.newContext();
  const viewerPage = await context.newPage();
  await signUp(viewerPage, "Viewer user");
  const viewer = await seed(viewerPage);
  const added = await page.request.post(
    `/api/v1/workspaces/${owner.workspaceId}/members`,
    { data: { email: viewer.email, role: "viewer" } },
  );
  expect(added.status()).toBe(201);

  await viewerPage.goto("/analysis");
  await viewerPage.locator("header select").selectOption({ label: owner.workspaceName });
  const panel = viewerPage.getByTestId("digital-twin");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("digital-twin-status")).toContainText("Viewer user");
  await expect(viewerPage.getByTestId("digital-twin-source")).toHaveCount(6);
  for (const key of ["papers", "notes", "tasks", "meetings", "experiments", "manuscripts"]) {
    await expect(source(viewerPage, key)).toHaveAttribute("data-count", "0");
  }
  await expect(panel.getByTestId("digital-twin-coverage-summary")).toContainText("扫描 5 篇");
  await context.close();
});
