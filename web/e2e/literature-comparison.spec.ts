import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

async function renamePaper(page: Page, index: number, title: string) {
  const row = page.getByTestId("paper-row").nth(index);
  await row.getByRole("link").first().click();
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  await page.locator('input[name="title"]').fill(title);
  await page.getByRole("button", { name: "保存信息" }).click();
  await expect(page.locator('input[name="title"]')).toHaveValue(title);
  await page.goBack();
  await expect(page.getByTestId("paper-row").nth(index)).toBeVisible();
}

async function editCell(page: Page, paper: string, dimension: string, text: string) {
  const matrix = page.getByRole("region", { name: "文献矩阵" });
  const row = matrix.getByRole("row", { name: new RegExp(paper) });
  await row.getByRole("button", { name: `编辑${dimension}` }).click();
  await matrix.getByLabel("对照内容").fill(text);
  await matrix.getByRole("button", { name: "保存矩阵内容" }).click();
  await expect(matrix.getByText(text)).toBeVisible();
}

async function editCellWithEvidence(
  page: Page,
  paper: string,
  dimension: string,
  text: string,
  pageNo: number,
  blockLabel: string,
) {
  const matrix = page.getByRole("region", { name: "文献矩阵" });
  const row = matrix.getByRole("row", { name: new RegExp(paper) });
  await row.getByRole("button", { name: `编辑${dimension}` }).click();
  await matrix.getByLabel("对照内容").fill(text);
  await matrix.getByLabel("证据页码").fill(String(pageNo));
  await matrix.getByLabel("原文片段").selectOption({ label: blockLabel });
  await matrix.getByRole("button", { name: "保存矩阵内容" }).click();
  await expect(matrix.getByText(text)).toBeVisible();
}

test("READ-18 compares seeded matrix papers with evidence and an incomparable warning", async ({
  page,
}) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Comparison tester");
  await page.getByLabel("邮箱").fill(`comparison-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Comparison fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Comparison fixture" }).first().click();

  // Two distinct real PDFs (text_pdf embeds a unique token, so this is not a duplicate).
  const upload = page.getByTestId("upload-input");
  await upload.setInputFiles(path.join(process.env.E2E_FIXTURES ?? "", "multipage.pdf"));
  await expect(page.getByTestId("paper-row")).toHaveCount(1);
  await upload.setInputFiles(path.join(process.env.E2E_FIXTURES ?? "", "outline.pdf"));
  await expect(page.getByTestId("paper-row")).toHaveCount(2);
  const statuses = page.getByTestId("paper-row").getByTestId("job-status");
  await expect(statuses.nth(0)).toHaveAttribute("data-status", "succeeded");
  await expect(statuses.nth(1)).toHaveAttribute("data-status", "succeeded");

  await renamePaper(page, 0, "Beta study");
  await renamePaper(page, 1, "Alpha study");

  // Same dataset text would be comparable; here the two datasets differ. Method has evidence.
  await editCellWithEvidence(page, "Alpha study", "数据集", "ImageNet", 2, "Marker text 2");
  await editCellWithEvidence(page, "Beta study", "数据集", "CIFAR-10", 2, "Marker text 2");
  await editCell(page, "Alpha study", "方法", "Logistic regression");
  await editCell(page, "Beta study", "方法", "Transformer");
  // 创新 stays empty on both papers: it must be shown as 未提取, never invented.

  // The comparison panel loads the paper list once; reload after seeding the matrix.
  await page.reload();
  const panel = page.getByRole("region", { name: "多篇论文对比" });
  await expect(panel).toBeVisible();
  await panel.getByRole("checkbox", { name: "Alpha study" }).check();
  await panel.getByRole("checkbox", { name: "Beta study" }).check();
  await panel.getByTestId("comparison-generate").click();

  const result = panel.getByTestId("comparison-result");
  await expect(result).toBeVisible();
  await expect(result).toContainText("部分维度未提取");

  // Differing datasets make both the dataset and the content dimensions incomparable.
  const warning = result.getByTestId("comparison-incomparable-warning");
  await expect(warning).toBeVisible();
  await expect(warning).toContainText("条件不同");
  await expect(warning).toContainText("方法");

  const methodRow = result.locator(
    '[data-testid="comparison-dimension"][data-dimension="method"]',
  );
  await expect(methodRow).toContainText("Logistic regression");
  await expect(methodRow).toContainText("Transformer");
  await expect(methodRow.getByTestId("comparison-verdict")).toHaveText("不可比");

  const datasetRow = result.locator(
    '[data-testid="comparison-dimension"][data-dimension="dataset"]',
  );
  await expect(datasetRow).toContainText("ImageNet");
  await expect(datasetRow).toContainText("CIFAR-10");
  await expect(datasetRow.getByTestId("comparison-verdict")).toHaveText("不可比");
  await expect(datasetRow.getByRole("link", { name: "原文第 2 页" })).toHaveCount(2);

  // A dimension nobody filled is explicit, not a fabricated value.
  const innovationRow = result
    .getByTestId("comparison-dimension")
    .filter({ hasText: "创新" });
  await expect(innovationRow).toContainText("未提取");
  await expect(innovationRow.getByTestId("comparison-verdict")).toHaveText("不可比");

  // Fewer than two papers is blocked in the UI and rejected by the API.
  await panel.getByRole("checkbox", { name: "Beta study" }).uncheck();
  await expect(panel.getByTestId("comparison-generate")).toBeDisabled();
  await expect(panel.getByText("请选择 2 至 5 篇不同文献")).toBeVisible();

  const projectId = page.url().match(/\/projects\/([0-9a-f-]+)/)?.[1];
  expect(projectId).toBeTruthy();
  const papersResponse = await page.request.get(
    `/api/v1/projects/${projectId}/papers?offset=0&limit=200`,
  );
  expect(papersResponse.ok()).toBeTruthy();
  const papers = (await papersResponse.json()).items as { id: string }[];
  expect(papers.length).toBe(2);

  const tooFew = await page.request.get(
    `/api/v1/projects/${projectId}/literature-comparison?paper_ids=${papers[0].id}`,
  );
  expect(tooFew.status()).toBe(422);
  expect((await tooFew.json()).error.code).toBe("invalid_comparison_papers");

  const unknown = await page.request.get(
    `/api/v1/projects/${projectId}/literature-comparison?paper_ids=${papers[0].id}&paper_ids=${randomUUID()}`,
  );
  expect(unknown.status()).toBe(404);
  expect((await unknown.json()).error.code).toBe("not_found");

  // Evidence links open the reader at the stored block's page.
  await datasetRow.getByRole("link", { name: "原文第 2 页" }).first().click();
  await expect(page.getByTestId("pdf-page")).toHaveAttribute("data-rendered-page", "2");
});
