import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, test } from "@playwright/test";

test("S021 edits a matrix cell, persists it, and opens the original PDF block", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Matrix tester");
  await page.getByLabel("邮箱").fill(`matrix-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Matrix fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Matrix fixture" }).first().click();
  await page.getByTestId("upload-input").setInputFiles(path.join(process.env.E2E_FIXTURES ?? "", "multipage.pdf"));
  await expect(page.getByTestId("paper-row").getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  const matrix = page.getByRole("region", { name: "文献矩阵" });
  await matrix.getByRole("button", { name: "刷新矩阵" }).click();
  await matrix.getByRole("button", { name: "编辑方法" }).click();
  await matrix.getByLabel("对照内容").fill("Marker text 2");
  await matrix.getByLabel("证据页码").fill("2");
  await matrix.getByLabel("原文片段").selectOption({ label: "Marker text 2" });
  await matrix.getByRole("button", { name: "保存矩阵内容" }).click();
  await expect(matrix.getByText("Marker text 2").first()).toBeVisible();
  await page.reload();
  const evidence = matrix.getByTestId("matrix-source");
  await expect(evidence).toContainText("第 2 页");
  await evidence.click();
  const sentence = matrix.getByTestId("matrix-sentences").getByRole("link").first();
  await expect(sentence).toBeVisible();
  await sentence.click();
  await expect(page.getByTestId("pdf-page")).toHaveAttribute("data-rendered-page", "2");
});
