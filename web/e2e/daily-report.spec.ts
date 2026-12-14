// AI research daily report (specs/daily-report.md, R1-R4) against the local fake model.
import { randomUUID } from "node:crypto";

import { expect, type Browser, type Page, test } from "@playwright/test";

const CONTROL = process.env.E2E_CONTROL ?? "";

async function control(page: Page, route: string): Promise<{ count?: number }> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
  return response.json();
}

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

async function viewerOf(browser: Browser, owner: Page, projectUrl: string) {
  const context = await browser.newContext();
  const page = await context.newPage();
  const email = await signUp(page, "Viewer");
  await owner.goto(projectUrl);
  await owner.getByLabel("添加已注册用户（邮箱）").fill(email);
  await owner.locator('select[name="role"]').selectOption("viewer");
  await owner.getByRole("button", { name: "添加成员" }).click();
  await expect(owner.getByRole("listitem").filter({ hasText: email })).toBeVisible();
  return { context, page };
}

test("R1: real events become a grounded report and an invented source is dropped", async ({
  page,
}) => {
  await control(page, "/model?mode=daily_report");
  await signUp(page);
  await createProject(page, "Daily report lab");
  await page.goto("/lab");

  const panel = page.getByTestId("daily-report");
  await expect(panel.getByTestId("daily-report-privacy")).toContainText("Anthropic");
  await expect(panel.getByTestId("daily-report-result")).toHaveCount(0);
  await panel.getByTestId("daily-report-generate").click();

  await expect(panel.getByTestId("daily-report-result")).toBeVisible();
  await expect(panel.getByTestId("daily-report-summary")).toHaveText("今天推进了项目工作。");
  await expect(panel.getByTestId("daily-report-item")).toHaveCount(1);
  await expect(panel.getByTestId("daily-report-item")).toContainText("完成了一项真实活动。");
  await expect(panel).not.toContainText("引用不存在的事件。");
  await expect(panel.getByTestId("daily-report-dropped")).toContainText("1 个不存在的来源");
  await expect(panel.getByTestId("daily-report-dropped")).toContainText("1 条内容没有真实来源");
  await expect(panel.getByTestId("daily-report-item-source")).toBeVisible();

  // The source list comes from the database, and its link reaches the real object.
  const source = panel.getByTestId("daily-report-source").first();
  await expect(source).toContainText("创建项目");
  await expect(source).toContainText("Daily report lab");
  await source.getByRole("link").click();
  await expect(page.getByRole("heading", { name: "Daily report lab", level: 1 })).toBeVisible();
  expect((await control(page, "/model-seen")).count).toBe(1);
});

test("R2: an empty day says so without calling the model", async ({ page }) => {
  await control(page, "/model?mode=ok");
  await signUp(page);
  await page.goto("/lab");
  const before = (await control(page, "/model-seen")).count;
  const panel = page.getByTestId("daily-report");
  await panel.getByTestId("daily-report-generate").click();

  await expect(panel.getByTestId("daily-report-empty")).toHaveText("今天没有活动，未生成日报。");
  await expect(panel.getByTestId("daily-report-result")).toHaveCount(0);
  expect((await control(page, "/model-seen")).count).toBe(before);
  // The home page also shows the digital twin rule ("否则为 null"), which is legitimate copy;
  // only the report panel must be free of leaked JavaScript values.
  const text = await panel.innerText();
  expect(text).not.toMatch(/NaN|undefined|null/);
});

test("R3: an upstream failure shows a Chinese error with retry", async ({ page }) => {
  await control(page, "/model?mode=down");
  await signUp(page);
  await createProject(page, "Failing report");
  await page.goto("/lab");
  const panel = page.getByTestId("daily-report");
  await panel.getByTestId("daily-report-generate").click();

  await expect(panel.getByTestId("daily-report-error")).toContainText("模型服务暂时不可用");
  await expect(panel.getByTestId("daily-report-error").getByRole("button", { name: "重试" }))
    .toBeVisible();
  await expect(panel.getByTestId("daily-report-result")).toHaveCount(0);
});

test("R4: a viewer can read and generate the report", async ({ browser, page }) => {
  await control(page, "/model?mode=daily_report");
  await signUp(page);
  const projectUrl = await createProject(page, "Viewer report");
  const viewer = await viewerOf(browser, page, projectUrl);
  await viewer.page.goto("/lab");

  const panel = viewer.page.getByTestId("daily-report");
  await panel.getByTestId("daily-report-generate").click();
  await expect(panel.getByTestId("daily-report-result")).toBeVisible();
  await expect(panel.getByTestId("daily-report-summary")).toHaveText("今天推进了项目工作。");
  await viewer.context.close();
});
