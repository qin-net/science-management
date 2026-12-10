import { randomUUID } from "node:crypto";

import { expect, test } from "@playwright/test";

test("WRITE-11 groups format findings and shows the empty state after fixing", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Format tester");
  await page.getByLabel("邮箱").fill(`format-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Format fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Format fixture" }).first().click();

  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "新建研究问题" }).click();
  await questions.getByLabel("问题", { exact: true }).fill("Does the format hold?");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();

  const writing = questions.getByRole("region", { name: "写作工作区" });
  await writing.getByRole("button", { name: "新建稿件" }).click();
  await writing.getByLabel("稿件标题").fill("Methods");
  await writing.getByLabel("大纲", { exact: true }).fill("研究大纲");
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill(
    "# 方法\nTODO: 补充实验\n图 1：系统架构\n图 3：结果",
  );
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
  await expect(writing.getByRole("button", { name: "修订当前稿件" })).toBeVisible();

  await writing.getByTestId("format-check-run").click();
  const format = writing.getByRole("region", { name: "格式检查" });
  await expect(format.getByRole("heading", { name: /占位标记/ })).toBeVisible();
  await expect(format.getByRole("heading", { name: /图表编号/ })).toBeVisible();
  await expect(writing.getByTestId("format-finding")).toHaveCount(2);
  await expect(writing.getByTestId("format-finding").filter({ hasText: "TODO" })).toBeVisible();
  await expect(
    writing.getByTestId("format-finding").filter({ hasText: "缺少「图 2」" }),
  ).toBeVisible();
  await expect(writing.getByTestId("format-coverage")).toContainText("未解析引用键");

  await writing.getByRole("button", { name: "修订当前稿件" }).click();
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill(
    "# 方法\n图 1：系统架构\n图 2：结果",
  );
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
  await expect(writing.getByRole("button", { name: "修订当前稿件" })).toBeVisible();

  await writing.getByTestId("format-check-run").click();
  await expect(writing.getByTestId("format-check-empty")).toHaveText("未发现格式问题");
  await expect(writing.getByTestId("format-finding")).toHaveCount(0);
  await expect(writing.getByTestId("format-coverage")).toBeVisible();
});
