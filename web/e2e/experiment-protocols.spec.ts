// LAB-04/05: versioned protocols, validation and fixed sample-array template checks.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

async function signUp(page: Page, name = "Protocol tester") {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill(name);
  await page.getByLabel("邮箱").fill(`protocol-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

async function createProject(page: Page, name: string): Promise<string> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return new URL(page.url()).pathname.split("/projects/")[1] ?? "";
}

async function fillProtocol(panel: ReturnType<Page["getByTestId"]>, hypothesis: string) {
  await panel.getByTestId("protocol-name").fill("主实验协议");
  await panel.getByTestId("protocol-objective").fill("比较两种训练方法在小样本下的泛化能力。");
  await panel.getByTestId("protocol-hypothesis").fill(hypothesis);
  await panel.getByTestId("protocol-independent").fill("训练方法");
  await panel.getByTestId("protocol-dependent").fill("准确率");
  await panel.getByTestId("protocol-controls").fill("基线方法 B");
  await panel.getByTestId("protocol-dataset-name").fill("Benchmark");
  await panel.getByTestId("protocol-split-protocol").fill("按类别分层随机划分，固定种子。");
  await panel.getByTestId("protocol-metric-name-0").fill("accuracy");
  await panel
    .getByTestId("protocol-metric-definition-0")
    .fill("预测正确的样本数除以样本总数。");
  await panel.getByTestId("protocol-statistical-method").fill("Welch t 检验，显著性水平 0.05。");
  await panel.getByTestId("protocol-seeds").fill("13, 42");
  await panel.getByTestId("protocol-compute").fill("1 块 GPU，预计 2 小时。");
  await panel.getByTestId("protocol-stopping").fill("验证损失连续 3 轮不下降");
  await panel.getByTestId("protocol-ablation-name-0").fill("w/o augmentation");
  await panel.getByTestId("protocol-ablation-change-0").fill("移除数据增强");
  await panel.getByTestId("protocol-ablation-effect-0").fill("准确率下降");
}

async function saveProtocol(panel: ReturnType<Page["getByTestId"]>) {
  await panel.getByTestId("protocol-save").click();
}

test("P1: save v1, edit into v2, show a Chinese validation error and run a template check", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page, "Protocol lab");
  const panel = page.getByRole("region", { name: "实验协议" });
  await expect(panel.getByTestId("protocol-empty")).toBeVisible();

  await fillProtocol(panel, "原始假设：方法 A 优于基线。");
  await saveProtocol(panel);
  await expect(panel.getByTestId("protocol-version")).toHaveCount(1);
  await expect(panel.getByTestId("protocol-version").first()).toContainText("第 1 版");
  await expect(panel.getByTestId("protocol-version").first()).toContainText("原始假设");
  await expect(panel.getByTestId("protocol-name")).toBeDisabled();

  await panel.getByTestId("protocol-hypothesis").fill("新的假设：方法 A 只在同分布数据上占优。");
  await saveProtocol(panel);
  await expect(panel.getByTestId("protocol-version")).toHaveCount(2);
  const versions = panel.getByTestId("protocol-version");
  await expect(versions.nth(0)).toContainText("第 2 版");
  await expect(versions.nth(0)).toContainText("新的假设");
  await expect(versions.nth(1)).toContainText("第 1 版");
  await expect(versions.nth(1)).toContainText("原始假设");

  await panel.getByTestId("protocol-test").fill("14");
  await saveProtocol(panel);
  await expect(panel.getByRole("alert")).toContainText("100%");
  await expect(panel.getByTestId("protocol-version")).toHaveCount(2);

  await panel.getByTestId("protocol-eval-template").selectOption("accuracy");
  await panel.getByTestId("protocol-eval-true").fill("1, 0, 1, 1");
  await panel.getByTestId("protocol-eval-pred").fill("1, 0, 0, 1");
  await panel.getByTestId("protocol-eval-run").click();
  const result = panel.getByTestId("protocol-eval-result");
  await expect(result).toContainText("模板版本 1.0.0");
  await expect(result).toContainText("准确率：0.75");
  await expect(result).toContainText("不是实验运行");
  await expect(result).toContainText("persisted=false");

  await panel.getByTestId("protocol-eval-true").fill("NaN, 1");
  await panel.getByTestId("protocol-eval-run").click();
  await expect(panel.getByTestId("protocol-eval-error")).toContainText("有限数值");
});

test("P2: an archived project keeps protocols readable but hides the write form", async ({
  page,
}) => {
  await signUp(page);
  const projectId = await createProject(page, "Archived protocol");
  const panel = page.getByRole("region", { name: "实验协议" });
  await fillProtocol(panel, "归档前保存。");
  await saveProtocol(panel);
  await expect(panel.getByTestId("protocol-version")).toHaveCount(1);

  const project = await (await page.request.get(`/api/v1/projects/${projectId}`)).json();
  const archived = await page.request.patch(`/api/v1/projects/${projectId}`, {
    data: { status: "archived", expected_version: project.version },
  });
  expect(archived.ok()).toBeTruthy();

  await page.reload();
  await panel.getByRole("button", { name: "主实验协议" }).click();
  await expect(panel.getByTestId("protocol-version")).toHaveCount(1);
  await expect(panel.getByTestId("protocol-readonly")).toBeVisible();
  await expect(panel.getByTestId("protocol-save")).toHaveCount(0);
});

test("P3: a viewer can read the protocol and run the template check but cannot write", async ({
  page,
  browser,
}) => {
  await signUp(page, "Protocol owner");
  const projectId = await createProject(page, "Shared protocol");
  const panel = page.getByRole("region", { name: "实验协议" });
  await fillProtocol(panel, "所有者保存的假设。");
  await saveProtocol(panel);
  await expect(panel.getByTestId("protocol-version")).toHaveCount(1);

  const viewerContext = await browser.newContext();
  const viewerPage = await viewerContext.newPage();
  const email = `protocol-viewer-${randomUUID()}@example.com`;
  await viewerPage.goto("/login");
  await viewerPage.getByRole("button", { name: "没有账号？去注册" }).click();
  await viewerPage.getByLabel("显示名称").fill("Protocol viewer");
  await viewerPage.getByLabel("邮箱").fill(email);
  await viewerPage.getByLabel(/密码/).fill("correct horse battery");
  await viewerPage.getByRole("button", { name: "注册", exact: true }).click();
  await expect(viewerPage.getByRole("heading", { name: "新建研究项目" })).toBeVisible();

  const workspaces = await (await page.request.get("/api/v1/workspaces")).json();
  const added = await page.request.post(
    `/api/v1/workspaces/${workspaces[0].id}/members`,
    { data: { email, role: "viewer" } },
  );
  expect(added.ok()).toBeTruthy();

  try {
    await viewerPage.goto(`/projects/${projectId}`);
    const viewerPanel = viewerPage.getByRole("region", { name: "实验协议" });
    await viewerPanel.getByRole("button", { name: "主实验协议" }).click();
    await expect(viewerPanel.getByTestId("protocol-version")).toHaveCount(1);
    await expect(viewerPanel.getByTestId("protocol-readonly")).toBeVisible();
    await expect(viewerPanel.getByTestId("protocol-save")).toHaveCount(0);
    await viewerPanel.getByTestId("protocol-eval-true").fill("1, 0, 1, 1");
    await viewerPanel.getByTestId("protocol-eval-pred").fill("1, 0, 0, 1");
    await viewerPanel.getByTestId("protocol-eval-run").click();
    await expect(viewerPanel.getByTestId("protocol-eval-result")).toContainText("0.75");
  } finally {
    await viewerContext.close();
  }
});
