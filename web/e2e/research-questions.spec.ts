import { randomUUID } from "node:crypto";

import { expect, test } from "@playwright/test";

test("S022 records a research question and a falsifiable hypothesis", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Research tester");
  await page.getByLabel("邮箱").fill(`research-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Question fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Question fixture" }).first().click();
  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "新建研究问题" }).click();
  await questions.getByLabel("问题", { exact: true }).fill("Does treatment change the score?");
  await questions.getByLabel("范围", { exact: true }).fill("The original benchmark only");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "添加假设" }).click();
  await questions.getByLabel("假设陈述").fill("Treatment increases the score");
  await questions.getByLabel("可证伪条件").fill("The score does not rise under the same protocol");
  await questions.getByRole("button", { name: "保存假设" }).click();
  await expect(questions.getByText("Treatment increases the score · 草案")).toBeVisible();
  await page.reload();
  await expect(questions.getByRole("heading", { name: "Does treatment change the score?" })).toBeVisible();
  await expect(questions.getByText(/same protocol/)).toBeVisible();
  await questions.getByRole("button", { name: "编辑假设" }).click();
  await questions.getByLabel("假设状态").selectOption("pending");
  await questions.getByRole("button", { name: "保存假设" }).click();
  await expect(questions.getByText("Treatment increases the score · 待验证")).toBeVisible();
});
