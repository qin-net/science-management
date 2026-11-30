import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";

import { expect, test } from "@playwright/test";

test("S020 runs in the background, resumes viewing after reload, and supports cancel", async ({ page }) => {
  const control = process.env.E2E_CONTROL ?? "";
  expect((await page.request.get(`${control}/model?mode=analysis`)).ok()).toBeTruthy();
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Analysis tester");
  await page.getByLabel("邮箱").fill(`analysis-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Analysis fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Analysis fixture" }).first().click();
  await page.getByTestId("upload-input").setInputFiles(path.join(process.env.E2E_FIXTURES ?? "", "multipage.pdf"));
  await expect(page.getByTestId("paper-row").getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  const panel = page.getByRole("region", { name: "项目文献分析" });
  const detail = panel.getByTestId("analysis-detail");
  await panel.getByLabel("研究问题").fill("marker text");
  await panel.getByRole("button", { name: "开始后台分析" }).click();
  await expect(detail).toBeVisible();
  await page.reload();
  await expect(detail.getByRole("status")).toContainText("已结束 · 已预留 2 / 2 轮");
  const downloaded = page.waitForEvent("download");
  await panel.getByRole("link", { name: "下载分析报告（版本 1）" }).click();
  const file = await (await downloaded).path();
  expect(await readFile(file!, "utf8")).toContain("A finding from the uploaded paper. [1]");
  await expect(detail.getByRole("link", { name: /在阅读器定位/ })).toHaveAttribute("href", /\?block=/);

  expect((await page.request.get(`${control}/model?mode=analysis_slow`)).ok()).toBeTruthy();
  await panel.getByLabel("研究问题").fill("marker text again");
  await panel.getByRole("button", { name: "开始后台分析" }).click();
  await panel.getByRole("button", { name: "取消分析" }).click();
  await expect(detail.getByRole("status")).toContainText("已取消");
  await expect(panel.getByRole("link", { name: /下载分析报告/ })).toHaveCount(0);
});
