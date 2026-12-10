// Research-question-driven multi-round retrieval (LIT-09), through the real UI.
// The model and literature sources are local stand-ins driven by the same control server as the
// literature search tests (scripts/e2e.py).
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

const CONTROL = process.env.E2E_CONTROL ?? "";

async function control(page: Page, route: string): Promise<Record<string, unknown>> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
  return response.json();
}

test.beforeEach(async ({ page }) => {
  await control(page, "/reset");
});

async function signUp(page: Page): Promise<void> {
  const email = `e2e-${randomUUID()}@example.com`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("E2E User");
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

async function createProject(page: Page, name = "Multi-round project"): Promise<void> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
}

async function ask(page: Page, question: string): Promise<void> {
  const panel = page.getByTestId("multi-round-search");
  await panel.getByLabel("研究问题").fill(question);
  await panel.getByRole("button", { name: "多轮检索" }).click();
}

test("LIT-09: a seeded question runs two rounds and shows deduped papers with provenance", async ({
  page,
}) => {
  await control(page, "/model?mode=multi_round");
  await signUp(page);
  await createProject(page);
  await ask(page, "How does attention scale to long sequences?");

  const response = page.getByTestId("multi-round-response");
  await expect(response).toHaveAttribute("data-mode", "model");
  await expect(response).toHaveAttribute("data-stop", "no_new_results");
  await expect(page.getByTestId("multi-round-round")).toHaveCount(2);
  await expect(page.getByTestId("multi-round-round-title").first()).toContainText("第 1 轮");
  await expect(page.getByTestId("multi-round-round-title").last()).toContainText("第 2 轮");
  await expect(page.getByTestId("multi-round-query-text")).toHaveCount(3);
  await expect(page.getByTestId("multi-round-query-text").first()).toContainText("transformer");
  await expect(page.getByTestId("multi-round-total-queries")).toContainText("3 个子查询");

  // The fake sources answer every query with the same records, so a merge must keep them once.
  const titles = await page
    .getByTestId("multi-round-result")
    .getByTestId("result-title")
    .allInnerTexts();
  expect(titles.length).toBeGreaterThan(2);
  // Two different records may legitimately share a title (the recorded OpenAlex fixture is a
  // 2025 paper whose title reuses "Attention Is All You Need"); dedupe is by identifier.
  const identities = await page.getByTestId("multi-round-identifiers").allInnerTexts();
  expect(identities.length).toBe(titles.length);
  expect(new Set(identities).size).toBe(identities.length);

  const firstProvenance = page.getByTestId("multi-round-provenance").first();
  await expect(firstProvenance).toContainText("第1轮");
  await expect(firstProvenance).toContainText("第2轮");

  // Import one recorded arXiv paper; the app then links to its project paper route.
  const importable = page
    .getByTestId("multi-round-result")
    .filter({ hasText: "1706.03762" });
  await expect(importable).toHaveCount(1);
  await importable.getByRole("button", { name: "导入" }).click();
  await expect(importable.getByTestId("multi-round-in-project")).toHaveAttribute(
    "href",
    /\/projects\/[^/]+\/papers\/[^/]+$/,
  );
});

test("LIT-09: empty results and failing sources stay visible", async ({ page }) => {
  await control(page, "/model?mode=multi_round");
  await signUp(page);
  await createProject(page);

  // A blank question is refused by the form and sends nothing.
  const panel = page.getByTestId("multi-round-search");
  await panel.getByRole("button", { name: "多轮检索" }).click();
  await expect(page.getByTestId("multi-round-response")).toHaveCount(0);

  for (const source of ["arxiv", "openalex", "crossref"]) {
    await control(page, `/set?source=${source}&mode=empty`);
  }
  await ask(page, "A question with no matching papers");
  await expect(page.getByTestId("multi-round-response")).toHaveAttribute("data-stop", "no_new_results");
  await expect(page.getByTestId("multi-round-empty")).toBeVisible();

  // /reset also clears search_cache; without it the empty OpenAlex answer from the previous
  // ask is reused and the unavailable status never reaches the response.
  await control(page, "/reset");
  for (const source of ["arxiv", "crossref"]) {
    await control(page, `/set?source=${source}&mode=empty`);
  }
  await control(page, "/set?source=openalex&mode=unavailable");
  await ask(page, "A question with a failing source");
  await expect(page.getByTestId("multi-round-source-errors")).toBeVisible();
  await expect(
    page
      .locator(
        '[data-testid="multi-round-source"][data-source="openalex"][data-status="unavailable"]',
      )
      .first(),
  ).toBeVisible();
});
