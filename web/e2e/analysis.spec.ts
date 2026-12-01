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
  await expect(detail.getByRole("status")).toContainText("已完成 · 已预留 2 / 2 轮");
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

test("S037 opts in with separate public keywords and separates leads from PDF evidence", async ({ page }) => {
  const control = process.env.E2E_CONTROL ?? "";
  expect((await page.request.get(`${control}/model?mode=analysis_external`)).ok()).toBeTruthy();
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Two-tool tester");
  await page.getByLabel("邮箱").fill(`analysis-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Two-tool fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Two-tool fixture" }).first().click();
  await page.getByTestId("upload-input").setInputFiles(path.join(process.env.E2E_FIXTURES ?? "", "multipage.pdf"));
  await expect(page.getByTestId("paper-row").getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  const panel = page.getByRole("region", { name: "项目文献分析" });
  const detail = panel.getByTestId("analysis-detail");
  await panel.getByLabel("研究问题").fill("private marker text");
  await expect(panel.getByLabel("可公开关键词")).toHaveCount(0);
  await panel.getByRole("checkbox", { name: "允许公开文献检索" }).check();
  await expect(panel.getByRole("button", { name: "开始后台分析" })).toBeDisabled();
  await panel.getByLabel("可公开关键词").fill(`public waves ${randomUUID()}`);
  await panel.getByRole("button", { name: "开始后台分析" }).click();
  await expect(detail.getByRole("status")).toContainText("已获取 Crossref 阅读线索");
  await expect(detail.getByRole("region", { name: "公开阅读线索" })).toContainText("DOI");
  await expect(detail.getByRole("list", { name: "报告出处" })).toBeVisible();
  await expect(detail.getByRole("link", { name: /下载分析报告/ })).toBeVisible();
});

test("S038 shows empty analysis guidance and recovers when history loading fails", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("History empty tester");
  await page.getByLabel("邮箱").fill(`analysis-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Empty history fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Empty history fixture" }).first().click();
  const panel = page.getByRole("region", { name: "项目文献分析" });
  await expect(panel.getByTestId("analysis-empty")).toContainText("还没有后台分析");
  const listRoute = /\/api\/v1\/projects\/[^/]+\/agent-executions\?automatic=true/;
  await page.route(listRoute, (route) =>
    route.fulfill({
      status: 500,
      contentType: "application/json",
      body: JSON.stringify({ error: { code: "backend_unreachable", message: "list down" } }),
    }),
  );
  await panel.getByRole("button", { name: "刷新分析历史" }).click();
  const alert = panel.getByRole("alert");
  await expect(alert).toContainText("无法连接后端服务");
  await page.unroute(listRoute);
  await alert.getByRole("button", { name: "重试" }).click();
  await expect(panel.getByTestId("analysis-empty")).toContainText("还没有后台分析");
  await expect(panel.getByRole("alert")).toHaveCount(0);
});

test("S038 pages through older analyses without showing private questions", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("History paging tester");
  await page.getByLabel("邮箱").fill(`analysis-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Paged history fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Paged history fixture" }).first().click();
  await page.waitForURL(/\/projects\/[0-9a-f-]+$/);
  const project = new URL(page.url()).pathname;
  const panel = page.getByRole("region", { name: "项目文献分析" });
  await expect(panel.getByTestId("analysis-empty")).toBeVisible();
  for (let index = 0; index < 9; index += 1) {
    const created = await page.request.post(`/api/v1${project}/agent-executions/analysis`, {
      data: { question: `hidden question ${index}`, automatic: true },
    });
    expect(created.status()).toBe(201);
  }
  await page.reload();
  const select = panel.getByTestId("analysis-history");
  await expect(select.locator("option")).toHaveCount(8);
  await expect(panel.getByRole("button", { name: "上一页分析" })).toHaveCount(0);
  await expect(panel.getByRole("button", { name: "下一页分析" })).toBeVisible();
  await expect(panel.getByText(/hidden question/)).toHaveCount(0);
  await panel.getByRole("button", { name: "下一页分析" }).click();
  await expect(select.locator("option")).toHaveCount(1);
  await expect(panel.getByText("第 2 页")).toBeVisible();
  await expect(panel.getByRole("button", { name: "上一页分析" })).toBeVisible();
  await expect(panel.getByRole("button", { name: "下一页分析" })).toHaveCount(0);
  await panel.getByRole("button", { name: "上一页分析" }).click();
  await expect(select.locator("option")).toHaveCount(8);
  await expect(panel.getByText("第 1 页")).toBeVisible();
});
