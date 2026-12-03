// AI task drafts (specs/015, E1-E5), driven through the real UI against the local fake model.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Page, test } from "@playwright/test";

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

const board = (page: Page) => page.getByTestId("tasks-panel");
const drafts = (page: Page) => page.getByTestId("drafts-panel");
const column = (page: Page, status: string) =>
  page.locator(`[data-testid="task-column"][data-status="${status}"]`);

/** A project with one parsed paper and one open task; returns the project URL. */
async function plannedProject(page: Page, file = "multipage.pdf"): Promise<string> {
  await signUp(page);
  const name = "Drafts project";
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  await page.getByTestId("upload-input").setInputFiles(fixture(file));
  await expect(page.getByTestId("paper-row").first().getByTestId("job-status")).toHaveAttribute(
    "data-status",
    "succeeded",
  );
  const form = page.getByTestId("task-form");
  await form.getByLabel("标题", { exact: true }).fill("Existing task");
  await form.getByRole("button", { name: "新建任务" }).click();
  await expect(column(page, "todo").getByTestId("task")).toHaveCount(1);
  return page.url();
}

async function generate(page: Page, withPaper = true) {
  await drafts(page).locator("summary").first().click();
  await expect(page.getByTestId("drafts-privacy")).toContainText("Anthropic");
  if (withPaper) {
    const select = page.getByTestId("drafts-papers");
    const value = await select.locator("option").first().getAttribute("value");
    await select.selectOption([value ?? ""]);
  }
  await page.getByTestId("drafts-generate").click();
}

test("E1: a draft shows its basis, is edited, accepted and lands on the board", async ({
  page,
}) => {
  await control(page, "/model?mode=drafts");
  await plannedProject(page);
  await generate(page);

  const cards = drafts(page).getByTestId("draft");
  await expect(cards).toHaveCount(2);
  await expect(page.getByTestId("drafts-dropped")).toContainText("1 条");
  const first = cards.nth(0);
  await expect(first.getByLabel("标题", { exact: true })).toHaveValue("Draft with a source");
  await expect(first.getByLabel("优先级")).toHaveValue("high");
  await expect(first.getByTestId("draft-rationale")).toContainText("Needed for the goal.");
  await expect(first.getByTestId("task-prerequisite-selection")).toContainText("Existing task（待办）");
  await first.locator("summary").click();
  await expect(first.getByTestId("ask-evidence-text")).toContainText("Marker text");
  await expect(first.getByLabel("关联文献")).not.toHaveValue("");
  const second = cards.nth(1);
  await expect(second.getByTestId("draft-unsupported")).toBeVisible();
  await expect(second.getByTestId("draft-after-drafts")).toContainText("草案 1");
  await expect(second.getByTestId("draft-accept")).toBeDisabled();
  await expect(column(page, "todo").getByTestId("task")).toHaveCount(1);

  await first.getByLabel("标题", { exact: true }).fill("Edited draft title");
  await first.getByTestId("draft-accept").click();
  await expect(drafts(page).getByTestId("draft-accepted")).toHaveCount(1);
  const accepted = column(page, "todo").getByTestId("task").filter({ hasText: "Edited draft" });
  await expect(accepted).toHaveCount(1);
  await expect(accepted.getByTestId("task-origin")).toHaveText("AI 草案");
  await expect(accepted.getByTestId("task-paper")).toBeVisible();
  const existing = column(page, "todo").getByTestId("task").filter({
    has: page.getByTestId("task-title").filter({ hasText: /^Existing task$/ }),
  });
  await expect(existing.getByTestId("task-origin")).toHaveCount(0);
  await expect(accepted.getByTestId("task-dependencies")).toContainText("Existing task");
  await expect(second.getByTestId("draft-after-drafts")).toContainText("已接受");
  await second.getByTestId("draft-accept").click();
  await expect(drafts(page).getByTestId("draft-accepted")).toHaveCount(2);

  await page.reload();
  await expect(column(page, "todo").getByTestId("task")).toHaveCount(3);
  await expect(board(page).getByTestId("task-origin")).toHaveCount(2);
  const dependent = column(page, "todo").getByTestId("task").filter({
    has: page.getByTestId("task-title").filter({ hasText: /^Draft without a source$/ }),
  });
  await expect(dependent.getByTestId("task-dependencies")).toContainText("Edited draft title");
});

test("E2: ignoring a prerequisite leaves an explicit decision for its dependent draft", async ({ page }) => {
  await control(page, "/model?mode=drafts");
  await plannedProject(page);
  await generate(page, false);
  const cards = drafts(page).getByTestId("draft");
  await expect(cards).toHaveCount(2);
  await cards.nth(0).getByTestId("draft-ignore").click();
  await expect(cards).toHaveCount(1);
  await expect(column(page, "todo").getByTestId("task")).toHaveCount(1);
  const remaining = cards.first();
  await expect(remaining.getByLabel("标题", { exact: true })).toHaveValue("Draft without a source");
  await expect(remaining.getByTestId("draft-after-drafts")).toContainText("已忽略");
  await expect(remaining.getByTestId("draft-accept")).toBeDisabled();
  await remaining.getByRole("button", { name: "移除前置草案 1" }).click();
  await remaining.getByTestId("draft-accept").click();
  await expect(column(page, "todo").getByTestId("task")).toHaveCount(2);
  await expect(board(page).getByTestId("task-dependencies")).toHaveCount(0);
});

test("E3: a failing model shows an error and no drafts", async ({ page }) => {
  await control(page, "/model?mode=down");
  await plannedProject(page);
  await generate(page);
  await expect(page.getByTestId("drafts-error")).toContainText("模型服务暂时不可用");
  await expect(page.getByTestId("drafts-result")).toHaveCount(0);
  await expect(column(page, "todo").getByTestId("task")).toHaveCount(1);
});

test("E4: markup in a draft stays text, also once accepted", async ({ page }) => {
  await control(page, "/model?mode=drafts_hostile");
  await plannedProject(page);
  await generate(page);
  const first = drafts(page).getByTestId("draft").first();
  await expect(first.getByTestId("draft-rationale")).toContainText("<img src=x");
  await first.getByTestId("draft-accept").click();
  await expect(column(page, "todo").getByTestId("task-title").first()).toContainText("<img src=x");
  await expect(page.locator("img")).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBe(
    undefined,
  );
});

test("E5: a viewer does not see the drafts", async ({ page, browser }) => {
  const projectUrl = await plannedProject(page);
  await expect(drafts(page)).toBeVisible();
  const context = await browser.newContext();
  const viewer = await context.newPage();
  const email = await signUp(viewer, "Viewer");
  await page.getByLabel("添加已注册用户（邮箱）").fill(email);
  await page.locator('select[name="role"]').selectOption("viewer");
  await page.getByRole("button", { name: "添加成员" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: email })).toBeVisible();
  await viewer.goto(projectUrl);
  await expect(viewer.getByTestId("tasks-panel")).toBeVisible();
  await expect(viewer.getByTestId("task")).toHaveCount(1);
  await expect(viewer.getByTestId("drafts-panel")).toHaveCount(0);
  await context.close();
});
