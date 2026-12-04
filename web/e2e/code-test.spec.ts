// AUDIT-06 / code.test: version-bound test command, runner-unavailable state and caveat.
import { randomUUID } from "node:crypto";

import { expect, type Locator, type Page, test } from "@playwright/test";

async function signUpAndOpenProject(page: Page): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Code test runner");
  await page.getByLabel("邮箱").fill(`code-test-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  const name = "Code test fixture";
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
}

async function usePlainEditor(workspace: Locator): Promise<void> {
  const plain = workspace.getByRole("button", { name: "使用纯文本编辑器" });
  await plain.waitFor({ state: "visible", timeout: 5_000 }).catch(() => undefined);
  if (await plain.isVisible()) {
    await plain.click();
  }
}

test("AUDIT-06: run the selected test command and show runner-unavailable state", async ({
  page,
}) => {
  await signUpAndOpenProject(page);

  const workspace = page.getByRole("region", { name: "代码工作区" });
  await expect(workspace).toBeVisible();
  await workspace.getByRole("button", { name: "新建文件" }).click();
  await workspace.getByLabel("新文件路径").fill("tests/test_calc.py");
  await workspace.getByRole("button", { name: "创建文件" }).click();
  await expect(workspace.getByRole("heading", { name: "tests/test_calc.py" })).toBeVisible();

  await usePlainEditor(workspace);
  const editor = workspace.getByRole("textbox", { name: "文件内容" });
  await editor.fill("def test_add():\n    assert 1 + 1 == 2\n");
  await workspace.getByLabel("版本说明").fill("add a pytest test");
  await workspace.getByRole("button", { name: "保存新版本" }).click();
  await expect(workspace.getByText(/v2 · python/)).toBeVisible();

  const panel = workspace.getByRole("region", { name: "代码测试" });
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("code-test-caveat")).toContainText(
    "不代表科研指标复现",
  );
  await expect(panel.getByLabel("代码提交（被测版本）")).not.toHaveValue("");
  await expect(panel.getByLabel("测试命令")).toHaveValue("pytest");
  await expect(panel.getByLabel("超时（秒）")).toHaveValue("120");

  // No CODE_TEST_RUNNER_URL in the e2e environment: an explicit unavailable state,
  // never a fabricated success, count or log.
  await panel.getByRole("button", { name: "运行测试" }).click();
  const status = panel.getByTestId("code-test-status");
  await expect(status).toHaveAttribute("data-status", "unavailable");
  await expect(panel.getByTestId("code-test-message")).toContainText("测试没有执行");
  await expect(panel.getByTestId("code-test-counts")).toContainText("计数未知");
  await expect(panel.getByTestId("code-test-result")).toContainText("没有日志");
  await expect(panel.getByTestId("code-test-run")).toHaveCount(1);
  await expect(panel.getByTestId("code-test-run")).toContainText("未配置");
});
