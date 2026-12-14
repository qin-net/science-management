// Full-text bilingual reading (specs/read-bilingual), driven through the real UI against the
// local fake model. It covers alignment, honest partial states, permissions and hostile text.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Browser, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const CONTROL = process.env.E2E_CONTROL ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function control(page: Page, route: string): Promise<{ count?: number }> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
  return response.json();
}

async function signUp(page: Page, name = "E2E User"): Promise<string> {
  const email = `e2e-${randomUUID()}@example.com`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill(name);
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
  return email;
}

/** Signs up, uploads multipage.pdf and opens the reader; returns the project URL. */
async function openReader(page: Page): Promise<string> {
  await signUp(page);
  const name = "Bilingual project";
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  const projectUrl = page.url();
  await page.getByTestId("upload-input").setInputFiles(fixture("multipage.pdf"));
  const row = page.getByTestId("paper-row").first();
  await expect(row.getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  await row.getByRole("link").click();
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  return projectUrl;
}

async function viewerOf(browser: Browser, owner: Page, projectUrl: string) {
  const context = await browser.newContext();
  const page = await context.newPage();
  const email = await signUp(page, "Viewer");
  await owner.goto(projectUrl);
  await owner.getByLabel("添加已注册用户（邮箱）").fill(email);
  await owner.locator('select[name="role"]').selectOption("viewer");
  await owner.getByRole("button", { name: "添加成员" }).click();
  await expect(owner.getByRole("listitem").filter({ hasText: email })).toBeVisible();
  return { context, page };
}

async function openBilingual(page: Page) {
  await page.getByTestId("bilingual-toggle").click();
  await expect(page.getByTestId("bilingual-view")).toBeVisible();
}

const rows = (page: Page) => page.getByTestId("bilingual-block");
const missing = (page: Page) => page.getByTestId("bilingual-untranslated");

test("B-1: every block is aligned and generation reports honest progress", async ({ page }) => {
  await control(page, "/model?mode=translate_all");
  await openReader(page);
  await openBilingual(page);

  await expect(rows(page)).toHaveCount(4);
  await expect(page.getByTestId("bilingual-source").first()).toHaveText("Marker text 1");
  await expect(missing(page)).toHaveCount(4);
  await expect(page.getByTestId("bilingual-progress")).toContainText("未译 4 块");
  await expect(page.getByTestId("bilingual-partial")).toBeVisible();

  await page.getByTestId("bilingual-generate").click();
  await expect(missing(page)).toHaveCount(0);
  await expect(page.getByTestId("bilingual-translation").first()).toContainText("译文");
  await expect(page.getByTestId("bilingual-progress")).toContainText("已译 4 块");
  await expect(page.getByTestId("bilingual-partial")).toHaveCount(0);
  expect((await control(page, "/model-seen")).count).toBe(1);

  // A reload shows the stored translations without paying again.
  await page.reload();
  await openBilingual(page);
  await expect(rows(page)).toHaveCount(4);
  await expect(missing(page)).toHaveCount(0);
  expect((await control(page, "/model-seen")).count).toBe(1);
});

test("B-2: a partial answer stays missing, and a viewer cannot generate", async ({
  page,
  browser,
}) => {
  await control(page, "/model?mode=translate"); // only block 1 comes back
  const projectUrl = await openReader(page);
  const paperUrl = page.url();
  await openBilingual(page);
  await page.getByTestId("bilingual-generate").click();

  await expect(page.getByTestId("bilingual-translation").first()).toContainText("标记文本（译文）");
  await expect(missing(page)).toHaveCount(3);
  await expect(page.getByTestId("bilingual-missing")).toBeVisible();
  await expect(page.getByTestId("bilingual-partial")).toBeVisible();

  const { context, page: viewer } = await viewerOf(browser, page, projectUrl);
  await viewer.goto(paperUrl);
  await openBilingual(viewer);
  await expect(viewer.getByTestId("bilingual-translation").first()).toContainText(
    "标记文本（译文）",
  );
  await expect(missing(viewer)).toHaveCount(3);
  await expect(viewer.getByTestId("bilingual-generate")).toHaveCount(0);
  await expect(viewer.getByTestId("bilingual-privacy")).toHaveCount(0);
  await context.close();
});

test("B-3: a failing model shows an error and no invented translation", async ({ page }) => {
  await control(page, "/model?mode=down");
  await openReader(page);
  await openBilingual(page);
  await page.getByTestId("bilingual-generate").click();

  await expect(page.getByTestId("bilingual-error")).toContainText("模型服务暂时不可用");
  await expect(missing(page)).toHaveCount(4);
  await expect(page.getByTestId("bilingual-generate")).toBeEnabled();
});

test("B-4: markup in a translation stays text", async ({ page }) => {
  await control(page, "/model?mode=translate_all_hostile");
  await openReader(page);
  await openBilingual(page);
  await page.getByTestId("bilingual-generate").click();

  await expect(page.getByTestId("bilingual-translation").first()).toContainText(
    "<img src=x onerror=window.__pwned=1>",
  );
  await expect(page.locator('[data-testid="bilingual-view"] img')).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBe(
    undefined,
  );
});
