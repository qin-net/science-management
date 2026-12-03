// Research direction and opportunity report (specs/047, D9), against the local fake model.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const CONTROL = process.env.E2E_CONTROL ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function control(page: Page, route: string) {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
}

async function openProject(page: Page, name: string) {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Lab E2E User");
  await page.getByLabel("邮箱").fill(`lab-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return new URL(page.url()).pathname.split("/").pop() ?? "";
}

test("D9: the seeded project shows directions, real paper links and visible rubric inputs", async ({
  page,
}) => {
  await control(page, "/model?mode=lab");
  const projectId = await openProject(page, "Lab opportunity");
  await page.getByTestId("upload-input").setInputFiles([
    fixture("multipage.pdf"),
    fixture("outline.pdf"),
    fixture("hostile.pdf"),
  ]);
  await expect(
    page.getByTestId("paper-row").locator('[data-status="succeeded"]'),
  ).toHaveCount(3);

  const papers = await (
    await page.request.get(`/api/v1/projects/${projectId}/papers?limit=200`)
  ).json();
  const ids: string[] = papers.items.map((paper: { id: string }) => paper.id);
  for (const [index, id] of ids.entries()) {
    const patched = await page.request.patch(
      `/api/v1/projects/${projectId}/papers/${id}`,
      { data: { year: 2019 + index } },
    );
    expect(patched.ok()).toBeTruthy();
  }

  const panel = page.getByTestId("lab-panel");
  await panel.getByRole("button", { name: "刷新语料" }).click();
  await expect(panel.getByTestId("lab-readiness")).toContainText("已解析 3 篇");
  await panel.getByTestId("lab-generate").click();

  const report = panel.getByTestId("lab-report");
  await expect(report).toBeVisible();
  await expect(report.getByTestId("lab-direction")).toHaveCount(1);
  const representative = report.getByTestId("lab-representative-paper").first();
  await expect(representative).toBeVisible();
  const href = await representative.getAttribute("href");
  expect(href).toMatch(new RegExp(`/projects/${projectId}/papers/`));
  expect(ids).toContain(href?.split("/").pop());

  const question = report.getByTestId("lab-question").first();
  await expect(question).toContainText("创新性");
  await expect(question).toContainText("可行性");
  await expect(question.getByTestId("lab-rubric")).toHaveCount(2);
  await expect(question).toContainText("空白证据论文");
  await expect(report).toContainText("技术演进");

  const downloadEvent = page.waitForEvent("download");
  await report.getByTestId("lab-export").click();
  const download = await downloadEvent;
  expect(download.suggestedFilename()).toBe("research-opportunity-report.md");
});

test("D9: a small project shows the empty state without a model call, and a failure can retry", async ({
  page,
}) => {
  await control(page, "/model?mode=lab");
  await openProject(page, "Lab empty");
  const panel = page.getByTestId("lab-panel");
  await expect(panel.getByTestId("lab-empty")).toContainText("至少需要 3 篇已解析文献");
  await expect(panel.getByTestId("lab-generate")).toHaveCount(0);

  await page.getByTestId("upload-input").setInputFiles([
    fixture("multipage.pdf"),
    fixture("outline.pdf"),
    fixture("hostile.pdf"),
  ]);
  await expect(
    page.getByTestId("paper-row").locator('[data-status="succeeded"]'),
  ).toHaveCount(3);
  await panel.getByRole("button", { name: "刷新语料" }).click();
  await expect(panel.getByTestId("lab-readiness")).toContainText("已解析 3 篇");
  await expect(panel.getByTestId("lab-empty")).toHaveCount(0);

  await control(page, "/model?mode=down");
  await panel.getByTestId("lab-generate").click();
  await expect(panel.getByRole("alert")).toContainText("模型服务暂时不可用");
  await expect(panel.getByTestId("lab-report")).toHaveCount(0);

  await control(page, "/model?mode=lab");
  await panel.getByRole("button", { name: "重试" }).click();
  await expect(panel.getByTestId("lab-report")).toBeVisible();
  await expect(panel.getByTestId("lab-representative-paper").first()).toBeVisible();
});
