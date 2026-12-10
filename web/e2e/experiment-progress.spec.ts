// HOME-05: experiment progress across active projects on the home page.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

async function signUp(page: Page): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Experiment progress tester");
  await page.getByLabel("邮箱").fill(`progress-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

async function createProject(page: Page, name: string): Promise<string> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  const match = new URL(page.url()).pathname.match(/^\/projects\/([^/]+)$/);
  if (!match) throw new Error(`unexpected project URL ${page.url()}`);
  return match[1];
}

async function recordRun(
  page: Page,
  projectId: string,
  data: Record<string, unknown>,
): Promise<void> {
  const response = await page.request.post(
    `/api/v1/projects/${projectId}/experiment-runs`,
    {
      data: {
        commit: "a".repeat(40),
        dataset_version: "v1",
        environment: "CPU",
        seed: 0,
        parameters: "",
        ...data,
      },
    },
  );
  expect(response.status()).toBe(201);
}

test("HOME-05: seeded runs show counts, metrics, links and the recent failure", async ({ page }) => {
  await signUp(page);
  const projectId = await createProject(page, "Progress lab");
  await recordRun(page, projectId, {
    title: "External baseline",
    result: "Observed outside ResearchOS",
    outcome: "completed",
    metrics: [{ name: "Accuracy", unit: "%", value: 87 }],
  });
  await recordRun(page, projectId, {
    title: "Baseline failed",
    result: "Loss diverged",
    outcome: "failed",
  });

  // An archived project's run must not be presented as active monitoring.
  await page.goto("/");
  const archivedId = await createProject(page, "Archived lab");
  await recordRun(page, archivedId, {
    title: "Archived failure",
    result: "ignored",
    outcome: "failed",
  });
  const current = await page.request.get(`/api/v1/projects/${archivedId}`);
  expect(current.status()).toBe(200);
  const archived = await page.request.patch(`/api/v1/projects/${archivedId}`, {
    data: { status: "archived", expected_version: (await current.json()).version },
  });
  expect(archived.status()).toBe(200);

  await page.goto("/lab");
  const panel = page.getByTestId("experiment-progress");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("experiment-progress-totals")).toContainText("登记实验 2");
  await expect(panel.getByTestId("experiment-progress-totals")).toContainText("已完成 1");
  await expect(panel.getByTestId("experiment-progress-totals")).toContainText("失败 1");

  const card = panel.getByTestId("experiment-progress-project");
  await expect(card).toHaveCount(1);
  await expect(card).toContainText("Progress lab");
  await expect(card.getByTestId("experiment-progress-project-counts")).toContainText(
    "实验 2 · 完成 1 · 失败 1",
  );
  await expect(card.getByTestId("experiment-progress-latest")).toContainText("Baseline failed");
  await expect(card.getByTestId("experiment-progress-latest")).toContainText("失败");
  await expect(card.getByTestId("experiment-progress-metrics")).toContainText(
    "Accuracy 87 %",
  );
  await expect(card.getByTestId("experiment-progress-recent-failures")).toContainText(
    "近 7 天失败 1",
  );

  const failures = panel.getByTestId("experiment-progress-failure");
  await expect(failures).toHaveCount(1);
  await expect(failures.first()).toContainText("Baseline failed");
  await expect(failures.first()).toContainText("Loss diverged");
  await expect(failures.first().getByRole("link")).toHaveAttribute(
    "href",
    `/projects/${projectId}/experiments#project-experiments`,
  );
  await expect(panel).not.toContainText("Archived lab");
  await expect(panel).not.toContainText("Archived failure");

  const text = await panel.innerText();
  expect(text).not.toMatch(/NaN|undefined|null/);

  await card.getByTestId("experiment-progress-project-link").click();
  await expect(page.getByRole("heading", { name: "Progress lab", level: 1 })).toBeVisible();
  await expect(page.getByRole("region", { name: "实验运行记录" })).toBeVisible();
});

test("HOME-05: an empty workspace states that there is nothing to monitor", async ({ page }) => {
  await signUp(page);
  await page.goto("/lab");
  const panel = page.getByTestId("experiment-progress");
  await expect(panel.getByTestId("experiment-progress-empty-workspace")).toHaveText(
    "工作区还没有活跃项目，无法监控实验进度。",
  );
  await expect(panel.getByTestId("experiment-progress-project")).toHaveCount(0);
  const text = await panel.innerText();
  expect(text).not.toMatch(/NaN|undefined|null/);
});
