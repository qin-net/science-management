// Motivation analysis (specs/013, B1-B6), driven through the real UI against the local fake model.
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
  const name = "Motivation project";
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

test("B1 and B2: the two kinds stay apart on screen and in the saved note", async ({ page }) => {
  await control(page, "/model?mode=motivation");
  await openReader(page, "multipage.pdf");
  await expect(page.getByTestId("motivation-privacy")).toContainText("Anthropic");

  await page.getByTestId("motivation-generate").click();
  const authors = page.getByTestId("motivation-authors");
  const readings = page.getByTestId("motivation-interpretations");
  await expect(authors.getByTestId("motivation-statement")).toHaveCount(1);
  await expect(page.getByTestId("motivation-empty")).toHaveCount(0);
  await expect(authors).toContainText("Authors name a gap.");
  await expect(authors.getByTestId("ask-evidence-text")).toContainText("Marker text");
  await expect(authors.getByTestId("ask-evidence-text")).toBeVisible();
  await expect(authors.getByTestId("motivation-dropped")).toContainText("1 条");
  await expect(page.getByTestId("motivation-result")).not.toContainText("unfindable");

  await expect(readings.getByRole("heading")).toContainText("不是作者原话");
  await expect(readings.getByTestId("motivation-interpretation")).toHaveCount(2);
  await expect(readings.getByTestId("motivation-unsupported")).toHaveCount(1);
  await expect(authors).not.toContainText("Reading with a basis.");
  await expect(readings).not.toContainText("Authors name a gap.");

  await page.getByTestId("motivation-save").click();
  await expect(page.getByTestId("motivation-save")).toHaveText("已存为笔记");
  const note = page.getByTestId("note").first();
  await expect(note).toContainText("研究动机分析（模型生成，请核对原文）");
  await expect(note).toContainText("【作者陈述】Authors name a gap.（第 1 页）");
  await expect(note).toContainText("【模型解释】Reading with a basis.（第 1 页）");
  await expect(note).toContainText("【模型解释·无出处】Reading without a basis.");
  await expect(note).not.toContainText("unfindable");

  await page.reload();
  await expect(page.getByTestId("note").first()).toContainText("【作者陈述】");
});

test("B3: a failing model shows an error and offers nothing to save", async ({ page }) => {
  await control(page, "/model?mode=down");
  await openReader(page, "multipage.pdf");
  await page.getByTestId("motivation-generate").click();
  await expect(page.getByTestId("motivation-error")).toContainText("模型服务暂时不可用");
  await expect(page.getByTestId("motivation-result")).toHaveCount(0);
  await expect(page.getByTestId("motivation-save")).toHaveCount(0);
});

test("B4: an empty result says so, suggests trying again and offers nothing to save", async ({
  page,
}) => {
  await control(page, "/model?mode=motivation_empty");
  await openReader(page, "multipage.pdf");
  await page.getByTestId("motivation-generate").click();
  await expect(page.getByTestId("motivation-authors")).toContainText(
    "模型没有找到作者对动机的明确陈述",
  );
  await expect(page.getByTestId("motivation-interpretations")).toContainText("模型没有给出解释");
  await expect(page.getByTestId("motivation-empty")).toContainText("可以再生成一次");
  await expect(page.getByTestId("motivation-generate")).toBeEnabled();
  await expect(page.getByTestId("motivation-save")).toHaveCount(0);
});

test("B5: markup in the analysis and in the saved note stays text", async ({ page }) => {
  await control(page, "/model?mode=motivation_hostile");
  await openReader(page, "hostile.pdf");
  await page.getByTestId("motivation-generate").click();
  await expect(page.getByTestId("motivation-authors")).toContainText(
    "<img src=x onerror=window.__pwned=1>Authors name a gap.",
  );
  await page.getByTestId("motivation-save").click();
  await expect(page.getByTestId("note").first()).toContainText("<img src=x");
  await expect(page.locator("img")).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBe(
    undefined,
  );
});

test("B6: a viewer does not see the analysis", async ({ page, browser }) => {
  const projectUrl = await openReader(page, "multipage.pdf");
  await expect(page.getByTestId("motivation-panel")).toBeVisible();
  const paperUrl = page.url();
  const { context, page: viewer } = await viewerOf(browser, page, projectUrl);
  await viewer.goto(paperUrl);
  await expect(viewer.getByTestId("page-indicator")).toBeVisible();
  await expect(viewer.getByTestId("summary-panel")).toHaveCount(0);
  await expect(viewer.getByTestId("motivation-panel")).toHaveCount(0);
  await context.close();
});
