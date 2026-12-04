import { randomUUID } from "node:crypto";

import { expect, test, type Page } from "@playwright/test";

function utcDay(offset: number): string {
  const value = new Date();
  value.setUTCDate(value.getUTCDate() + offset);
  return value.toISOString().slice(0, 10);
}

async function signUpAndOpenNewProject(page: Page, name: string): Promise<string> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Risk tester");
  await page.getByLabel("邮箱").fill(`risk-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  const link = page.getByRole("link", { name, exact: true }).first();
  await expect(link).toBeVisible();
  const href = await link.getAttribute("href");
  expect(href).toBeTruthy();
  const projectId = href!.split("/").filter(Boolean).pop()!;
  await link.click();
  await expect(page.getByTestId("project-analytics")).toBeVisible();
  return projectId;
}

test("N1: the panel counts facts and lists risk rules by severity and id", async ({ page }) => {
  const projectId = await signUpAndOpenNewProject(page, "Risk pilot");

  const task = (body: object) =>
    page.request.post(`/api/v1/projects/${projectId}/tasks`, { data: body });
  expect((await task({ title: "逾期任务", due_date: utcDay(-1) })).status()).toBe(201);
  expect(
    (
      await task({
        title: "受阻任务",
        status: "blocked",
        blocked_reason: "等待权限",
      })
    ).status(),
  ).toBe(201);

  expect(
    (
      await page.request.post(`/api/v1/projects/${projectId}/milestones`, {
        data: {
          title: "逾期里程碑",
          criteria: "A verifiable criterion.",
          due_date: utcDay(-1),
        },
      })
    ).status(),
  ).toBe(201);

  expect(
    (
      await page.request.post(`/api/v1/projects/${projectId}/submissions`, {
        data: {
          venue: "测试会议",
          deadline_at: new Date(Date.now() + 7 * 24 * 60 * 60 * 1000).toISOString(),
          timezone: "UTC",
          date_source: "e2e",
        },
      })
    ).status(),
  ).toBe(201);

  expect(
    (
      await page.request.post(`/api/v1/projects/${projectId}/experiment-runs`, {
        data: {
          title: "失败运行",
          commit: "a".repeat(40),
          dataset_version: "v1",
          environment: "Python",
          seed: 0,
          parameters: "",
          result: "Recorded failure.",
          outcome: "failed",
        },
      })
    ).status(),
  ).toBe(201);

  await page.reload();
  const panel = page.getByTestId("project-analytics");
  await expect(panel.getByTestId("analytics-basis")).toContainText("UTC");
  await expect(panel.getByTestId("analytics-task-progress")).toContainText("已完成 0 / 2");
  await expect(panel.getByTestId("analytics-tasks")).toContainText("等待前置");
  await expect(panel.getByTestId("analytics-milestones")).toContainText("逾期待验收");

  const rules = panel.getByTestId("analytics-risk");
  await expect(rules).toHaveCount(5);
  // Warnings are ordered by id: blocked, experiment, milestone, overdue, submission.
  await expect(rules.first()).toHaveAttribute("data-rule", "blocked_tasks");
  await expect(rules.first()).toHaveAttribute("data-severity", "warning");

  const byRule = (rule: string) =>
    panel.locator(`[data-testid="analytics-risk"][data-rule="${rule}"]`);
  await expect(byRule("overdue_tasks")).toContainText("逾期任务");
  await expect(byRule("blocked_tasks")).toContainText("受阻任务");
  await expect(byRule("milestone_overdue")).toContainText("逾期里程碑");
  await expect(byRule("submission_due_soon")).toContainText("测试会议");
  await expect(byRule("experiment_failures")).toContainText("失败运行");

  // Archiving keeps the statistics readable and marks the panel read-only.
  const current = await page.request.get(`/api/v1/projects/${projectId}`);
  const { version } = await current.json();
  const archived = await page.request.patch(`/api/v1/projects/${projectId}`, {
    data: { status: "archived", expected_version: version },
  });
  expect(archived.status()).toBe(200);
  await page.reload();
  await expect(panel.getByTestId("analytics-read-only")).toBeVisible();
  await expect(byRule("overdue_tasks")).toBeVisible();
});

test("N2: an empty project shows explicit empty states", async ({ page }) => {
  await signUpAndOpenNewProject(page, "Empty pilot");
  const panel = page.getByTestId("project-analytics");
  await expect(panel.getByTestId("analytics-task-progress")).toContainText("暂无任务");
  await expect(panel.getByTestId("analytics-milestones-empty")).toBeVisible();
  await expect(panel.getByTestId("analytics-submission-empty")).toBeVisible();
  await expect(panel.getByTestId("analytics-risks-empty")).toContainText("未发现风险");
  await expect(panel).not.toContainText("NaN");
  await expect(panel).not.toContainText("undefined");
});
