// Rule-derived next steps on the home page (specs/home-next-steps.md, V1-V2).
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

test.use({ timezoneId: "Asia/Shanghai", locale: "zh-CN" });

async function signUp(page: Page): Promise<void> {
  const email = `e2e-${randomUUID()}@example.com`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Next steps tester");
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

async function createProject(page: Page, name: string): Promise<string> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return new URL(page.url()).pathname;
}

function utcDay(offset: number): string {
  const date = new Date();
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0, 10);
}

function utcAfter(minutes: number): string {
  return new Date(Date.now() + minutes * 60_000).toISOString();
}

test("V1: an overdue task, a blocked task, a milestone and a deadline are ranked with working links", async ({
  page,
}) => {
  await signUp(page);
  const project = await createProject(page, "Next steps lab");
  const tasks = `/api/v1${project}/tasks`;
  const milestones = `/api/v1${project}/milestones`;
  const submissions = `/api/v1${project}/submissions`;

  const overdue = await page.request.post(tasks, {
    data: { title: "Overdue draft", due_date: utcDay(-1) },
  });
  expect(overdue.status()).toBe(201);
  const prerequisite = await page.request.post(tasks, { data: { title: "Collect data" } });
  expect(prerequisite.status()).toBe(201);
  const blocked = await page.request.post(tasks, {
    data: { title: "Blocked analysis", dependency_ids: [(await prerequisite.json()).id] },
  });
  expect(blocked.status()).toBe(201);
  const gate = await page.request.post(milestones, {
    data: { title: "Pilot gate", criteria: "Two signed runs match.", due_date: utcDay(7) },
  });
  expect(gate.status()).toBe(201);
  const deadline = await page.request.post(submissions, {
    data: {
      venue: "NeurIPS 2030",
      deadline_at: utcAfter(3 * 1440),
      timezone: "Asia/Shanghai",
      date_source: "https://example.org/cfp",
    },
  });
  expect(deadline.status()).toBe(201);

  await page.goto("/");
  const panel = page.getByTestId("next-steps");
  await expect(panel.getByTestId("next-step")).toHaveCount(4);
  await expect(panel).toContainText("Overdue draft");
  await expect(panel).toContainText("Blocked analysis");
  await expect(panel).toContainText("Pilot gate");
  await expect(panel).toContainText("NeurIPS 2030");

  const rows = panel.getByTestId("next-step");
  await expect(rows.first()).toContainText("Overdue draft");
  await expect(rows.first()).toHaveAttribute("data-priority", "high");
  const priorities = await rows.evaluateAll((nodes) =>
    nodes.map((node) => node.getAttribute("data-priority")),
  );
  expect(priorities).toEqual(["high", "high", "high", "medium"]);

  const hrefs = await panel
    .getByTestId("next-step-title")
    .evaluateAll((nodes) => nodes.map((node) => node.getAttribute("href")));
  for (const href of hrefs) {
    expect(href).toMatch(
      /^\/projects\/[0-9a-f-]+(#milestones|#project-questions|#project-papers)?$/,
    );
  }
  const text = await panel.innerText();
  expect(text).not.toMatch(/NaN|undefined|null/);

  await panel.getByTestId("next-step-title").first().click();
  await expect(page.getByRole("heading", { name: "Next steps lab", level: 1 })).toBeVisible();
});

test("V2: a workspace with nothing actionable shows the explicit empty message", async ({ page }) => {
  await signUp(page);
  await page.goto("/");
  const panel = page.getByTestId("next-steps");
  await expect(panel.getByTestId("next-steps-empty")).toHaveText("没有需要立刻处理的事项");
  await expect(panel.getByTestId("next-step")).toHaveCount(0);
  expect(await panel.innerText()).not.toMatch(/NaN|undefined|null/);
});
