import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, test } from "@playwright/test";

test("MATRIX-02 manages custom dimensions and persists their cells", async ({ page }) => {
  const projectName = `Matrix custom ${randomUUID()}`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Matrix custom tester");
  await page.getByLabel("邮箱").fill(`matrix-custom-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill(projectName);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: projectName }).first().click();
  await page.getByTestId("upload-input").setInputFiles(path.join(process.env.E2E_FIXTURES ?? "", "multipage.pdf"));
  await expect(page.getByTestId("paper-row").getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");

  const matrix = page.getByRole("region", { name: "文献矩阵" });
  await matrix.getByRole("button", { name: "刷新矩阵" }).click();

  await matrix.getByTestId("matrix-custom-name").fill("Novelty");
  await matrix.getByTestId("matrix-custom-add").click();
  await expect(matrix.getByTestId("matrix-custom-column").filter({ hasText: "Novelty" })).toBeVisible();
  await matrix.getByTestId("matrix-custom-name").fill("Impact");
  await matrix.getByTestId("matrix-custom-add").click();
  await expect(matrix.getByTestId("matrix-custom-column")).toHaveCount(2);

  const impact = matrix.getByTestId("matrix-dimension-row").filter({ hasText: "Impact" });
  await impact.getByTestId("matrix-dimension-up").click();
  await expect(matrix.getByTestId("matrix-custom-column").first()).toHaveText("Impact");

  await matrix.getByRole("button", { name: "编辑Novelty" }).click();
  await matrix.getByLabel("对照内容").fill("Novelty compared the baselines.");
  await matrix.getByRole("button", { name: "保存矩阵内容" }).click();
  await expect(matrix.getByText("Novelty compared the baselines.")).toBeVisible();

  await page.reload();
  const reloaded = page.getByRole("region", { name: "文献矩阵" });
  await expect(reloaded.getByText("Novelty compared the baselines.")).toBeVisible();
  await expect(reloaded.getByTestId("matrix-custom-column").first()).toHaveText("Impact");
  await expect(reloaded.getByTestId("matrix-custom-column").filter({ hasText: "Novelty" })).toBeVisible();

  page.on("dialog", (dialog) => void dialog.accept());
  const impactRow = reloaded.getByTestId("matrix-dimension-row").filter({ hasText: "Impact" });
  await impactRow.getByTestId("matrix-dimension-delete").click();
  await expect(reloaded.getByTestId("matrix-custom-column").filter({ hasText: "Impact" })).toHaveCount(0);
  await expect(reloaded.getByText("Novelty compared the baselines.")).toBeVisible();
});
