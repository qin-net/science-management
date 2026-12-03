import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import path from "node:path";
import { expect, test } from "@playwright/test";

test("MEET-05 exports real versioned milestones and directed task edges as editable objects", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Diagram deck tester");
  await page.getByLabel("邮箱").fill(`meeting-diagrams-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Project diagrams fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Project diagrams fixture" }).first().click();
  await page.waitForURL(/\/projects\/[0-9a-f-]+$/);
  const project = new URL(page.url()).pathname;
  const report = page.getByRole("region", { name: "项目周报" });
  const reportButton = report.getByRole("button", { name: "导出组会 PPTX" });
  const check = path.resolve(process.cwd(), "../scripts/check_meeting_project_diagrams.py");

  await report.getByRole("button", { name: "加载周报范围" }).click();
  await report.getByRole("button", { name: "新建周报" }).click();
  await report.getByRole("textbox", { name: "结果", exact: true }).fill("Original saved report");
  await report.getByRole("button", { name: "保存周报新版本" }).click();
  const href = await report.getByRole("link", { name: "下载周报第 1 版" }).getAttribute("href");
  if (!href) throw new Error("Missing saved report link");
  const savedUrl = new URL(href, page.url());
  savedUrl.pathname = savedUrl.pathname.replace(/\/file$/, "");
  const saved = await (await page.request.get(savedUrl.toString())).json();
  await report.getByLabel("附带里程碑路线图和任务依赖图（仅独立 PPTX）").check();
  const emptyDownload = page.waitForEvent("download");
  await reportButton.click();
  execFileSync(process.env.E2E_PYTHON ?? "python3", [check, (await (await emptyDownload).path())!, "--empty"]);

  const milestoneUrl = `/api/v1${project}/milestones`;
  async function milestone(title: string, due_date: string | null = null) {
    const response = await page.request.post(milestoneUrl, { data: { title, due_date, criteria: "Review measured output" } });
    expect(response.status()).toBe(201);
    return response.json();
  }
  const late = await milestone("Publication gate", "2028-08-31");
  const early = await milestone("Pilot accepted", "2028-02-12");
  const undated = await milestone("Exploration milestone");
  const archived = await milestone("Hidden milestone", "2028-01-01");
  const accepted = await page.request.post(`${milestoneUrl}/${early.id}/transition`, {
    data: { expected_version: 1, action: "accept", verification: "Confirmed on baseline" },
  });
  expect(accepted.ok()).toBeTruthy();
  const archivedResult = await page.request.post(`${milestoneUrl}/${archived.id}/transition`, {
    data: { expected_version: 1, action: "archive" },
  });
  expect(archivedResult.ok()).toBeTruthy();
  const taskUrl = `/api/v1${project}/tasks`;
  async function task(title: string, dependency_ids: string[] = []) {
    const response = await page.request.post(taskUrl, { data: { title, dependency_ids } });
    expect(response.status()).toBe(201);
    return response.json();
  }
  const prerequisite = await task("Collect raw data");
  const successor = await task("Report pilot results", [prerequisite.id]);
  const done = await page.request.patch(`${taskUrl}/${prerequisite.id}`, {
    data: { expected_version: 1, status: "done" },
  });
  expect(done.ok()).toBeTruthy();

  const milestoneRoute = `**${milestoneUrl}?included=active&limit=100`;
  await page.route(milestoneRoute, (route) => route.fulfill({ status: 503, body: "not available" }));
  await reportButton.click();
  await expect(report.getByRole("alert")).toContainText("无法读取项目里程碑");
  await page.unroute(milestoneRoute);

  await report.getByLabel("在组会 PPTX 和成果包中附带任务排期").check();
  await report.getByLabel("组会 PPTX 风格（仅独立导出）").selectOption("nature");
  const ready = page.waitForEvent("download");
  await reportButton.click();
  const file = await ready;
  expect(file.suggestedFilename()).toMatch(/-v1-nature-schedule-diagrams\.pptx$/);
  execFileSync(process.env.E2E_PYTHON ?? "python3", [
    check, (await file.path())!, project.split("/").at(-1)!, saved.id, early.id,
    late.id, undated.id, prerequisite.id, successor.id,
  ]);
});
