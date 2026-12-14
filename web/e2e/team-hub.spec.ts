// Team hub, team daily report and collaboration recommendations (specs/team-hub.md).
import { randomUUID } from "node:crypto";

import { expect, type Browser, type Page, test } from "@playwright/test";

async function signUp(page: Page, name = "E2E User"): Promise<string> {
  const email = `e2e-${randomUUID()}@example.com`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill(name);
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
  return email;
}

async function createProject(page: Page, name: string): Promise<string> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return page.url();
}

async function addMember(
  owner: Page,
  projectUrl: string,
  email: string,
  role = "member",
) {
  await owner.goto(projectUrl);
  await owner.getByLabel("添加已注册用户（邮箱）").fill(email);
  await owner.locator('select[name="role"]').selectOption(role);
  await owner.getByRole("button", { name: "添加成员" }).click();
  await expect(owner.getByRole("listitem").filter({ hasText: email })).toBeVisible();
}

async function addTask(page: Page, title: string) {
  const form = page.getByTestId("task-form");
  await form.getByLabel("标题", { exact: true }).fill(title);
  await form.getByRole("button", { name: "新建任务" }).click();
  await expect(form.getByLabel("标题", { exact: true })).toHaveValue("");
}

test("TEAM-04/05/06: a seeded workspace shows the hub, report and a reasoned recommendation", async ({
  browser,
  page,
}) => {
  await signUp(page, "Owner");
  const projectUrl = await createProject(page, "Graph collaboration lab");

  // The member first works in their own workspace. That private project must never appear in
  // the owner's workspace report, even after the member is added here.
  const memberContext = await browser.newContext();
  const member = await memberContext.newPage();
  const memberEmail = await signUp(member, "Member");
  await createProject(member, "Private member project");

  await addMember(page, projectUrl, memberEmail, "member");
  await member.goto(projectUrl);
  await addTask(member, "Member benchmark task");

  await page.goto("/team");
  const hub = page.getByTestId("team-hub");
  await expect(hub.getByTestId("team-hub-project").filter({ hasText: "Graph collaboration lab" }))
    .toBeVisible();
  await expect(hub.getByTestId("team-hub-privacy")).toContainText("共享");
  await expect(hub.getByTestId("team-hub-counts")).toContainText("项目 1 个");

  const reportPanel = page.getByTestId("team-daily-report");
  await expect(reportPanel.getByTestId("team-report-totals")).toContainText("2 条活动");
  await expect(reportPanel.getByTestId("team-report-member")).toHaveCount(2);
  const firstItem = reportPanel.getByTestId("team-report-item").first();
  await expect(firstItem).toBeVisible();
  await expect(firstItem.getByRole("link")).toHaveAttribute("href", /\/projects\//);

  const recommendations = page.getByTestId("team-recommendations");
  await expect(recommendations.getByTestId("team-recommendation")).toHaveCount(1);
  await expect(recommendations.getByTestId("team-recommendation-member")).toHaveText("Member");
  await expect(recommendations.getByTestId("team-recommendation-reason")).toContainText(
    "Graph collaboration lab",
  );
  await expect(recommendations.getByTestId("team-recommendation-privacy")).toContainText(
    "工作区内共享",
  );
  await expect(recommendations.getByTestId("team-recommendation-topics").getByRole("link").first())
    .toBeVisible();

  // The private project and the member's personal activity stay in the member's own workspace.
  const text = (await page.locator("body").innerText()).replaceAll("不补零，也不显示 NaN", "").replaceAll("否则为 null", "");
  expect(text).not.toContain("Private member project");
  await memberContext.close();
});

test("TEAM-04/05/06: an empty workspace explains each empty list", async ({ page }) => {
  await signUp(page);
  await page.goto("/team");
  await expect(page.getByTestId("team-hub-empty")).toHaveText("这个工作区还没有项目。");
  await expect(page.getByTestId("team-report-empty")).toHaveText("该窗口没有团队活动。");
  await expect(page.getByTestId("team-recommendations-empty")).toContainText(
    "还没有其他成员",
  );
  const text = (await page.locator("body").innerText()).replaceAll("不补零，也不显示 NaN", "").replaceAll("否则为 null", "");
  expect(text).not.toMatch(/NaN|undefined|null/);
});
