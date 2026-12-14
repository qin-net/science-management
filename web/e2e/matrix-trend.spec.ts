import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

async function setPaper(page: Page, index: number, title: string, year: string) {
  const row = page.getByTestId("paper-row").nth(index);
  await row.getByRole("link").first().click();
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  await page.locator('input[name="title"]').fill(title);
  await page.locator('input[name="year"]').fill(year);
  await page.getByRole("button", { name: "保存信息" }).click();
  await expect(page.locator('input[name="year"]')).toHaveValue(year);
  await page.goBack();
  await expect(page.getByTestId("paper-row").nth(index)).toBeVisible();
}

async function editCell(page: Page, paper: string, dimension: string, text: string) {
  const matrix = page.getByRole("region", { name: "文献矩阵" });
  const row = matrix.getByRole("row", { name: new RegExp(paper) });
  await row.getByRole("button", { name: `编辑${dimension}` }).click();
  await matrix.getByLabel("对照内容").fill(text);
  await matrix.getByRole("button", { name: "保存矩阵内容" }).click();
  await expect(row.getByText(text.split("\n")[0])).toBeVisible();
}

test("MATRIX-03 groups matrix papers into year buckets with method and dataset tags", async ({
  page,
}) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Trend tester");
  await page.getByLabel("邮箱").fill(`trend-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Trend fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Trend fixture" }).first().click();

  // Two real PDFs; both carry a year even though the PDFs themselves do not.
  const upload = page.getByTestId("upload-input");
  await upload.setInputFiles(path.join(process.env.E2E_FIXTURES ?? "", "multipage.pdf"));
  await expect(page.getByTestId("paper-row")).toHaveCount(1);
  await upload.setInputFiles(path.join(process.env.E2E_FIXTURES ?? "", "outline.pdf"));
  await expect(page.getByTestId("paper-row")).toHaveCount(2);
  const statuses = page.getByTestId("paper-row").getByTestId("job-status");
  await expect(statuses.nth(0)).toHaveAttribute("data-status", "succeeded");
  await expect(statuses.nth(1)).toHaveAttribute("data-status", "succeeded");

  await setPaper(page, 0, "Beta study", "2022");
  await setPaper(page, 1, "Alpha study", "2020");

  await editCell(page, "Alpha study", "方法", "Logistic regression\nsecond line");
  await editCell(page, "Alpha study", "数据集", "ImageNet");
  await editCell(page, "Alpha study", "创新", "Early baseline");
  await editCell(page, "Beta study", "方法", "logistic regression");
  await editCell(page, "Beta study", "数据集", "imagenet");

  // Cells are entered after the panel loaded, so reload to fetch the derived timeline.
  await page.reload();
  const trend = page.getByTestId("matrix-trend");
  await expect(trend.getByRole("heading", { name: "趋势时间线" })).toBeVisible();

  const years = trend.getByTestId("trend-year");
  await expect(years).toHaveCount(2);
  await expect(years.nth(0)).toContainText("2020");
  await expect(years.nth(1)).toContainText("2022");

  await years.nth(0).click();
  const bucket2020 = trend.locator('[data-testid="trend-bucket"][data-year="2020"]');
  await expect(bucket2020).toHaveAttribute("open", "");
  const alpha = bucket2020.getByTestId("trend-paper").filter({ hasText: "Alpha study" });
  await expect(alpha.getByTestId("trend-method")).toContainText("Logistic regression");
  await expect(alpha.getByTestId("trend-method")).not.toContainText("second line");
  await expect(alpha.getByTestId("trend-dataset")).toContainText("ImageNet");
  await expect(alpha.getByTestId("trend-innovation")).toContainText("Early baseline");

  const bucket2022 = trend.locator('[data-testid="trend-bucket"][data-year="2022"]');
  const beta = bucket2022.getByTestId("trend-paper").filter({ hasText: "Beta study" });
  await expect(beta.getByTestId("trend-method")).toContainText("logistic regression");
  await expect(beta.getByTestId("trend-dataset")).toContainText("imagenet");

  // First appearance uses trim + casefold, so 2020 wins for the shared method text.
  await expect(trend.getByTestId("trend-first-method")).toContainText("2020");
  await expect(trend.getByTestId("trend-first-method")).not.toContainText("2022");
  await expect(trend.getByTestId("trend-first-dataset")).toContainText("2020");
});
