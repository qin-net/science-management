// Formula detection and AI explanation (specs/read-formula-detect E1-E4), driven through the real
// UI. Detection is local and free; only the focused explanation reaches the fake model.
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

async function openReader(page: Page, file: string, projectName = "Formula detection") {
  await signUp(page);
  await page.getByLabel("项目名称").fill(projectName);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: projectName }).first().click();
  await expect(page.getByRole("heading", { name: projectName, level: 1 })).toBeVisible();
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

test("E1: a detected formula explains with an AI label, evidence and a location jump", async ({
  page,
}) => {
  await control(page, "/model?mode=formula_explain");
  await openReader(page, "formula.pdf");

  const detected = page.getByTestId("detected-formula").first();
  await expect(detected.getByTestId("detected-formula-text")).toContainText("y = W_q x + b");
  await expect(detected.getByTestId("detected-formula-page")).toContainText("第 1 页");
  await expect(page.getByTestId("formula-detect-empty")).toHaveCount(0);

  await detected.getByTestId("detected-formula-explain").click();
  await expect(page.getByTestId("formula-ai-label")).toHaveText("AI 解释");
  const segment = page.getByTestId("formula-explanation-segment").first();
  await expect(segment).toContainText("该式先做线性变换");
  await expect(segment.getByTestId("ask-evidence-text")).toContainText("y = W_q x + b");
  await expect(segment).toContainText("第 1 页");
  // The fake also returned an unsupported reading; the server must drop it.
  await expect(page.getByTestId("formula-explanation-dropped-quotes")).toContainText("1 处引文");
  await expect(page.getByTestId("formula-explanation")).not.toContainText("归一化层");

  await detected.getByTestId("detected-formula-locate").click();
  await expect(page.getByTestId("page-indicator")).toContainText("第 1");
  await expect(
    page.getByTestId("block").filter({ hasText: "y = W_q x + b" }).first(),
  ).toHaveClass(/selected/);
});

test("E2: a paper without formulas shows an explicit empty state", async ({ page }) => {
  await control(page, "/model?mode=formula_explain");
  await openReader(page, "multipage.pdf", "Plain detection");

  await expect(page.getByTestId("formula-detect-empty")).toContainText("未识别到公式");
  await expect(page.getByTestId("detected-formula")).toHaveCount(0);
  await expect(page.getByTestId("formula-explanation")).toHaveCount(0);
});

test("E3: switching PDF versions clears detection and explanation", async ({ page }) => {
  await control(page, "/model?mode=formula_explain");
  await openReader(page, "formula.pdf", "Detection versions");
  await expect(page.getByTestId("detected-formula").first()).toContainText("y = W_q x + b");
  await page.getByTestId("detected-formula").first().getByTestId("detected-formula-explain").click();
  await expect(page.getByTestId("formula-ai-label")).toBeVisible();

  await page.getByLabel("上传新版本").setInputFiles(fixture("multipage.pdf"));
  await expect(page.getByRole("button", { name: /v2.*当前/ })).toBeDisabled();
  await expect(page.getByTestId("formula-explanation")).toHaveCount(0);
  await expect(page.getByTestId("formula-detect-empty")).toContainText("未识别到公式");

  await page.getByRole("button", { name: "v1", exact: true }).click();
  await expect(page.getByTestId("formula-explanation")).toHaveCount(0);
  await expect(page.getByTestId("detected-formula").first()).toContainText("y = W_q x + b");
});

test("E4: a failed explanation is Chinese and retryable; viewers see no panel", async ({
  page,
  browser,
}) => {
  await control(page, "/model?mode=down");
  const projectUrl = await openReader(page, "formula.pdf", "Detection failure");
  const detected = page.getByTestId("detected-formula").first();
  await expect(detected).toBeVisible();
  await detected.getByTestId("detected-formula-explain").click();
  await expect(page.getByTestId("formula-explanation-error")).toContainText("模型服务暂时不可用");
  await expect(page.getByTestId("formula-explanation")).toHaveCount(0);

  await control(page, "/model?mode=formula_explain");
  await page.getByRole("button", { name: "重试" }).click();
  await expect(page.getByTestId("formula-ai-label")).toHaveText("AI 解释");
  await expect(page.getByTestId("formula-explanation-error")).toHaveCount(0);

  const paperUrl = page.url();
  const { context, page: viewer } = await viewerOf(browser, page, projectUrl);
  await viewer.goto(paperUrl);
  await expect(viewer.getByTestId("page-indicator")).toBeVisible();
  await expect(viewer.getByTestId("formula-panel")).toHaveCount(0);
  await context.close();
});
