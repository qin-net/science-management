// Tensor dimensions and formula derivation (specs/047, E1-E5), driven through the real UI against
// the local fake model. The fake copies exact quotes out of the blocks that name the formula,
// symbols and assumption.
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
async function openReader(page: Page, file: string, projectName = "Formula project") {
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

function section(page: Page, name: string) {
  return page.locator(`[data-testid="formula-section"][data-section="${name}"]`);
}

async function generate(page: Page, excerpt: string) {
  await page.getByTestId("formula-excerpt").fill(excerpt);
  await page.getByTestId("formula-generate").click();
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

test("E1: symbols, shapes and the derivation carry page-linked quotes", async ({ page }) => {
  await control(page, "/model?mode=formula");
  await openReader(page, "formula.pdf");
  await expect(page.getByTestId("formula-privacy")).toContainText("Anthropic");

  await generate(page, "Formula: y = W_q x + b.");
  await expect(page.getByTestId("formula-version")).toContainText("v1");
  const weight = section(page, "symbols").getByTestId("formula-symbol-row").filter({
    has: page.getByTestId("formula-symbol-name").getByText("W_q", { exact: true }),
  });
  await expect(weight.getByTestId("formula-shape")).toContainText("d_model × d_k");
  await expect(weight.getByTestId("ask-evidence-text")).toContainText(
    "Symbol: W_q, query weight matrix",
  );
  await expect(weight).toContainText("第 1 页");
  await expect(section(page, "symbols").getByTestId("formula-inferred")).toContainText(
    "模型推断（非原文）",
  );

  const formula = section(page, "formulas").getByTestId("formula-statement");
  await expect(formula).toContainText("y = W_q x + b");
  await expect(formula.getByTestId("ask-evidence-text")).toContainText("Formula: y = W_q x + b.");
  await expect(section(page, "steps")).toContainText("先用 W_q 做线性变换");
  await expect(section(page, "steps").getByTestId("formula-inferred")).toContainText(
    "模型推断（非原文）",
  );
  await expect(section(page, "assumptions")).toContainText("Assumption: the batch size is B.");
  await expect(page.getByTestId("formula-not-found")).toHaveCount(0);
});

test("E2: a paper without formulas shows an explicit empty state", async ({ page }) => {
  await control(page, "/model?mode=formula");
  await openReader(page, "multipage.pdf", "Plain paper");
  await generate(page, "Marker text 1");

  await expect(page.getByTestId("formula-not-found")).toContainText("可能原文没有公式");
  await expect(page.getByTestId("formula-empty")).toHaveCount(4);
  for (const name of ["symbols", "formulas", "steps", "assumptions"]) {
    await expect(section(page, name).getByTestId("formula-empty")).toHaveText("未找到");
  }
  await expect(page.getByTestId("formula-generate")).toBeEnabled();
});

test("E3: an upstream failure shows a Chinese error and can be retried", async ({ page }) => {
  await control(page, "/model?mode=down");
  await openReader(page, "formula.pdf", "Failure paper");
  await generate(page, "Formula: y = W_q x + b.");
  await expect(page.getByTestId("formula-error")).toContainText("模型服务暂时不可用");
  await expect(page.getByTestId("formula-result")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "重试" })).toBeVisible();

  await control(page, "/model?mode=formula");
  await page.getByRole("button", { name: "重试" }).click();
  await expect(section(page, "formulas")).toContainText("y = W_q x + b");
  await expect(page.getByTestId("formula-error")).toHaveCount(0);
});

test("E4: a result is never shown against another PDF version", async ({ page }) => {
  await control(page, "/model?mode=formula");
  await openReader(page, "formula.pdf", "Version paper");
  await generate(page, "Formula: y = W_q x + b.");
  await expect(section(page, "formulas")).toContainText("y = W_q x + b");

  await page.getByLabel("上传新版本").setInputFiles(fixture("multipage.pdf"));
  await expect(page.getByRole("button", { name: /v2.*当前/ })).toBeDisabled();
  // The panel is remounted for the new version: the old analysis must not survive the switch.
  await expect(page.getByTestId("formula-result")).toHaveCount(0);
  await expect(page.getByTestId("formula-panel")).not.toContainText("y = W_q x + b");
  await generate(page, "Marker text 1");
  await expect(page.getByTestId("formula-not-found")).toBeVisible();

  // Back to v1: still no result until v1 is analysed again.
  await page.getByRole("button", { name: "v1", exact: true }).click();
  await expect(page.getByTestId("formula-result")).toHaveCount(0);
  await generate(page, "Formula: y = W_q x + b.");
  await expect(section(page, "formulas")).toContainText("y = W_q x + b");
  await expect(page.getByTestId("formula-version")).toContainText("v1");
});

test("E5: a viewer does not see the formula panel", async ({ page, browser }) => {
  const projectUrl = await openReader(page, "formula.pdf", "Viewer project");
  await expect(page.getByTestId("formula-panel")).toBeVisible();
  const paperUrl = page.url();
  const { context, page: viewer } = await viewerOf(browser, page, projectUrl);
  await viewer.goto(paperUrl);
  await expect(viewer.getByTestId("page-indicator")).toBeVisible();
  await expect(viewer.getByTestId("formula-panel")).toHaveCount(0);
  await context.close();
});
