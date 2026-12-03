// Notebook, runner-unavailable state, versions and GPU capacity (specs/lab-notebook-runner.md).
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

async function signUp(page: Page): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Notebook tester");
  await page.getByLabel("邮箱").fill(`notebook-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
}

async function createProject(page: Page, name: string): Promise<void> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
}

test("N8: notebook cells, runner unavailable, version history and GPU allocation", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page, "Notebook lab");

  const panel = page.getByRole("region", { name: "Notebook 与运行环境" });
  await expect(panel.getByTestId("notebook-empty")).toBeVisible();

  const create = panel.getByTestId("notebook-create-form");
  await create.getByLabel("Notebook 名称").fill("E2E Notebook");
  await create.getByLabel("初始代码").fill("print('hello')");
  await create.getByRole("button", { name: "创建 Notebook" }).click();

  await expect(panel.getByTestId("notebook-current")).toBeVisible();
  await expect(panel.getByTestId("notebook-cell-content-0")).toHaveValue("print('hello')");
  await panel.getByTestId("notebook-run-0").click();

  const execution = panel.getByTestId("notebook-execution-status");
  await expect(execution).toHaveAttribute("data-status", "unavailable");
  await expect(panel.getByTestId("notebook-execution-message")).toContainText(
    "未配置 Notebook Runner",
  );
  await expect(execution).toContainText("代码没有被执行");

  await panel.getByTestId("notebook-cell-content-0").fill("print('v2')");
  await panel.getByTestId("notebook-save").click();
  await expect(panel.getByTestId("notebook-view-version-1")).toBeVisible();
  await expect(panel.getByTestId("notebook-view-version-2")).toBeVisible();

  await panel.getByTestId("notebook-view-version-1").click();
  const snapshot = panel.getByTestId("notebook-version-snapshot");
  await expect(snapshot).toContainText("print('hello')");
  await snapshot.getByRole("button", { name: "返回当前版本" }).click();

  await page.reload();
  await expect(panel.getByTestId("notebook-cell-content-0")).toHaveValue("print('v2')");
  await expect(panel.getByTestId("notebook-view-version-2")).toBeVisible();

  const gpu = panel.getByTestId("gpu-panel");
  await expect(gpu.getByTestId("gpu-empty")).toBeVisible();
  const resourceForm = gpu.getByTestId("gpu-resource-form");
  await resourceForm.getByLabel("资源名称").fill("E2E A100");
  await resourceForm.getByLabel("GPU 型号").fill("A100 80GB");
  await resourceForm.getByLabel("显存（GiB）").fill("80");
  await resourceForm.getByLabel("总卡数").fill("1");
  await resourceForm.getByRole("button", { name: "登记 GPU 资源" }).click();
  await expect(gpu.getByTestId("gpu-resource")).toContainText("E2E A100");
  await expect(gpu.getByTestId("gpu-capacity")).toContainText("可用 1 张");

  const allocationForm = gpu.getByTestId("gpu-allocation-form");
  await expect(allocationForm.getByLabel("选择资源")).not.toHaveValue("");
  await allocationForm.getByLabel("申请卡数").fill("1");
  await allocationForm.getByLabel("时长（分钟）").fill("60");
  await allocationForm.getByLabel("用途").fill("E2E training");
  await allocationForm.getByRole("button", { name: "申请 GPU" }).click();
  await expect(gpu.getByTestId("gpu-allocation").first()).toContainText("已分配");
  await expect(gpu.getByTestId("gpu-allocation").first()).toContainText("E2E training");
  await expect(gpu.getByTestId("gpu-capacity")).toContainText("可用 0 张");

  await allocationForm.getByLabel("用途").fill("E2E queued");
  await allocationForm.getByRole("button", { name: "申请 GPU" }).click();
  await expect(gpu.getByTestId("gpu-allocation")).toHaveCount(2);
  await expect(
    gpu.getByTestId("gpu-allocation").filter({ hasText: "排队中" }),
  ).toBeVisible();
  await expect(gpu.getByTestId("gpu-capacity")).toContainText("排队 1 个");
});
