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
  await page.getByLabel("显示名称").fill("Planning tester");
  await page.getByLabel("邮箱").fill(`planning-${randomUUID()}@example.com`);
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
  await expect(page.getByTestId("goal-plan-panel")).toBeVisible();
  await expect(page.getByTestId("adjustment-panel")).toBeVisible();
  return projectId;
}

async function archive(page: Page, projectId: string): Promise<void> {
  const current = await page.request.get(`/api/v1/projects/${projectId}`);
  const { version } = await current.json();
  const response = await page.request.patch(`/api/v1/projects/${projectId}`, {
    data: { status: "archived", expected_version: version },
  });
  expect(response.status()).toBe(200);
}

test("N1: a three-month paper plan is created only after explicit confirmation", async ({ page }) => {
  const projectId = await signUpAndOpenNewProject(page, "Plan pilot");
  const panel = page.getByTestId("goal-plan-panel");

  await panel.getByTestId("goal-target-date").fill(utcDay(90));
  await panel.getByTestId("goal-generate").click();

  await expect(panel.getByTestId("goal-basis")).toContainText("UTC");
  await expect(panel.getByTestId("goal-saturated")).toHaveCount(0);
  await expect(panel.getByTestId("goal-phase")).toHaveCount(4);
  await expect(panel.getByTestId("goal-milestone")).toHaveCount(4);
  await expect(panel.getByTestId("goal-task")).toHaveCount(8);
  await expect(panel.getByTestId("goal-disclaimer")).toContainText("不是承诺");

  // Nothing is created before the explicit confirmation.
  expect((await page.request.get(`/api/v1/projects/${projectId}/tasks`)).status()).toBe(200);
  expect(
    (await (await page.request.get(`/api/v1/projects/${projectId}/tasks`)).json()).total,
  ).toBe(0);
  expect(
    (await (await page.request.get(`/api/v1/projects/${projectId}/milestones`)).json()).total,
  ).toBe(0);

  await panel.getByTestId("goal-confirm").check();
  await panel.getByRole("button", { name: "创建里程碑和任务" }).click();
  await expect(panel.getByTestId("goal-applied")).toContainText("已创建 4 个里程碑、8 个任务");

  await panel.getByRole("button", { name: "刷新页面查看" }).click();
  await expect(page.getByTestId("milestones-panel")).toContainText("范围与问题定义完成");
  await expect(page.getByTestId("tasks-panel")).toContainText("确定研究问题与贡献");

  const tasks = await (await page.request.get(`/api/v1/projects/${projectId}/tasks?limit=200`)).json();
  expect(tasks.total).toBe(8);
  const child = tasks.items.find(
    (item: { title: string }) => item.title === "整理相关工作与基线",
  );
  expect(child).toBeTruthy();
  expect(
    child.dependencies.map((item: { title: string }) => item.title),
  ).toContain("确定研究问题与贡献");

  const milestones = await (
    await page.request.get(`/api/v1/projects/${projectId}/milestones`)
  ).json();
  expect(milestones.total).toBe(4);
});

test("N2: an overdue project suggests a reschedule and applies it explicitly", async ({ page }) => {
  const projectId = await signUpAndOpenNewProject(page, "Adjustment pilot");
  const created = await page.request.post(`/api/v1/projects/${projectId}/milestones`, {
    data: {
      title: "逾期里程碑",
      criteria: "A verifiable criterion.",
      due_date: utcDay(-1),
    },
  });
  expect(created.status()).toBe(201);

  await page.reload();
  const panel = page.getByTestId("adjustment-panel");
  const suggestion = panel.locator('[data-testid="adjustment-suggestion"][data-kind="overdue_milestone"]');
  await expect(suggestion).toHaveCount(1);
  await expect(suggestion).toContainText("逾期里程碑");
  await expect(suggestion.getByTestId("adjustment-change")).toContainText(utcDay(7));

  // Nothing moves until the user clicks apply.
  let milestones = await (
    await page.request.get(`/api/v1/projects/${projectId}/milestones`)
  ).json();
  expect(milestones.items[0].due_date).toBe(utcDay(-1));

  await suggestion.getByTestId("adjustment-apply").click();
  await expect(panel.getByTestId("adjustment-applied")).toBeVisible();

  milestones = await (
    await page.request.get(`/api/v1/projects/${projectId}/milestones`)
  ).json();
  expect(milestones.items[0].due_date).toBe(utcDay(7));

  await page.reload();
  await expect(panel.getByTestId("adjustment-empty")).toBeVisible();
});

test("N3: empty, invalid and archived states are explicit", async ({ page }) => {
  const projectId = await signUpAndOpenNewProject(page, "Empty planning pilot");
  const planPanel = page.getByTestId("goal-plan-panel");
  const adjustmentPanel = page.getByTestId("adjustment-panel");

  await expect(planPanel.getByTestId("goal-empty")).toBeVisible();
  await expect(adjustmentPanel.getByTestId("adjustment-empty")).toContainText("没有需要调整");
  await expect(planPanel).not.toContainText("NaN");
  await expect(adjustmentPanel).not.toContainText("undefined");

  // The server rejects a target that is not in the future; the form only loosened its bound.
  const target = planPanel.getByTestId("goal-target-date");
  await target.evaluate((element) => element.removeAttribute("min"));
  await target.fill(utcDay(-1));
  await planPanel.getByTestId("goal-generate").click();
  await expect(planPanel.getByText("目标日期必须晚于今天")).toBeVisible();

  // An archived project still shows the evidence but never offers an apply button.
  expect(
    (
      await page.request.post(`/api/v1/projects/${projectId}/milestones`, {
        data: { title: "归档前逾期", criteria: "A verifiable criterion.", due_date: utcDay(-1) },
      })
    ).status(),
  ).toBe(201);
  await archive(page, projectId);
  await page.reload();
  await expect(adjustmentPanel.getByTestId("adjustment-read-only")).toBeVisible();
  await expect(adjustmentPanel.getByTestId("adjustment-suggestion")).toHaveCount(1);
  await expect(adjustmentPanel.locator('[data-testid="adjustment-apply"]')).toHaveCount(0);

  await planPanel.getByTestId("goal-target-date").fill(utcDay(90));
  await planPanel.getByTestId("goal-generate").click();
  await expect(planPanel.getByText("项目已归档，只读")).toBeVisible();
});
