// Experiment-design analysis (specs/047, E1-E5), driven through the real UI against the local
// fake model. The fake copies exact quotes out of whichever block names each category.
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
async function openReader(page: Page, file: string, projectName = "Experiment project") {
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

function section(page: Page, category: string) {
  return page.locator(`[data-testid="experiment-design-section"][data-category="${category}"]`);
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

test("E1: design categories show exact quotes, page refs and a labelled inference", async ({
  page,
}) => {
  await control(page, "/model?mode=experiment_design");
  await openReader(page, "experiment.pdf");
  await expect(page.getByTestId("experiment-design-privacy")).toContainText("Anthropic");

  await page.getByTestId("experiment-design-generate").click();
  await expect(page.getByTestId("experiment-design-version")).toContainText("v1");
  for (const [category, quote] of [
    ["baselines", "Baseline: ResNet-50."],
    ["datasets", "Dataset: ImageNet-1K."],
    ["metrics", "Metric: top-1 accuracy."],
    ["ablations", "Ablation: remove the gate."],
  ] as const) {
    await expect(section(page, category).getByTestId("experiment-design-item")).toHaveCount(1);
    await expect(section(page, category).getByTestId("ask-evidence-text")).toContainText(quote);
    await expect(section(page, category)).toContainText("第 1 页");
    await expect(section(page, category).getByTestId("experiment-design-empty")).toHaveCount(0);
  }
  await expect(section(page, "conditions")).toContainText("Settings: batch 256, 100 epochs.");
  await expect(section(page, "conditions").getByTestId("experiment-design-inferred")).toContainText(
    "模型推断（非原文）",
  );
  await expect(section(page, "limitations")).toContainText("Limitation: one dataset only.");
  await expect(page.getByTestId("experiment-design-nothing")).toHaveCount(0);
});

test("E2: a paper without these sections says 未找到 in every category", async ({ page }) => {
  await control(page, "/model?mode=experiment_design");
  await openReader(page, "multipage.pdf", "Plain paper");
  await page.getByTestId("experiment-design-generate").click();

  await expect(page.getByTestId("experiment-design-empty")).toHaveCount(6);
  for (const category of [
    "baselines",
    "datasets",
    "metrics",
    "ablations",
    "conditions",
    "limitations",
  ]) {
    await expect(section(page, category).getByTestId("experiment-design-empty")).toHaveText(
      "未找到",
    );
  }
  await expect(page.getByTestId("experiment-design-nothing")).toContainText("可以再分析一次");
});

test("E3: an upstream failure shows a Chinese error and can be retried", async ({ page }) => {
  await control(page, "/model?mode=down");
  await openReader(page, "experiment.pdf", "Failure paper");
  await page.getByTestId("experiment-design-generate").click();
  await expect(page.getByTestId("experiment-design-error")).toContainText("模型服务暂时不可用");
  await expect(page.getByTestId("experiment-design-result")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "重试" })).toBeVisible();

  await control(page, "/model?mode=experiment_design");
  await page.getByRole("button", { name: "重试" }).click();
  await expect(section(page, "baselines")).toContainText("Baseline: ResNet-50.");
  await expect(page.getByTestId("experiment-design-error")).toHaveCount(0);
});

test("E4: a result is never shown against another PDF version", async ({ page }) => {
  await control(page, "/model?mode=experiment_design");
  await openReader(page, "experiment.pdf", "Version paper");
  await page.getByTestId("experiment-design-generate").click();
  await expect(section(page, "baselines")).toContainText("Baseline: ResNet-50.");

  await page.getByLabel("上传新版本").setInputFiles(fixture("multipage.pdf"));
  await expect(page.getByRole("button", { name: /v2.*当前/ })).toBeDisabled();
  // The panel is remounted for the new version: the old analysis must not survive the switch.
  await expect(page.getByTestId("experiment-design-result")).toHaveCount(0);
  await expect(page.getByTestId("experiment-design-panel")).not.toContainText(
    "Baseline: ResNet-50.",
  );
  await expect(page.getByTestId("experiment-design-generate")).toBeVisible();
  await page.getByTestId("experiment-design-generate").click();
  await expect(page.getByTestId("experiment-design-empty")).toHaveCount(6);

  // Back to v1: still no result until v1 is analysed again, and then only v1's quotes.
  await page.getByRole("button", { name: "v1", exact: true }).click();
  await expect(page.getByTestId("experiment-design-result")).toHaveCount(0);
  await expect(page.getByTestId("experiment-design-generate")).toBeVisible();
  await page.getByTestId("experiment-design-generate").click();
  await expect(section(page, "baselines")).toContainText("Baseline: ResNet-50.");
  await expect(page.getByTestId("experiment-design-version")).toContainText("v1");
});

test("E5: a viewer does not see the analysis", async ({ page, browser }) => {
  const projectUrl = await openReader(page, "experiment.pdf", "Viewer project");
  await expect(page.getByTestId("experiment-design-panel")).toBeVisible();
  const paperUrl = page.url();
  const { context, page: viewer } = await viewerOf(browser, page, projectUrl);
  await viewer.goto(paperUrl);
  await expect(viewer.getByTestId("page-indicator")).toBeVisible();
  await expect(viewer.getByTestId("experiment-design-panel")).toHaveCount(0);
  await context.close();
});
