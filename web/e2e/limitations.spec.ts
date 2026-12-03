// Limitations and directions (specs/limitations-analysis.md, B1-B5), through the real UI and
// the local fake language model.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Browser, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const CONTROL = process.env.E2E_CONTROL ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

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

/** Signs up, creates a project, uploads the file and opens the reader; returns the project URL. */
async function openReader(page: Page, file: string): Promise<string> {
  await signUp(page);
  const name = "Limitations project";
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  const projectUrl = page.url();
  await page.getByTestId("upload-input").setInputFiles(fixture(file));
  const row = page.getByTestId("paper-row").first();
  await expect(row.getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  await row.getByRole("link").click();
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  return projectUrl;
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

test("B1 and B2: the author group and the inferred group stay apart and quotes jump", async ({
  page,
}) => {
  await control(page, "/model?mode=limitations");
  await openReader(page, "multipage.pdf");
  await expect(page.getByTestId("limitations-panel")).toBeVisible();
  await expect(page.getByTestId("limitations-disclaimer")).toContainText("不是作者原话");

  await page.getByTestId("limitations-generate").click();
  const author = page.getByTestId("limitations-author");
  const inferred = page.getByTestId("limitations-inferred");
  await expect(author.getByTestId("limitations-author-item")).toHaveCount(1);
  await expect(author).toContainText("Authors name a stated limitation.");
  await expect(author.getByTestId("limitations-quote")).toContainText("Marker text");
  await expect(author).not.toContainText("unfindable");
  await expect(page.getByTestId("limitations-warnings")).toContainText("舍弃");
  await expect(page.getByTestId("limitations-coverage")).toContainText("基于 v1");
  await expect(page.getByTestId("limitations-meta")).toContainText("提示 v1");

  await expect(inferred.getByRole("heading")).toContainText("不是作者原话");
  await expect(inferred.getByTestId("limitations-inferred-item")).toHaveCount(2);
  await expect(inferred.getByTestId("limitations-inferred-badge").first()).toContainText("AI 推断");
  await expect(inferred).toContainText("A direction without a quote.");
  await expect(inferred).not.toContainText("A direction with no block.");
  await expect(author).not.toContainText("A direction grounded");

  await author.getByTestId("limitations-quote").click();
  await expect(page.locator('[data-testid="block"].selected')).toContainText("Marker text");
});

test("B3: a failing model shows an error and no result", async ({ page }) => {
  await control(page, "/model?mode=down");
  await openReader(page, "multipage.pdf");
  await page.getByTestId("limitations-generate").click();
  await expect(page.getByTestId("limitations-error")).toContainText("模型服务暂时不可用");
  await expect(page.getByTestId("limitations-result")).toHaveCount(0);
});

test("B4: two empty groups say not found and allow another try", async ({ page }) => {
  await control(page, "/model?mode=limitations_empty");
  await openReader(page, "multipage.pdf");
  await page.getByTestId("limitations-generate").click();
  await expect(page.getByTestId("limitations-author-not-found")).toContainText("未找到");
  await expect(page.getByTestId("limitations-inferred-not-found")).toContainText("未找到");
  await expect(page.getByTestId("limitations-empty")).toContainText("可以再生成一次");
  await expect(page.getByTestId("limitations-generate")).toBeEnabled();
});

test("B5: a viewer does not see the panel", async ({ page, browser }) => {
  const projectUrl = await openReader(page, "multipage.pdf");
  await expect(page.getByTestId("limitations-panel")).toBeVisible();
  const paperUrl = page.url();
  const { context, page: viewer } = await viewerOf(browser, page, projectUrl);
  await viewer.goto(paperUrl);
  await expect(viewer.getByTestId("page-indicator")).toBeVisible();
  await expect(viewer.getByTestId("limitations-panel")).toHaveCount(0);
  await context.close();
});
