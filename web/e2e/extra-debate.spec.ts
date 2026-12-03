// Research debate (specs/extra-debate.md, EXTRA-07), through the project page against the local
// fake model. No real model API is used.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

const CONTROL = process.env.E2E_CONTROL ?? "";

async function control(page: Page, route: string): Promise<void> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
}

async function signUpAndOpenProject(page: Page, name: string): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Debate tester");
  await page.getByLabel("邮箱").fill(`debate-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
}

async function addProjectNote(page: Page, body: string): Promise<void> {
  const notes = page.getByTestId("notes-panel");
  await notes.getByLabel("笔记内容").fill(body);
  await notes.getByRole("button", { name: "添加项目笔记" }).click();
  await expect(notes.getByTestId("note")).toContainText(body);
}

async function startDebate(page: Page, question: string): Promise<void> {
  await page.getByTestId("debate-question").fill(question);
  await page.getByTestId("debate-submit").click();
}

test("E1: a Chinese debate with three roles, evidence links and dropped citations", async ({
  page,
}) => {
  await control(page, "/model?mode=debate");
  await signUpAndOpenProject(page, "Debate fixture");
  await addProjectNote(page, "Marker claim: treatment increases the score in the pilot.");

  const panel = page.getByTestId("debate-panel");
  await expect(panel.getByTestId("debate-disclaimer")).toContainText(
    "AI 模拟辩论，非真实同行评审",
  );
  await startDebate(page, "Treatment increases the score?");

  const result = panel.getByTestId("debate-result");
  await expect(result).toBeVisible();
  await expect(result).toHaveAttribute("data-turns", "3");
  await expect(panel.getByTestId("debate-turn")).toHaveCount(3);
  await expect(panel.getByTestId("debate-turn-role").nth(0)).toHaveText("提议者");
  await expect(panel.getByTestId("debate-turn-role").nth(1)).toHaveText("质疑者");
  await expect(panel.getByTestId("debate-turn-role").nth(2)).toHaveText("综合者");
  await expect(panel.getByTestId("debate-turn-uncertainty")).toHaveCount(3);
  await expect(panel.getByTestId("debate-turn-uncertainty").first()).toContainText("模型自评");

  const links = panel.getByTestId("debate-evidence");
  await expect(links.first()).toContainText("Marker claim");
  await expect(links.first()).toHaveAttribute("href", /#notes$/);
  await expect(panel.getByTestId("debate-dropped")).toContainText("共丢弃 3 条");
  await expect(panel.getByTestId("debate-open-questions").first()).toContainText("仍待确认");
  await expect(panel.getByTestId("debate-sources")).toContainText("笔记");
});

test("E2: a project without evidence shows the Chinese empty state", async ({ page }) => {
  await control(page, "/model?mode=debate");
  await signUpAndOpenProject(page, "Debate empty fixture");

  const panel = page.getByTestId("debate-panel");
  await startDebate(page, "Is there anything to debate?");

  await expect(panel.getByTestId("debate-empty")).toContainText("还没有可用于辩论");
  await expect(panel.getByTestId("debate-result")).toHaveCount(0);
});

test("E3: a failing model shows a Chinese error and retry succeeds", async ({ page }) => {
  await signUpAndOpenProject(page, "Debate retry fixture");
  await addProjectNote(page, "Marker claim: treatment increases the score in the pilot.");

  await control(page, "/model?mode=down");
  await startDebate(page, "Treatment increases the score?");

  const panel = page.getByTestId("debate-panel");
  await expect(panel.getByTestId("debate-error")).toContainText("模型服务暂时不可用");
  await expect(panel.getByTestId("debate-result")).toHaveCount(0);

  await control(page, "/model?mode=debate");
  await panel.getByTestId("debate-error").getByRole("button", { name: "重试" }).click();
  await expect(panel.getByTestId("debate-turn")).toHaveCount(3);
});
