// Project update panel (AUDIT-07): summary, policy toggles and confirmation proposals.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

async function signUp(page: Page): Promise<void> {
  const email = `e2e-${randomUUID()}@example.com`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("E2E User");
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

async function createProject(page: Page, name = "更新面板项目"): Promise<{ url: string; id: string }> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  const id = page.url().split("/").filter(Boolean).pop() as string;
  return { url: page.url(), id };
}

async function projectVersion(page: Page, id: string): Promise<number> {
  const response = await page.request.get(`/api/v1/projects/${id}`);
  expect(response.ok()).toBeTruthy();
  return (await response.json()).version as number;
}

async function proposeGoal(page: Page, id: string, goal: string): Promise<void> {
  const response = await page.request.post(`/api/v1/projects/${id}/updates`, {
    data: {
      action: "update_goal",
      expected_version: await projectVersion(page, id),
      goal,
      note: "E2E 提议",
    },
  });
  expect(response.ok(), response.statusText()).toBeTruthy();
  expect((await response.json()).applied).toBe(false);
}

const panel = (page: Page) => page.getByTestId("project-update");

test("AUDIT-07 E1: summary saves and the task policy toggle persists", async ({ page }) => {
  await signUp(page);
  await createProject(page);

  await expect(panel(page)).toBeVisible();
  await expect(page.getByTestId("project-update-proposals-empty")).toContainText(
    "没有待确认的提议",
  );

  await page.getByTestId("project-update-summary").fill("本季度聚焦可复现性");
  await page.getByTestId("project-update-description").fill("补充说明：固定随机种子");
  await page.getByTestId("project-update-save-summary").click();
  await expect(page.getByTestId("project-update-notice")).toContainText("摘要已保存");

  await page.reload();
  await expect(page.getByTestId("project-update-summary")).toHaveValue("本季度聚焦可复现性");

  const autoTasks = page.getByTestId("project-update-auto-tasks");
  await expect(autoTasks).not.toBeChecked();
  await autoTasks.check();
  await page.getByTestId("project-update-save-policy").click();
  await expect(page.getByTestId("project-update-notice")).toContainText("授权策略已保存");

  await page.reload();
  await expect(page.getByTestId("project-update-auto-tasks")).toBeChecked();
});

test("AUDIT-07 E2: a goal proposal is confirmed by a person and the goal changes", async ({
  page,
}) => {
  await signUp(page);
  const project = await createProject(page);
  await proposeGoal(page, project.id, "经确认的新目标");
  await page.reload();

  const item = page.locator(
    '[data-testid="project-update-proposal"][data-action="update_goal"]',
  );
  await expect(item).toHaveCount(1);
  await expect(item.getByTestId("project-update-proposal-summary")).toContainText(
    "经确认的新目标",
  );
  await item.getByTestId("project-update-proposal-confirm").click();
  await expect(page.getByTestId("project-update-proposal")).toHaveCount(0);
  await expect(page.locator('textarea[name="goal"]')).toHaveValue("经确认的新目标");
});

test("AUDIT-07 E3: a rejected proposal leaves the project unchanged", async ({ page }) => {
  await signUp(page);
  const project = await createProject(page);
  await proposeGoal(page, project.id, "不会应用的目标");
  await page.reload();

  const item = page.locator(
    '[data-testid="project-update-proposal"][data-action="update_goal"]',
  );
  await expect(item).toHaveCount(1);
  await item.getByTestId("project-update-proposal-reject").click();
  await expect(page.getByTestId("project-update-proposals-empty")).toBeVisible();
  await expect(page.locator('textarea[name="goal"]')).toHaveValue("");

  await page.reload();
  await expect(page.getByTestId("project-update-proposals-empty")).toBeVisible();
});
