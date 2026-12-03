// Reproducibility guide (specs/047, B1-B6), driven through the real UI against the local fake model.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Browser, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const CONTROL = process.env.E2E_CONTROL ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function control(page: Page, route: string): Promise<void> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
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
  const name = "Reproducibility project";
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

test("B1 and B2: quoted steps and the missing checklist are both shown", async ({ page }) => {
  await control(page, "/model?mode=repro");
  await openReader(page, "multipage.pdf");
  await expect(page.getByTestId("repro-privacy")).toContainText("Anthropic");

  await page.getByTestId("repro-generate").click();
  const result = page.getByTestId("repro-result");
  await expect(result).toBeVisible();

  const items = result.getByTestId("repro-item");
  expect(await items.count()).toBeGreaterThan(1);
  await expect(result.getByTestId("repro-author-stated").first()).toHaveText("作者陈述");
  await expect(result.getByTestId("repro-inferred").first()).toHaveText("模型推断");
  await expect(result.getByTestId("ask-evidence-text").first()).toContainText("Marker text");
  await expect(result.getByTestId("repro-unsupported")).toHaveCount(1);

  // The missing checklist is first-class: it contradicts nothing and says 未找到 with a reason.
  const missing = result.getByTestId("repro-missing-item");
  expect(await missing.count()).toBeGreaterThan(0);
  await expect(result.getByTestId("repro-missing")).toContainText("未找到");
  await expect(result.getByTestId("repro-missing")).toContainText("最优学习率");

  // A quote that is not in the parsed text is dropped, not shown as the authors' words.
  await expect(result).not.toContainText("This command was never in the paper.");
  await expect(result.getByTestId("repro-dropped")).toContainText("1 条");
  await expect(result).toContainText("模型：");
});

test("B3: a paper without the details shows 未找到 for every category", async ({ page }) => {
  await control(page, "/model?mode=repro_empty");
  await openReader(page, "multipage.pdf");
  await page.getByTestId("repro-generate").click();

  const result = page.getByTestId("repro-result");
  await expect(result.getByTestId("repro-missing-item")).toHaveCount(6);
  await expect(result.getByTestId("repro-missing")).toContainText("未找到");
  await expect(result.getByTestId("repro-empty")).toContainText("没有从原文中提取");
  await expect(page.getByTestId("repro-generate")).toBeEnabled();
});

test("B4: a failing model shows an error, and retry generates the guide", async ({ page }) => {
  await control(page, "/model?mode=down");
  await openReader(page, "multipage.pdf");
  await page.getByTestId("repro-generate").click();
  await expect(page.getByTestId("repro-error")).toContainText("模型服务暂时不可用");
  await expect(page.getByTestId("repro-result")).toHaveCount(0);

  await control(page, "/model?mode=repro");
  await page.getByTestId("repro-error").getByRole("button", { name: "重试" }).click();
  await expect(page.getByTestId("repro-result")).toContainText("作者陈述");
});

test("B5: a result for another PDF version is not rendered", async ({ page }) => {
  await control(page, "/model?mode=repro");
  await openReader(page, "multipage.pdf");
  await page.getByTestId("repro-generate").click();
  await expect(page.getByTestId("repro-result")).toContainText("作者陈述");

  await page.getByLabel("上传新版本").setInputFiles(fixture("hostile.pdf"));
  await expect(page.getByRole("button", { name: /v2.*当前/ })).toBeDisabled();
  await expect(page.getByTestId("repro-stale")).toContainText("另一个 PDF 版本");
  await expect(page.getByTestId("repro-result")).toHaveCount(0);
  await expect(page.getByTestId("repro-panel")).not.toContainText("作者使用 Python 运行实验");
});

test("B6: a viewer sees no reproducibility panel", async ({ browser, page }) => {
  const projectUrl = await openReader(page, "multipage.pdf");
  const readerUrl = page.url();
  const { context, page: viewer } = await viewerOf(browser, page, projectUrl);
  await viewer.goto(readerUrl);
  await expect(viewer.getByTestId("page-indicator")).toBeVisible();
  await expect(viewer.getByTestId("repro-panel")).toHaveCount(0);
  await context.close();
});
