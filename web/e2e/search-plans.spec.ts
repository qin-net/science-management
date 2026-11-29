// Plain-language search (specs/016, N1-N4), driven through the real UI against the local fake
// model and the fake literature sources.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

const CONTROL = process.env.E2E_CONTROL ?? "";

async function control<T = { count?: number }>(page: Page, route: string): Promise<T> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
  return response.json();
}

test.beforeEach(async ({ page }) => {
  await control(page, "/reset");
});

async function project(page: Page) {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("E2E User");
  await page.getByLabel("邮箱").fill(`e2e-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
  const name = "Plan project";
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
}

const plans = (page: Page) => page.getByTestId("search-plans");

async function describe(page: Page, words = "近五年手机上的轻量级叶片病害识别") {
  await plans(page).locator("summary").first().click();
  await expect(page.getByTestId("plan-privacy")).toContainText("Anthropic");
  await page.getByTestId("plan-query").fill(words);
  await page.getByTestId("plan-submit").click();
}

test("N1: a description becomes keywords, and a keyword runs the search with the years", async ({
  page,
}) => {
  await project(page);
  await control(page, "/model?mode=plan");
  await describe(page);

  const view = page.getByTestId("plan-view");
  await expect(view.getByTestId("plan-topic")).toHaveText("Leaf disease on phones");
  await expect(view.getByTestId("plan-field")).toHaveText("Computer vision");
  await expect(view.getByTestId("plan-years")).toHaveText("2021 – 不限");
  await expect(view.getByTestId("keyword-text")).toHaveText([
    "lightweight leaf disease",
    "叶片病害识别",
  ]);
  await expect(view.getByTestId("plan-dropped")).toContainText("舍弃了 1 个");
  expect((await control(page, "/seen?source=arxiv")).count).toBe(0);

  await view.getByTestId("keyword-search").first().click();
  const search = page.getByTestId("literature-search");
  await expect(search.getByLabel("关键词")).toHaveValue("lightweight leaf disease");
  await expect(search.getByLabel("起始年份")).toHaveValue("2021");
  await expect(search.getByLabel("截止年份")).toHaveValue("");
  await expect(page.getByTestId("search-response")).toBeVisible();
  const sent = await control<{ query: Record<string, string[]> }>(page, "/last-query?source=arxiv");
  expect(sent.query.search_query[0]).toContain("all:lightweight");
  expect(sent.query.search_query[0]).toContain("submittedDate:[202101010000 TO 299912312359]");
});

test("N2: the history keeps the description, shows it again without the model, and deletes", async ({
  page,
}) => {
  await project(page);
  await control(page, "/model?mode=plan");
  await describe(page, "first description");
  await expect(page.getByTestId("plan-view")).toBeVisible();
  await page.getByTestId("plan-query").fill("second description");
  await page.getByTestId("plan-submit").click();
  await expect(page.getByTestId("plan-item-query")).toHaveText([
    "second description",
    "first description",
  ]);
  expect((await control(page, "/model-seen")).count).toBe(2);

  await page.reload();
  await plans(page).locator("summary").first().click();
  await expect(page.getByTestId("plan-view")).toHaveCount(0);
  await page.getByTestId("plan-item").nth(1).getByTestId("plan-show").click();
  await expect(page.getByTestId("plan-view").getByTestId("plan-topic")).toHaveText(
    "Leaf disease on phones",
  );
  expect((await control(page, "/model-seen")).count).toBe(2);

  await page.getByTestId("plan-item").nth(1).getByTestId("plan-delete").click();
  await expect(page.getByTestId("plan-item-query")).toHaveText(["second description"]);
  await expect(page.getByTestId("plan-view")).toHaveCount(0);
  await page.reload();
  await plans(page).locator("summary").first().click();
  await expect(page.getByTestId("plan-item-query")).toHaveText(["second description"]);
});

test("N3: a failing model shows an error and no plan, not even the last one", async ({ page }) => {
  await project(page);
  await control(page, "/model?mode=plan");
  await describe(page, "works first");
  await expect(page.getByTestId("plan-view")).toBeVisible();

  await control(page, "/model?mode=down");
  await page.getByTestId("plan-query").fill("fails next");
  await page.getByTestId("plan-submit").click();
  await expect(page.getByTestId("plan-error")).toBeVisible();
  await expect(page.getByTestId("plan-view")).toHaveCount(0);
  await expect(page.getByTestId("plan-item-query")).toHaveText(["works first"]);
});

test("N4: markup from the model stays text", async ({ page }) => {
  await project(page);
  await control(page, "/model?mode=plan_hostile");
  await describe(page);
  const view = page.getByTestId("plan-view");
  await expect(view.getByTestId("plan-topic")).toContainText("<img src=x");
  await expect(view.getByTestId("keyword-text").first()).toContainText("<img src=x");
  await expect(view.locator("img")).toHaveCount(0);
  expect(await page.evaluate(() => (window as { __pwned?: number }).__pwned)).toBeUndefined();
});
