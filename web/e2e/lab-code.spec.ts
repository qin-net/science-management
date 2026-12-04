// LAB-06/07/10: code workspace editing, immutable versions, AI grounding and Git patch export.
import { randomUUID } from "node:crypto";

import { expect, type Locator, type Page, test } from "@playwright/test";

const CONTROL = process.env.E2E_CONTROL ?? "";

async function control(page: Page, route: string): Promise<void> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
}

async function signUpAndOpenProject(page: Page): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Code workspace tester");
  await page.getByLabel("邮箱").fill(`code-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  const name = "Code workspace fixture";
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

test("LAB-06/07/10: edit, diff, restore, grounded AI and patch export", async ({ page }) => {
  await control(page, "/model?mode=lab_code");
  await signUpAndOpenProject(page);

  const workspace = page.getByRole("region", { name: "代码工作区" });
  await expect(workspace).toBeVisible();
  await workspace.getByRole("button", { name: "新建文件" }).click();
  await workspace.getByLabel("新文件路径").fill("src/main.py");
  await workspace.getByRole("button", { name: "创建文件" }).click();
  await expect(workspace.getByRole("heading", { name: "src/main.py" })).toBeVisible();

  await usePlainEditor(workspace);
  const editor = workspace.getByRole("textbox", { name: "文件内容" });
  await expect(editor).toBeVisible();
  await editor.fill("value = 1\nprint(value)\n");
  await workspace.getByLabel("版本说明").fill("first edit");
  await workspace.getByRole("button", { name: "保存新版本" }).click();
  await expect(workspace.getByText(/v2 · python/)).toBeVisible();

  await editor.fill("value = 2\nprint(value)\n");
  await workspace.getByLabel("版本说明").fill("second edit");
  await workspace.getByRole("button", { name: "保存新版本" }).click();
  await expect(workspace.getByText(/v3 · python/)).toBeVisible();

  const history = workspace.getByRole("region", { name: "版本历史" });
  await expect(history.getByRole("row").filter({ hasText: "second edit" })).toBeVisible();

  // Unified diff between the two saved snapshots.
  await workspace.getByRole("button", { name: "查看差异" }).click();
  const diff = workspace.getByTestId("code-diff");
  await expect(diff).toBeVisible();
  await expect(diff).toContainText("-value = 1");
  await expect(diff).toContainText("+value = 2");

  // Restoring appends a fourth version; history is never rewritten.
  await history
    .getByRole("row")
    .filter({ hasText: /^v2/ })
    .getByRole("button", { name: "恢复此版本" })
    .click();
  await expect(workspace.getByText(/v4 · python/)).toBeVisible();
  await expect(history.getByRole("row").filter({ hasText: "second edit" })).toBeVisible();

  // The fake model returns one real line and one fabricated line; only the real one is shown.
  const ai = workspace.getByRole("region", { name: "AI 代码助手" });
  await ai.getByLabel("AI 任务说明").fill("解释这段代码，并指出可核对的行。");
  await ai.getByRole("button", { name: "请求 AI 建议" }).click();
  const result = ai.getByTestId("code-ai-result");
  await expect(result).toBeVisible();
  await expect(result.getByText("value = 1")).toBeVisible();
  await expect(result).not.toContainText("This quote was never in the file.");
  await expect(ai.getByTestId("code-ai-dropped")).toContainText("已丢弃 1 条");
  await expect(ai.getByTestId("code-ai-disclaimer")).toContainText("不保证");

  // LAB-10: each save is a change set and exports a standard patch, not a git binary run.
  const git = workspace.getByRole("region", { name: "Git 版本管理" });
  await expect(git).toContainText("服务端不执行 git 命令");
  await expect(git.getByRole("row").filter({ hasText: "second edit" })).toBeVisible();
  const downloadPromise = page.waitForEvent("download");
  await git.getByRole("button", { name: "导出 Git 补丁" }).first().click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/\.patch$/);
});
