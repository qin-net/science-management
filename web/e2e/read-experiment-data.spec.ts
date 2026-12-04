// Experiment data extraction (specs/read-experiment-data.md, B1-B5), through the real UI and
// the local fake language model. The fake copies exact quotes out of the matching blocks.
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
async function openReader(page: Page, file: string, projectName = "Experiment data project") {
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

test("B1 and B2: datasets, metrics, baselines, table cells and figure estimates show up", async ({
  page,
}) => {
  await control(page, "/model?mode=experiment_data");
  await openReader(page, "experiment-data.pdf");
  await expect(page.getByTestId("experiment-data-panel")).toBeVisible();
  await expect(page.getByTestId("experiment-data-disclaimer")).toContainText("图中估读");

  await page.getByTestId("experiment-data-generate").click();
  await expect(page.getByTestId("experiment-data-version")).toContainText("v1");

  const datasets = page.getByTestId("experiment-data-datasets");
  await expect(datasets.getByTestId("experiment-data-item")).toHaveCount(1);
  await expect(datasets).toContainText("ImageNet-1K");

  const metrics = page.getByTestId("experiment-data-metrics");
  await expect(metrics).toContainText("top-1 accuracy");
  await expect(metrics).toContainText("单位 %");

  const baselines = page.getByTestId("experiment-data-baselines");
  await expect(baselines).toContainText("ResNet-50");

  const tables = page.getByTestId("experiment-data-tables");
  await expect(tables.getByTestId("experiment-data-table")).toHaveCount(1);
  await expect(tables).toContainText("Table 1");
  await expect(tables.getByTestId("experiment-data-table-rows")).toContainText("82.3");
  await expect(tables.getByTestId("experiment-data-table-rows")).toContainText("25.6");

  const results = page.getByTestId("experiment-data-results");
  await expect(results.getByTestId("experiment-data-result")).toHaveCount(2);
  const estimated = results.locator('[data-estimated="true"]');
  await expect(estimated).toHaveCount(1);
  await expect(estimated.getByTestId("experiment-data-estimated")).toContainText("图中估读");
  await expect(estimated).toContainText("84.1");
  await expect(results).toContainText("82.3");
  await expect(results).toContainText("ImageNet-1K");

  await datasets.getByTestId("experiment-data-quote").click();
  await expect(page.locator('[data-testid="block"].selected')).toContainText("ImageNet-1K");
});

test("B3: an upstream failure shows a Chinese error and can be retried", async ({ page }) => {
  await control(page, "/model?mode=down");
  await openReader(page, "experiment-data.pdf", "Failure paper");
  await page.getByTestId("experiment-data-generate").click();
  await expect(page.getByTestId("experiment-data-error")).toContainText("模型服务暂时不可用");
  await expect(page.getByTestId("experiment-data-result")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "重试" })).toBeVisible();

  await control(page, "/model?mode=experiment_data");
  await page.getByRole("button", { name: "重试" }).click();
  await expect(page.getByTestId("experiment-data-datasets")).toContainText("ImageNet-1K");
  await expect(page.getByTestId("experiment-data-error")).toHaveCount(0);
});

test("B4: a paper without these sections says 未找到 in all five groups", async ({ page }) => {
  await control(page, "/model?mode=experiment_data");
  await openReader(page, "multipage.pdf", "Plain paper");
  await page.getByTestId("experiment-data-generate").click();

  await expect(page.getByTestId("experiment-data-empty")).toHaveCount(5);
  for (const section of ["datasets", "metrics", "baselines", "tables", "results"]) {
    await expect(
      page.locator(`[data-testid="experiment-data-empty"][data-section="${section}"]`),
    ).toHaveText("未找到");
  }
  await expect(page.getByTestId("experiment-data-nothing")).toContainText("可以再抽取一次");
});

test("B5: a viewer does not see the panel", async ({ page, browser }) => {
  const projectUrl = await openReader(page, "experiment-data.pdf", "Viewer project");
  await expect(page.getByTestId("experiment-data-panel")).toBeVisible();
  const paperUrl = page.url();
  const { context, page: viewer } = await viewerOf(browser, page, projectUrl);
  await viewer.goto(paperUrl);
  await expect(viewer.getByTestId("page-indicator")).toBeVisible();
  await expect(viewer.getByTestId("experiment-data-panel")).toHaveCount(0);
  await context.close();
});
