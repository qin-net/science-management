import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";

import { expect, test } from "@playwright/test";

test("S025 previews real project activity and opens and downloads an immutable report version", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Weekly report tester");
  await page.getByLabel("邮箱").fill(`weekly-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Weekly report fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Weekly report fixture" }).first().click();
  await page.waitForURL(/\/projects\/[0-9a-f-]+$/);
  const project = new URL(page.url()).pathname;
  const report = page.getByRole("region", { name: "项目周报" });
  const created = await page.request.post(`/api/v1${project}/tasks`, { data: { title: "Run control experiment" } });
  expect(created.status()).toBe(201);
  await report.getByRole("button", { name: "加载周报范围" }).click();
  await report.getByRole("button", { name: "预览实时事件" }).click();
  const preview = report.getByRole("region", { name: "实时事件预览" });
  await expect(preview.getByText("创建任务：1")).toBeVisible();
  await report.getByRole("button", { name: "新建周报" }).click();
  await report.getByRole("textbox", { name: "结果", exact: true }).fill("已完成基线验证" + "长段落".repeat(275) + "末尾内容保留");
  await report.getByRole("button", { name: "保存周报新版本" }).click();
  await expect(report.getByRole("heading", { name: "周报第 1 版" })).toBeVisible();
  await report.getByRole("button", { name: "编辑当前周报" }).click();
  await report.getByRole("textbox", { name: "结果", exact: true }).fill("Baseline replicated");
  await report.getByRole("button", { name: "保存周报新版本" }).click();
  await expect(report.getByRole("heading", { name: "周报第 2 版" })).toBeVisible();
  await page.reload();
  await report.getByRole("button", { name: "加载周报范围" }).click();
  await expect(report.getByText("Baseline replicated")).toBeVisible();
  await report.getByRole("spinbutton", { name: "历史版号" }).fill("1");
  await report.getByRole("button", { name: "打开历史周报" }).click();
  await expect(report.getByText(/已完成基线验证/)).toBeVisible();
  await expect(report.getByRole("button", { name: "编辑当前周报" })).toHaveCount(0);
  const downloaded = page.waitForEvent("download");
  await report.getByRole("link", { name: "下载周报第 1 版" }).click();
  const file = await (await downloaded).path();
  const text = await readFile(file!, "utf8");
  expect(text).toContain("已完成基线验证");
  expect(text).toContain("创建任务");
  expect(text).not.toContain("Baseline replicated");

  const theme = report.getByLabel("组会 PPTX 风格（仅独立导出）");
  await expect(theme).toHaveValue("minimal-academic");
  await expect(theme.locator("option")).toHaveText([
    "极简学术风", "深色科技风", "Nature 风格", "IEEE 学术风", "现代商务风",
  ]);
  const presentation = page.waitForEvent("download");
  await report.getByRole("button", { name: "导出组会 PPTX" }).click();
  const pptx = await presentation;
  expect(pptx.suggestedFilename()).toMatch(/-v1\.pptx$/);
  execFileSync(process.env.E2E_PYTHON ?? "python3", [
    path.resolve(process.cwd(), "../scripts/check_meeting_pptx.py"),
    (await pptx.path())!,
  ]);
  for (const id of ["dark-tech", "nature", "ieee", "modern-business"]) {
    await theme.selectOption(id);
    const exporting = page.waitForEvent("download");
    await report.getByRole("button", { name: "导出组会 PPTX" }).click();
    const themed = await exporting;
    expect(themed.suggestedFilename()).toMatch(new RegExp(`-v1-${id}\\.pptx$`));
    execFileSync(process.env.E2E_PYTHON ?? "python3", [
      path.resolve(process.cwd(), "../scripts/check_meeting_pptx.py"),
      (await themed.path())!, "--theme", id,
    ]);
  }
  const savedHref = await report.getByRole("link", { name: "下载周报第 1 版" }).getAttribute("href");
  if (!savedHref) throw new Error("missing historical download link");
  const savedUrl = new URL(savedHref, page.url());
  savedUrl.pathname = savedUrl.pathname.replace(/\/file$/, "");
  const saved = await (await page.request.get(savedUrl.toString())).json();
  async function checkBundle(partial: boolean) {
    const wait = page.waitForEvent("download");
    await report.getByRole("button", { name: "下载成果包 ZIP" }).click();
    const archive = await wait;
    expect(archive.suggestedFilename()).toMatch(partial ? /-v1-partial\.zip$/ : /-v1\.zip$/);
    execFileSync(process.env.E2E_PYTHON ?? "python3", [
      path.resolve(process.cwd(), "../scripts/check_delivery_bundle.py"),
      (await archive.path())!, project.split("/").at(-1)!, saved.id, partial ? "partial" : "complete",
    ]);
  }
  await checkBundle(false);
  await report.getByRole("button", { name: "归档完整成果包" }).click();
  const archived = page.waitForEvent("download");
  await report.getByRole("link", { name: "下载已归档成果包" }).click();
  const fileFromServer = await archived;
  expect(fileFromServer.suggestedFilename()).toMatch(/-v1\.zip$/);
  execFileSync(process.env.E2E_PYTHON ?? "python3", [
    path.resolve(process.cwd(), "../scripts/check_delivery_bundle.py"),
    (await fileFromServer.path())!, project.split("/").at(-1)!, saved.id, "complete",
  ]);
  const materials = page.getByRole("region", { name: "项目资料" });
  await materials.getByRole("button", { name: "刷新项目资料" }).click();
  const deliveries = materials.getByRole("region", { name: "归档成果索引" });
  await expect(deliveries.getByRole("heading")).toHaveText("归档成果 · 1");
  const fromIndex = page.waitForEvent("download");
  await deliveries.getByRole("link", { name: /下载成果包.*第 1 版/ }).click();
  const indexedFile = await fromIndex;
  expect(indexedFile.suggestedFilename()).toBe(fileFromServer.suggestedFilename());
  expect(await readFile((await indexedFile.path())!)).toEqual(await readFile((await fileFromServer.path())!));

  const scheduleTasks: { id: string; version: number }[] = [];
  for (const data of [
    { title: "Calibration across window", start_date: "1970-01-01", due_date: saved.period.end },
    { title: "Deadline only control", due_date: saved.period.end },
    { title: "Outside validation", start_date: "1970-01-01" },
  ]) {
    const result = await page.request.post(`/api/v1${project}/tasks`, { data });
    expect(result.status()).toBe(201);
    scheduleTasks.push(await result.json());
  }
  const scheduleOption = report.getByRole("checkbox", { name: "在组会 PPTX 和成果包中附带任务排期" });
  await scheduleOption.check();
  await theme.selectOption("dark-tech");
  const scheduledPresentation = page.waitForEvent("download");
  await report.getByRole("button", { name: "导出组会 PPTX" }).click();
  const scheduledPptx = await scheduledPresentation;
  expect(scheduledPptx.suggestedFilename()).toMatch(/-v1-dark-tech-schedule\.pptx$/);
  execFileSync(process.env.E2E_PYTHON ?? "python3", [
    path.resolve(process.cwd(), "../scripts/check_meeting_pptx.py"),
    (await scheduledPptx.path())!, "--schedule", "--theme", "dark-tech",
  ]);
  const repeatedArchive = page.waitForEvent("download");
  await report.getByRole("link", { name: "下载已归档成果包" }).click();
  const repeated = await repeatedArchive;
  expect(await readFile((await repeated.path())!)).toEqual(await readFile((await fileFromServer.path())!));

  await report.getByRole("button", { name: "返回当前版" }).click();
  await expect(report.getByRole("heading", { name: "周报第 2 版" })).toBeVisible();
  await expect(theme).toHaveValue("minimal-academic");
  await theme.selectOption("ieee");
  await scheduleOption.check();
  const liveBundle = page.waitForEvent("download");
  await report.getByRole("button", { name: "下载成果包 ZIP" }).click();
  expect((await (await liveBundle).path())!).toBeTruthy();
  await report.getByRole("button", { name: "归档完整成果包" }).click();
  const archivedSchedule = page.waitForEvent("download");
  await report.getByRole("link", { name: "下载已归档成果包" }).click();
  const frozen = await archivedSchedule;
  expect(frozen.suggestedFilename()).toMatch(/-v2\.zip$/);
  const latestUrl = new URL(savedUrl);
  latestUrl.searchParams.set("version", "2");
  const latestReport = await (await page.request.get(latestUrl.toString())).json();
  execFileSync(process.env.E2E_PYTHON ?? "python3", [
    path.resolve(process.cwd(), "../scripts/check_delivery_bundle.py"),
    (await frozen.path())!, project.split("/").at(-1)!, latestReport.id, "schedule-archived",
  ]);

  const [task] = scheduleTasks;
  const changed = await page.request.patch(`/api/v1${project}/tasks/${task.id}`, {
    data: { expected_version: task.version, title: "Rescheduled after archive" },
  });
  expect(changed.status()).toBe(200);
  const afterTaskEdit = page.waitForEvent("download");
  await report.getByRole("link", { name: "下载已归档成果包" }).click();
  expect(await readFile((await (await afterTaskEdit).path())!)).toEqual(await readFile((await frozen.path())!));

  await report.getByRole("spinbutton", { name: "历史版号" }).fill("1");
  await report.getByRole("button", { name: "打开历史周报" }).click();
  await expect(report.getByRole("heading", { name: "周报第 1 版" })).toBeVisible();
  await scheduleOption.check();
  await page.route("**/tasks?limit=200", (route) => route.fulfill({ status: 503 }));
  await report.getByRole("button", { name: "导出组会 PPTX" }).click();
  await expect(report.getByRole("alert")).toContainText("无法读取项目任务");
  await scheduleOption.uncheck();

  await page.route("**/weekly-report/file?*version=1", (route) => route.fulfill({ status: 503 }));
  await checkBundle(true);
  await expect(report.getByRole("alert")).toContainText("已下载不完整的成果包");

  // The export must not fall back to the report already displayed after an authorization error.
  await page.route("**/weekly-report?*version=1", (route) => route.fulfill({ status: 404 }));
  await report.getByRole("button", { name: "导出组会 PPTX" }).click();
  await expect(report.getByRole("alert")).toContainText("已不可用");
  await report.getByRole("button", { name: "下载成果包 ZIP" }).click();
  await expect(report.getByRole("alert")).toContainText("已不可用");
});
