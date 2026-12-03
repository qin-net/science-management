// WRITE-09/13 quality report, driven through the real writing workspace against the local fake
// model. No paid API and no network source are used.
import { randomUUID } from "node:crypto";

import { expect, type Locator, type Page, test } from "@playwright/test";

const CONTROL = process.env.E2E_CONTROL ?? "";

async function control(page: Page, route: string): Promise<void> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
}

async function signUp(page: Page): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Quality tester");
  await page.getByLabel("邮箱").fill(`quality-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
}

async function openWriting(page: Page, name: string) {
  await signUp(page);
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "新建研究问题" }).click();
  await questions.getByLabel("问题", { exact: true }).fill("Is this manuscript sound?");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
  return { questions, writing: questions.getByRole("region", { name: "写作工作区" }) };
}

function seededDraft(): string {
  return [
    "# 方法",
    "Seed claim with details.",
    "见 [[cite:missing]]。",
    "如图 4 所示。",
    "同一论断足够长，需要被检测为重复内容。",
    "同一论断足够长，需要被检测为重复内容。",
  ].join("\n");
}

async function createManuscript(writing: Locator, draft: string): Promise<void> {
  await writing.getByRole("button", { name: "新建稿件" }).click();
  await writing.getByLabel("稿件标题").fill("Quality paper");
  await writing.getByLabel("大纲", { exact: true }).fill("研究大纲");
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill(draft);
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
  await expect(writing.getByRole("button", { name: "修订当前稿件" })).toBeVisible();
}

test("WRITE-09/13 findings, evidence, client triage and version invalidation", async ({ page }) => {
  await control(page, "/model?mode=quality");
  const { writing } = await openWriting(page, "Quality fixture");
  await createManuscript(writing, seededDraft());

  const panel = writing.getByTestId("quality-panel");
  await writing.getByTestId("quality-run").click();
  await expect(panel).toHaveAttribute("data-version", "1");
  await expect(writing.getByTestId("quality-ai-label")).toContainText("未启用 AI 辅助");
  await expect(writing.getByTestId("quality-issue").first()).toBeVisible();
  await expect(writing.getByTestId("quality-issue")).not.toHaveCount(0);

  // Location and evidence are part of every finding; categories are grouped explicitly.
  await expect(writing.getByTestId("quality-location").first()).toContainText("草稿");
  await expect(writing.getByTestId("quality-location").first()).toContainText("段");
  await expect(writing.getByTestId("quality-evidence").first()).toBeVisible();
  await expect(writing.getByTestId("quality-evidence-link").first()).toHaveAttribute(
    "href",
    /^#quality-evidence-/,
  );
  await expect(writing.getByTestId("quality-fix").first()).toContainText("建议修改");
  await expect(writing.getByTestId("quality-group").filter({ hasText: "逻辑" })).toBeVisible();
  await expect(writing.getByTestId("quality-group").filter({ hasText: "全文一致性" }))
    .toBeVisible();
  await expect(writing.getByTestId("quality-buckets")).toContainText("高");

  // Triage is client-side only, persists in this browser session and never calls the server.
  const firstIssue = writing.getByTestId("quality-issue").first();
  await firstIssue.getByTestId("quality-triage").selectOption("fixed");
  await expect(firstIssue.getByTestId("quality-triage-state")).toHaveAttribute(
    "data-status",
    "fixed",
  );
  await expect(writing.getByTestId("quality-triage-note")).toContainText("localStorage");
  const stored = await page.evaluate(() =>
    Object.entries(localStorage).filter(([key]) => key.startsWith("researchos:quality-triage:")),
  );
  expect(stored).toHaveLength(1);
  expect(stored[0][1]).toContain('"fixed"');

  // Re-loading and regenerating the same version restores the triage status from localStorage.
  await page.reload();
  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
  const reopened = questions.getByRole("region", { name: "写作工作区" });
  await reopened.getByTestId("quality-run").click();
  await expect(reopened.getByTestId("quality-issue").first().getByTestId("quality-triage"))
    .toHaveValue("fixed");

  // Optional model review is labelled as simulated and keeps only verifiable quotes.
  await reopened.getByTestId("quality-include-model").check();
  await reopened.getByTestId("quality-run").click();
  await expect(reopened.getByTestId("quality-ai-label")).toContainText("AI 模拟");
  await expect(reopened.getByTestId("quality-source").filter({ hasText: "AI 辅助（模拟）" }))
    .toHaveCount(2);
  await expect(reopened.getByTestId("quality-dropped")).toContainText("1");
  await expect(reopened.getByTestId("quality-issue").filter({
    hasText: "This sentence is not in the manuscript.",
  })).toHaveCount(0);

  // A new manuscript version invalidates the old report and its triage key.
  await reopened.getByRole("button", { name: "修订当前稿件" }).click();
  await reopened.getByRole("textbox", { name: "草稿", exact: true }).fill(
    `${seededDraft()}\n新增一段内容。`,
  );
  await reopened.getByRole("button", { name: "保存稿件新版本" }).click();
  await expect(reopened.getByRole("button", { name: "修订当前稿件" })).toBeVisible();
  await expect(reopened.getByTestId("quality-panel")).toHaveAttribute("data-version", "");
  await expect(reopened.getByTestId("quality-issue")).toHaveCount(0);
  await reopened.getByTestId("quality-run").click();
  await expect(reopened.getByTestId("quality-panel")).toHaveAttribute("data-version", "2");
  await expect(reopened.getByTestId("quality-issue").first().getByTestId("quality-triage"))
    .toHaveValue("open");
});

test("empty workspace and failing model show Chinese states and retry", async ({ page }) => {
  const { writing } = await openWriting(page, "Quality empty fixture");
  await expect(writing.getByTestId("quality-empty-workspace")).toContainText("还没有可检查的稿件");
  await expect(writing.getByTestId("quality-run")).toHaveCount(0);

  await createManuscript(writing, "Seed claim with details.");
  await control(page, "/model?mode=down");
  await writing.getByTestId("quality-include-model").check();
  await writing.getByTestId("quality-run").click();
  await expect(writing.getByTestId("quality-error")).toContainText("模型服务暂时不可用");
  await expect(writing.getByTestId("quality-panel")).toHaveAttribute("data-version", "");

  await control(page, "/model?mode=quality");
  await writing.getByTestId("quality-error").getByRole("button", { name: "重试" }).click();
  await expect(writing.getByTestId("quality-ai-label")).toContainText("AI 模拟");
  await expect(writing.getByTestId("quality-issue").first()).toBeVisible();
});
