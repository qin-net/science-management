// Paper-to-Code (specs/extra-paper-code.md, E1-E4), through the real UI and the local fake
// language model. The panel must always carry the AI label and show only verified evidence.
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

/** Signs up, creates a project, uploads the file and opens the reader. */
async function openReader(page: Page, file: string): Promise<string> {
  await signUp(page);
  const name = "Paper code project";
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

test("E1: the AI label, verified evidence, copy and download are all present", async ({
  page,
}) => {
  await control(page, "/model?mode=paper_code");
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await openReader(page, "multipage.pdf");

  await expect(page.getByTestId("paper-code-panel")).toBeVisible();
  await expect(page.getByTestId("paper-code-disclaimer")).toContainText("AI 生成代码，需人工核验");
  await expect(page.getByTestId("paper-code-disclaimer")).toContainText("服务器不会执行");

  await page.getByTestId("paper-code-generate").click();
  await expect(page.getByTestId("paper-code-result")).toBeVisible();
  await expect(page.getByTestId("paper-code-label")).toContainText("AI 生成代码，需人工核验");
  await expect(page.getByTestId("paper-code-ai-label")).toContainText("需人工核验");
  await expect(page.getByTestId("paper-code-coverage")).toContainText("基于 v1");
  await expect(page.getByTestId("paper-code-meta")).toContainText("提示 v1");
  await expect(page.getByTestId("paper-code-block")).toContainText("import torch");
  await expect(page.getByTestId("paper-code-filename")).toContainText("method.py");

  const details = page.getByTestId("paper-code-detail");
  await expect(details).toHaveCount(1);
  await expect(details.first()).toContainText("作者描述的方法");
  await expect(page.getByTestId("paper-code-grounding")).not.toContainText("无法核对");
  await expect(page.getByTestId("paper-code-assumption")).toContainText("暂用 32");
  await expect(page.getByTestId("paper-code-results")).toContainText("正文标记");
  await expect(page.getByTestId("paper-code-results")).not.toContainText("99%");
  await expect(page.getByTestId("paper-code-warnings")).toContainText("舍弃");
  await expect(page.getByTestId("paper-code-dropped")).toContainText("无效块号");

  await page.getByTestId("paper-code-copy").click();
  await expect(page.getByTestId("paper-code-copy-note")).toContainText("已复制");
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toContain("import torch");

  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByTestId("paper-code-download").click(),
  ]);
  expect(download.suggestedFilename()).toBe("method.py");
});

test("E2: a failing model shows an error and no code", async ({ page }) => {
  await control(page, "/model?mode=down");
  await openReader(page, "multipage.pdf");
  await page.getByTestId("paper-code-generate").click();
  await expect(page.getByTestId("paper-code-error")).toContainText("模型服务暂时不可用");
  await expect(page.getByTestId("paper-code-result")).toHaveCount(0);
});

test("E3: an empty reply says not found and allows another try", async ({ page }) => {
  await control(page, "/model?mode=paper_code_empty");
  await openReader(page, "multipage.pdf");
  await page.getByTestId("paper-code-generate").click();
  await expect(page.getByTestId("paper-code-not-found")).toContainText("未找到");
  await expect(page.getByTestId("paper-code-block")).toHaveCount(0);
  await expect(page.getByTestId("paper-code-generate")).toBeEnabled();
});

test("E4: a viewer does not see the panel", async ({ page, browser }) => {
  const projectUrl = await openReader(page, "multipage.pdf");
  await expect(page.getByTestId("paper-code-panel")).toBeVisible();
  const paperUrl = page.url();
  const { context, page: viewer } = await viewerOf(browser, page, projectUrl);
  await viewer.goto(paperUrl);
  await expect(viewer.getByTestId("page-indicator")).toBeVisible();
  await expect(viewer.getByTestId("paper-code-panel")).toHaveCount(0);
  await context.close();
});
