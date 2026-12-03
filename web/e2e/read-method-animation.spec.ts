// Method animation (specs/read-method-animation E1-E6), driven through the real reader.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Browser, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const CONTROL = process.env.E2E_CONTROL ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function control(page: Page, route: string): Promise<void> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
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

/** Signs up, creates a project, uploads a file and opens the reader. */
async function openReader(page: Page, file: string, projectName = "Method project") {
  await signUp(page);
  await page.getByLabel("项目名称").fill(projectName);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: projectName }).first().click();
  await expect(page.getByRole("heading", { name: projectName, level: 1 })).toBeVisible();
  const projectUrl = page.url();
  await page.getByTestId("upload-input").setInputFiles(fixture(file));
  const row = page.getByTestId("paper-row").first();
  await expect(row.getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  await row.getByRole("link").click();
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  return { projectUrl, readerUrl: page.url() };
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

const panel = (page: Page) => page.getByTestId("method-animation-panel");

test("E1: generates a template diagram with evidence and step controls", async ({ page }) => {
  await control(page, "/model?mode=method_animation_drop");
  await openReader(page, "multipage.pdf");
  await expect(panel(page).getByTestId("method-animation-label")).toContainText(
    "AI 提取配置，模板渲染",
  );
  await expect(panel(page).getByTestId("method-animation-not-generated")).toContainText(
    "尚无成员",
  );

  await panel(page).getByTestId("method-generate").click();
  const result = panel(page).getByTestId("method-animation-result");
  await expect(result).toBeVisible();
  await expect(result.getByTestId("method-template-title")).toContainText("Transformer");
  await expect(result.getByTestId("method-flow")).toBeVisible();
  await expect(result.getByTestId("method-field")).toHaveCount(4);
  await expect(result.getByTestId("ask-evidence-text").first()).toContainText("Marker text");
  await expect(result.getByTestId("ask-evidence-link").first()).toHaveAttribute(
    "href",
    /block=/,
  );
  // The optional field whose quote is not in the paper is dropped, and said so.
  await expect(result.getByTestId("method-dropped")).toContainText("1 个字段");

  const firstStep = await result.getByTestId("method-step-label").textContent();
  await result.getByTestId("method-next").click();
  await expect(result.getByTestId("method-step-label")).not.toHaveText(firstStep ?? "");
  await expect(result.getByTestId("method-next")).toBeVisible();
  await result.getByTestId("method-prev").click();
  await expect(result.getByTestId("method-step-label")).toHaveText(firstStep ?? "");

  // The sorting template uses the hand-written SVG instead of React Flow.
  await control(page, "/model?mode=method_animation_sorting");
  await panel(page).getByLabel("方法动画语言").selectOption("en");
  await expect(panel(page).getByTestId("method-animation-not-generated")).toBeVisible();
  await panel(page).getByTestId("method-generate").click();
  await expect(result.getByTestId("method-svg")).toBeVisible();
  await expect(result.getByTestId("method-svg-note")).toContainText("示意数组");
  await expect(result.getByTestId("method-flow")).toHaveCount(0);
});

test("E2: an unsupported method never draws a diagram and names templates", async ({ page }) => {
  await control(page, "/model?mode=method_animation_unsupported");
  await openReader(page, "multipage.pdf");
  await panel(page).getByTestId("method-generate").click();

  const unsupported = panel(page).getByTestId("method-animation-unsupported");
  await expect(unsupported).toContainText("不在标准模板范围内");
  await expect(unsupported).toContainText("图模型");
  await expect(panel(page).getByTestId("method-hint")).toContainText("CNN");
  await expect(panel(page).getByTestId("method-flow")).toHaveCount(0);
  await expect(panel(page).getByTestId("method-next")).toHaveCount(0);
});

test("E3: an empty configuration names the missing fields", async ({ page }) => {
  await control(page, "/model?mode=method_animation_empty");
  await openReader(page, "multipage.pdf");
  await panel(page).getByTestId("method-generate").click();

  const empty = panel(page).getByTestId("method-animation-empty");
  await expect(empty).toContainText("没有足够的逐字证据");
  await expect(empty.getByTestId("method-missing-fields")).toContainText("Transformer 块数");
  await expect(panel(page).getByTestId("method-flow")).toHaveCount(0);
});

test("E4: a failing model shows an error and retry succeeds", async ({ page }) => {
  await control(page, "/model?mode=down");
  await openReader(page, "multipage.pdf");
  await panel(page).getByTestId("method-generate").click();
  await expect(panel(page).getByTestId("method-animation-error")).toContainText(
    "模型服务暂时不可用",
  );
  await expect(panel(page).getByTestId("method-animation-result")).toHaveCount(0);

  await control(page, "/model?mode=method_animation_invalid");
  await panel(page).getByTestId("method-animation-error").getByRole("button", {
    name: "重试",
  }).click();
  await expect(panel(page).getByTestId("method-animation-error")).toContainText(
    "维度或边校验",
  );

  await control(page, "/model?mode=method_animation");
  await panel(page).getByTestId("method-animation-error").getByRole("button", {
    name: "重试",
  }).click();
  await expect(panel(page).getByTestId("method-animation-result")).toBeVisible();
});

test("E5: a viewer reads the generated animation but cannot generate", async ({
  browser,
  page,
}) => {
  await control(page, "/model?mode=method_animation");
  const { projectUrl, readerUrl } = await openReader(page, "multipage.pdf");
  await panel(page).getByTestId("method-generate").click();
  await expect(panel(page).getByTestId("method-animation-result")).toBeVisible();

  const { context, page: viewer } = await viewerOf(browser, page, projectUrl);
  await viewer.goto(readerUrl);
  await expect(viewer.getByTestId("page-indicator")).toBeVisible();
  await expect(panel(viewer).getByTestId("method-animation-result")).toBeVisible();
  await expect(panel(viewer).getByTestId("method-generate")).toHaveCount(0);
  await panel(viewer).getByTestId("method-next").click();
  await expect(panel(viewer).getByTestId("method-step-detail")).toBeVisible();
  await context.close();
});

test("E6: an archived project stays readable but cannot generate", async ({ page }) => {
  await control(page, "/model?mode=method_animation");
  const { projectUrl, readerUrl } = await openReader(page, "multipage.pdf");
  await panel(page).getByTestId("method-generate").click();
  await expect(panel(page).getByTestId("method-animation-result")).toBeVisible();

  const projectApi = `/api/v1${new URL(projectUrl).pathname}`;
  const project = await (await page.request.get(projectApi)).json();
  const archived = await page.request.patch(projectApi, {
    data: { status: "archived", expected_version: project.version },
  });
  expect(archived.ok()).toBeTruthy();

  await page.goto(readerUrl);
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  await expect(panel(page).getByTestId("method-animation-result")).toBeVisible();
  await expect(panel(page).getByTestId("method-generate")).toHaveCount(0);
});
