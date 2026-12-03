import { execFileSync } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import path from "node:path";
import { expect, test } from "@playwright/test";

test("MEET-04 exports editable measured values and uneven Loss coordinates from saved runs", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Experiment deck tester");
  await page.getByLabel("邮箱").fill(`meeting-metrics-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Measured charts fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Measured charts fixture" }).first().click();
  await page.waitForURL(/\/projects\/[0-9a-f-]+$/);
  const project = new URL(page.url()).pathname;
  const report = page.getByRole("region", { name: "项目周报" });
  const runUrl = `/api/v1${project}/experiment-runs`;
  const version = await page.request.post(`/api/v1${project}/experiment-input-versions`, {
    data: { kind: "dataset", name: "Frozen benchmark", version: "r3", sha256: "d".repeat(64) },
  });
  expect(version.status()).toBe(201);
  const dataset = await version.json();

  async function addRun(title: string, commit: string, metrics: { name: string; unit: string; value: number }[]) {
    const response = await page.request.post(runUrl, {
      data: {
        title, commit: commit.repeat(40), dataset_input_id: dataset.id,
        environment: "private plain environment", seed: 11, outcome: "completed", result: "Measured", metrics,
      },
    });
    expect(response.status()).toBe(201);
    return response.json();
  }
  const baseline = await addRun("Frozen baseline", "a", [
    { name: "Accuracy", unit: "%", value: 82.5 }, { name: "Latency", unit: "ms", value: 15 },
  ]);
  const candidate = await addRun("Frozen candidate", "b", [
    { name: "Accuracy", unit: "%", value: 89.75 }, { name: "Latency", unit: "s", value: 1 },
  ]);
  const incompatible = await addRun("No common metric", "c", [{ name: "Recall", unit: "%", value: 88 }]);
  const points = [{ step: 0, value: 0.92 }, { step: 3, value: 0.61 }, { step: 11, value: 0 }];

  async function attach(filename: string, values: typeof points) {
    const bytes = Buffer.from(JSON.stringify({ schema_version: 1, metric: "loss", unit: "nats", step_unit: "step", points: values }));
    const response = await page.request.post(`${runUrl}/${candidate.id}/artifacts`, {
      params: { filename }, headers: { "Content-Type": "application/octet-stream" }, data: bytes,
    });
    expect(response.status()).toBe(201);
    const artifact = await response.json();
    expect(artifact.sha256).toBe(createHash("sha256").update(bytes).digest("hex"));
    return artifact;
  }
  const loss = await attach("measured.loss.json", points);
  const invalid = await attach("duplicate.loss.json", [points[0], points[0]]);

  await report.getByRole("button", { name: "加载周报范围" }).click();
  await report.getByRole("button", { name: "新建周报" }).click();
  await report.getByRole("textbox", { name: "结果", exact: true }).fill("Captured experimental results");
  await report.getByRole("button", { name: "保存周报新版本" }).click();
  const reportHref = await report.getByRole("link", { name: "下载周报第 1 版" }).getAttribute("href");
  if (!reportHref) throw new Error("Missing saved report link");
  const savedUrl = new URL(reportHref, page.url());
  savedUrl.pathname = savedUrl.pathname.replace(/\/file$/, "");
  const saved = await (await page.request.get(savedUrl.toString())).json();
  await report.getByLabel("附带实验图表（仅独立 PPTX）").check();
  const controls = report.getByRole("group", { name: "实验图表数据" });
  const downloadButton = report.getByRole("button", { name: "导出组会 PPTX" });
  const baselinePicker = controls.getByLabel("基线实验");
  const lossPicker = controls.getByRole("combobox", { name: "Loss 附件", exact: true });

  await downloadButton.click();
  await expect(report.getByRole("alert")).toContainText("请选择已完成的对比实验");
  await controls.getByLabel("对比实验").selectOption(candidate.id);
  await baselinePicker.selectOption(incompatible.id);
  await downloadButton.click();
  await expect(report.getByRole("alert")).toContainText("没有同名同单位的可比较指标");
  await baselinePicker.selectOption(baseline.id);
  await lossPicker.selectOption(invalid.id);
  await downloadButton.click();
  await expect(report.getByRole("alert")).toContainText("Loss 附件格式无效");

  await lossPicker.selectOption(loss.id);
  await report.getByLabel("组会 PPTX 风格（仅独立导出）").selectOption("dark-tech");
  const download = page.waitForEvent("download");
  await downloadButton.click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/-v1-dark-tech-experiments\.pptx$/);
  const check = path.resolve(process.cwd(), "../scripts/check_meeting_metric_charts.py");
  execFileSync(process.env.E2E_PYTHON ?? "python3", [
    check, (await file.path())!, project.split("/").at(-1)!, saved.id, baseline.id, candidate.id,
    dataset.id, loss.id, loss.sha256,
  ]);

  const bundleDownload = page.waitForEvent("download");
  await report.getByRole("button", { name: "下载成果包 ZIP" }).click();
  execFileSync(process.env.E2E_PYTHON ?? "python3", [check, (await (await bundleDownload).path())!, "--bundle"]);
});
