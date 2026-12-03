// Simulated review committee (specs/047, WRITE-12), driven through the real writing workspace
// against the local fake model. No real model API and no network source are used.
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
  await page.getByLabel("显示名称").fill("Mock review tester");
  await page.getByLabel("邮箱").fill(`mock-review-${randomUUID()}@example.com`);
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
  await questions.getByLabel("问题", { exact: true }).fill("Is this manuscript ready?");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
  return { questions, writing: questions.getByRole("region", { name: "写作工作区" }) };
}

async function createManuscript(writing: Locator, draft: string): Promise<void> {
  await writing.getByRole("button", { name: "新建稿件" }).click();
  await writing.getByLabel("稿件标题").fill("Seed paper");
  await writing.getByLabel("大纲", { exact: true }).fill("Outline seed");
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill(draft);
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
}

test("R1-R3 and R8: five grounded reviewer cards, visible disagreement and version binding", async ({
  page,
}) => {
  await control(page, "/model?mode=mock_review");
  const { writing } = await openWriting(page, "Mock review fixture");
  await createManuscript(writing, "Seed claim with details.");
  await expect(writing.getByRole("button", { name: "修订当前稿件" })).toBeVisible();

  // A second version exists so switching can be checked without keeping the old cards.
  await writing.getByRole("button", { name: "修订当前稿件" }).click();
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill(
    "Seed claim revised with more details.",
  );
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
  await expect(writing.getByRole("button", { name: "修订当前稿件" })).toBeVisible();

  await expect(writing.getByTestId("mock-review-privacy")).toContainText("Anthropic");
  await writing.getByRole("button", { name: "模拟审稿" }).click();

  const result = writing.getByTestId("mock-review-result");
  await expect(result).toHaveAttribute("data-version", "2");
  await expect(writing.getByTestId("mock-reviewer-card")).toHaveCount(5);
  await expect(writing.getByTestId("mock-review-recommendation")).toContainText("大修");
  await expect(writing.getByTestId("mock-review-disagreement")).toBeVisible();
  await expect(writing.getByTestId("mock-review-disagreement")).toContainText("分歧");

  const cards = writing.getByTestId("mock-reviewer-card");
  await expect(cards.nth(0)).toContainText("创新性");
  await expect(cards.nth(0).getByTestId("reviewer-severity")).toHaveText("重大");
  await expect(cards.nth(2)).toContainText("实验充分性");
  await expect(cards.nth(2).getByTestId("reviewer-severity")).toHaveText("轻微");
  await expect(cards.nth(4)).toContainText("伦理/可复现性");

  // Every valid anchor points into the real draft text; the fake's one invented quote is dropped.
  await expect(writing.getByTestId("reviewer-anchor")).toHaveCount(5);
  await expect(writing.getByTestId("reviewer-anchor").first()).toContainText("草稿");
  await expect(writing.getByTestId("reviewer-anchor").first()).toContainText("Seed claim");
  await expect(writing.getByTestId("reviewer-dropped")).toHaveCount(1);
  await expect(result).not.toContainText("This sentence is not in the manuscript.");

  // Selecting another version must clear the cards produced for the old version.
  await writing.getByLabel("打开稿件版本").selectOption("1");
  await expect(writing.getByTestId("mock-review-result")).toHaveCount(0);
  await expect(writing.getByTestId("mock-review-generate")).toBeVisible();
  await writing.getByRole("button", { name: "模拟审稿" }).click();
  await expect(writing.getByTestId("mock-review-result")).toHaveAttribute("data-version", "1");
  await expect(writing.getByTestId("mock-reviewer-card")).toHaveCount(5);
});

test("R4 and R8: the empty workspace and a failing model show Chinese states and retry", async ({
  page,
}) => {
  const { writing } = await openWriting(page, "Mock review empty fixture");
  await expect(writing.getByTestId("mock-review-empty")).toContainText("还没有可审阅的稿件");
  await expect(writing.getByTestId("mock-review-generate")).toHaveCount(0);

  await createManuscript(writing, "Seed claim with details.");
  await control(page, "/model?mode=down");
  await writing.getByRole("button", { name: "模拟审稿" }).click();
  await expect(writing.getByTestId("mock-review-error")).toContainText("模型服务暂时不可用");
  await expect(writing.getByTestId("mock-review-result")).toHaveCount(0);
  await expect(writing.getByTestId("mock-review-error").getByRole("button", { name: "重试" }))
    .toBeVisible();

  await control(page, "/model?mode=mock_review");
  await writing.getByTestId("mock-review-error").getByRole("button", { name: "重试" }).click();
  await expect(writing.getByTestId("mock-reviewer-card")).toHaveCount(5);
});
