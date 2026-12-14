// Research Copilot (EXTRA-01): read-only workspace/project answers with server-checked evidence.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

const CONTROL = process.env.E2E_CONTROL ?? "";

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

async function createProject(page: Page, name: string): Promise<void> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
}

async function ask(page: Page, question: string) {
  const panel = page.getByTestId("copilot-panel");
  await panel.getByTestId("copilot-question").fill(question);
  await panel.getByTestId("copilot-submit").click();
  return panel;
}

test("E1: workspace copilot cites real rows, drops invented evidence and links to objects", async ({
  page,
}) => {
  await control(page, "/model?mode=copilot");
  await signUp(page);
  await createProject(page, "Copilot lab");
  await page.goto("/");

  const panel = page.getByTestId("copilot-panel");
  await expect(panel.getByTestId("copilot-privacy")).toContainText("模型服务");
  await expect(panel.getByTestId("copilot-answer")).toHaveCount(0);
  await ask(page, "这个工作区现在有什么？");

  await expect(panel.getByTestId("copilot-answer")).toBeVisible();
  await expect(panel.getByTestId("copilot-answer-scope")).toContainText("整个工作区");
  await expect(panel.getByTestId("copilot-segment")).toHaveCount(2);
  await expect(panel).toContainText("根据当前工作区的记录");
  await expect(panel.getByTestId("copilot-unsupported")).toContainText("无出处");
  await expect(panel.getByTestId("copilot-dropped")).toContainText("1 个无效的出处");
  await expect(panel.getByTestId("copilot-tools")).toContainText("项目");
  await panel.getByTestId("copilot-evidence").first().locator("summary").click();
  await expect(panel.locator('[data-testid="copilot-evidence-link"]:visible').first()).toBeVisible();

  await panel.locator('[data-testid="copilot-evidence-link"]:visible').first().click();
  await expect(page.getByRole("heading", { name: "Copilot lab", level: 1 })).toBeVisible();
  expect((await control(page, "/model-seen")).count).toBe(1);
});

test("E2: project page narrows the scope and follow-ups carry bounded history", async ({ page }) => {
  await control(page, "/model?mode=copilot");
  await signUp(page);
  await createProject(page, "Copilot project");

  const panel = page.getByTestId("copilot-panel");
  await expect(panel.getByTestId("copilot-scope")).toContainText("Copilot project");
  await ask(page, "这个项目有哪些任务？");
  await expect(panel.getByTestId("copilot-answer-scope")).toContainText("Copilot project");

  await panel.getByTestId("copilot-question").fill("刚才提到的内容能再说一次吗？");
  await panel.getByTestId("copilot-submit").click();
  await expect(panel.getByTestId("copilot-conversation")).toBeVisible();
  await expect(panel.getByTestId("copilot-conversation")).toContainText("本次对话（2 轮）");
  expect((await control(page, "/model-seen")).count).toBe(2);

  await panel.getByTestId("copilot-new").click();
  await expect(panel.getByTestId("copilot-answer")).toHaveCount(0);
});

test("E3: an empty workspace shows an empty state without calling the model", async ({ page }) => {
  await control(page, "/model?mode=copilot");
  await signUp(page);
  await page.goto("/");
  const before = (await control(page, "/model-seen")).count;

  const panel = await ask(page, "我的项目进展如何？");
  await expect(panel.getByTestId("copilot-empty")).toContainText("还没有可用的项目");
  await expect(panel.getByTestId("copilot-answer")).toBeVisible();
  expect((await control(page, "/model-seen")).count).toBe(before);
  const text = (await page.locator("body").innerText()).replaceAll("否则为 null", "").replaceAll("不补零，也不显示 NaN", "");
  expect(text).not.toMatch(/NaN|undefined|null/);
});

test("E4: a model failure shows a Chinese error with retry", async ({ page }) => {
  await control(page, "/model?mode=down");
  await signUp(page);
  await createProject(page, "Failing copilot");

  const panel = await ask(page, "这个项目进展如何？");
  await expect(panel.getByTestId("copilot-error")).toContainText("模型服务暂时不可用");
  await expect(
    panel.getByTestId("copilot-error").getByRole("button", { name: "重试" }),
  ).toBeVisible();
});
