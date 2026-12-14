// WRITE-14: submission target, deterministic check, comment mapping and response letter.
import { randomUUID } from "node:crypto";

import { expect, test } from "@playwright/test";

test("WRITE-14 checks a manuscript version and assembles a mapped response letter", async ({
  page,
}) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Submission tester");
  await page.getByLabel("邮箱").fill(`submit-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Submission fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Submission fixture" }).first().click();

  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "新建研究问题" }).click();
  await questions.getByLabel("问题", { exact: true }).fill("Ready to submit?");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();

  const writing = questions.getByRole("region", { name: "写作工作区" });
  await writing.getByRole("button", { name: "新建稿件" }).click();
  await writing.getByLabel("稿件标题").fill("Results");
  await writing.getByLabel("大纲", { exact: true }).fill("# Methods\n研究大纲");
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill(
    "# Results\nWe report gains.\nWe add an ablation.",
  );
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
  await expect(writing.getByRole("button", { name: "修订当前稿件" })).toBeVisible();

  const workflow = writing.getByRole("region", { name: "投稿与审稿回复" });
  await expect(workflow.getByTestId("submission-target-empty")).toBeVisible();

  const form = workflow.getByTestId("submission-target-form");
  await form.getByLabel("会议或期刊名称").fill("NeurIPS 2030");
  await form.getByLabel("截止时间").fill("2030-06-01T09:30");
  await form.getByLabel("投稿时区").fill("UTC");
  await form.getByLabel("说明").fill("正文不超过一万词");
  await form.getByTestId("submission-requirement-editor")
    .getByRole("spinbutton", { name: "上限" }).fill("10000");
  await form.getByRole("button", { name: "添加要求" }).click();
  await expect(form.getByTestId("submission-requirement")).toHaveCount(1);
  await form.getByRole("button", { name: "创建投稿目标" }).click();

  const target = workflow.getByTestId("submission-target");
  await expect(target.getByTestId("submission-target-venue")).toHaveText("NeurIPS 2030");
  await expect(target.getByTestId("submission-requirement")).toHaveCount(1);

  await target.getByRole("button", { name: "生成投稿检查" }).click();
  const attempt = target.getByTestId("submission-attempt");
  await expect(attempt).toHaveCount(1);
  await expect(attempt.getByTestId("submission-attempt-ready")).toHaveText("无缺失项");
  await expect(
    attempt.getByTestId("submission-check-item").filter({ hasText: "正文不超过一万词" }),
  ).toHaveAttribute("data-status", "satisfied");

  await expect(target.getByTestId("review-comment-empty")).toBeVisible();
  const commentForm = target.getByTestId("review-comment-form");
  await commentForm.getByLabel("逐字意见").fill("Add the ablation details.");
  await commentForm.getByLabel("严重程度").selectOption("major");
  await commentForm.getByRole("button", { name: "登记审稿意见" }).click();

  const comment = target.getByTestId("review-comment");
  await expect(comment).toHaveCount(1);
  await comment.getByLabel("字段").selectOption("draft");
  await comment.getByLabel("逐字引文").fill("We add an ablation.");
  await comment.getByRole("button", { name: "保存映射" }).click();
  await expect(comment.getByTestId("review-comment-mapping")).toContainText("第 1 版");
  await expect(comment.getByTestId("review-comment-mapping")).toContainText(
    "We add an ablation.",
  );

  await comment.getByRole("button", { name: "标记已处理" }).click();
  await expect(target.getByTestId("review-comment")).toContainText("已处理");

  const letter = target.getByTestId("response-letter");
  await letter.getByRole("button", { name: "生成回复信预览" }).click();
  const preview = letter.getByTestId("response-letter-preview");
  await expect(preview).toContainText("Add the ablation details.");
  await expect(preview).toContainText("We add an ablation.");
  await expect(preview).toContainText("v1（首个版本）");
  await expect(preview).not.toContainText("已录用");
});
