// Project glossary (specs/014, H1-H4), driven through the real UI. The fake model translates
// block 1 as "术语：" followed by the glossary targets it was sent.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Browser, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const CONTROL = process.env.E2E_CONTROL ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);
const HOSTILE = "<img src=x onerror=window.__pwned=1>";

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

/** Signs up, creates a project and uploads multipage.pdf; returns [projectUrl, paperUrl]. */
async function setUp(page: Page): Promise<[string, string]> {
  await signUp(page);
  const name = "Glossary project";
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
  const paperUrl = page.url();
  await page.goto(projectUrl);
  return [projectUrl, paperUrl];
}

async function addTerm(page: Page, source: string, target: string) {
  const panel = page.getByTestId("glossary-panel");
  await panel.getByTestId("glossary-source").fill(source);
  await panel.getByTestId("glossary-target").fill(target);
  await panel.getByTestId("glossary-add").click();
  await expect(panel.getByTestId("glossary-term").filter({ hasText: source })).toBeVisible();
}

const translations = (page: Page) => page.getByTestId("block-translation");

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

test("H1 & H2: a term is used, a changed term marks the translation stale until retranslated", async ({
  page,
}) => {
  await control(page, "/model?mode=translate_glossary");
  const [, paperUrl] = await setUp(page);
  const panel = page.getByTestId("glossary-panel");
  await expect(panel.getByTestId("glossary-empty")).toBeVisible();
  await addTerm(page, "Marker text", "标记文本");
  await addTerm(page, "nowhere in the paper", "不会出现");
  await page.reload();
  await expect(panel.getByTestId("glossary-term")).toHaveCount(2);
  // Another language has its own list.
  await panel.getByTestId("glossary-language").selectOption("en");
  await expect(panel.getByTestId("glossary-empty")).toBeVisible();

  await page.goto(paperUrl);
  await page.getByTestId("translation-run").click();
  await expect(translations(page)).toHaveText("机器翻译术语：标记文本");
  await expect(page.getByTestId("translation-stale")).toHaveCount(0);
  await expect(page.getByTestId("translation-done")).toBeVisible();

  await page.goBack();
  const term = panel.getByTestId("glossary-term").filter({ hasText: "Marker text" });
  await term.getByTestId("glossary-edit").click();
  await term.getByTestId("glossary-edit-target").fill("记号文本");
  await term.getByTestId("glossary-save").click();
  await expect(term.getByTestId("glossary-term-target")).toHaveText("记号文本");

  await page.goto(paperUrl);
  await expect(translations(page)).toContainText("术语：标记文本");
  await expect(page.getByTestId("translation-stale")).toBeVisible();
  await expect(page.getByTestId("translation-run")).toBeEnabled();
  await page.getByTestId("translation-run").click();
  await expect(translations(page)).toHaveText("机器翻译术语：记号文本");
  await expect(page.getByTestId("translation-stale")).toHaveCount(0);
  expect((await control(page, "/model-seen")).count).toBe(2);
});

test("H3: a viewer reads the glossary but cannot change it", async ({ page, browser }) => {
  await control(page, "/model?mode=translate_glossary");
  const [projectUrl] = await setUp(page);
  await addTerm(page, "Marker text", "标记文本");

  const { context, page: viewer } = await viewerOf(browser, page, projectUrl);
  await viewer.goto(projectUrl);
  const panel = viewer.getByTestId("glossary-panel");
  await expect(panel.getByTestId("glossary-term-target")).toHaveText("标记文本");
  await expect(panel.getByTestId("glossary-form")).toHaveCount(0);
  await expect(panel.getByTestId("glossary-edit")).toHaveCount(0);
  await expect(panel.getByTestId("glossary-delete")).toHaveCount(0);
  await context.close();
});

test("H4: markup in a term stays text, and a duplicate is explained", async ({ page }) => {
  await control(page, "/model?mode=translate_glossary");
  const [, paperUrl] = await setUp(page);
  await addTerm(page, "Marker", HOSTILE);
  const panel = page.getByTestId("glossary-panel");
  await expect(panel.getByTestId("glossary-term-target")).toHaveText(HOSTILE);

  await panel.getByTestId("glossary-source").fill("MARKER");
  await panel.getByTestId("glossary-target").fill("别的");
  await panel.getByTestId("glossary-add").click();
  await expect(panel).toContainText("术语表里已有这个原文");
  await expect(panel.getByTestId("glossary-term")).toHaveCount(1);

  await page.goto(paperUrl);
  await page.getByTestId("translation-run").click();
  await expect(translations(page)).toContainText(`术语：${HOSTILE}`);
  await expect(page.locator("img")).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBe(
    undefined,
  );

  // Deleting the term leaves the translation, now marked stale.
  await page.goBack();
  page.once("dialog", (dialog) => void dialog.accept());
  await panel.getByTestId("glossary-delete").click();
  await expect(panel.getByTestId("glossary-empty")).toBeVisible();
  await page.goto(paperUrl);
  await expect(page.getByTestId("translation-stale")).toBeVisible();
});
