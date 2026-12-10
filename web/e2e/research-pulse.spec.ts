// HOME-13 Research Pulse on the home page (specs/research-pulse.md, P1-P2).
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

test.use({ timezoneId: "Asia/Shanghai", locale: "zh-CN" });

const CONTROL = process.env.E2E_CONTROL ?? "";

async function control(page: Page, route: string): Promise<void> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
}

async function signUp(page: Page): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Pulse tester");
  await page.getByLabel("邮箱").fill(`pulse-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

function utcDay(offset: number): string {
  const value = new Date();
  value.setUTCDate(value.getUTCDate() + offset);
  return value.toISOString().slice(0, 10);
}

async function seedPulse(page: Page): Promise<{ workspaceId: string; projectId: string }> {
  const workspaces = await (await page.request.get("/api/v1/workspaces")).json();
  const workspaceId = workspaces[0].id as string;
  const projectResponse = await page.request.post(
    `/api/v1/workspaces/${workspaceId}/projects`,
    { data: { name: "Pulse lab" } },
  );
  expect(projectResponse.status()).toBe(201);
  const projectId = (await projectResponse.json()).id as string;

  for (let index = 0; index < 2; index += 1) {
    const failure = await page.request.post(
      `/api/v1/projects/${projectId}/experiment-runs`,
      {
        data: {
          title: `失败运行 ${index + 1}`,
          commit: "a".repeat(40),
          dataset_version: "v1",
          environment: "Python 3.12",
          seed: 0,
          parameters: "batch=4",
          result: "Recorded failure.",
          outcome: "failed",
        },
      },
    );
    expect(failure.status()).toBe(201);
  }

  expect(
    (
      await page.request.post(`/api/v1/projects/${projectId}/tasks`, {
        data: { title: "逾期任务", due_date: utcDay(-1) },
      })
    ).status(),
  ).toBe(201);
  expect(
    (
      await page.request.post(`/api/v1/projects/${projectId}/milestones`, {
        data: {
          title: "逾期里程碑",
          criteria: "A verifiable criterion.",
          due_date: utcDay(-1),
        },
      })
    ).status(),
  ).toBe(201);
  expect(
    (
      await page.request.post(`/api/v1/projects/${projectId}/submissions`, {
        data: {
          venue: "测试会议",
          deadline_at: new Date(Date.now() + 7 * 24 * 60 * 60 * 1000).toISOString(),
          timezone: "UTC",
          date_source: "e2e",
        },
      })
    ).status(),
  ).toBe(201);
  return { workspaceId, projectId };
}

test("P1: seeded failures and overdue items appear with evidence, AI label and session feedback", async ({
  page,
}) => {
  await signUp(page);
  const { workspaceId, projectId } = await seedPulse(page);
  await page.goto("/analysis");

  const panel = page.getByTestId("research-pulse");
  await expect(panel).toBeVisible();
  const items = panel.getByTestId("pulse-item");
  await expect(items).toHaveCount(4);

  for (const rule of [
    "overdue_milestones",
    "overdue_tasks",
    "repeated_experiment_failures",
    "submission_due_soon",
  ]) {
    const row = panel.locator(`[data-testid="pulse-item"][data-rule="${rule}"]`);
    await expect(row).toHaveCount(1);
    await expect(row).toHaveAttribute("data-severity", "warning");
  }

  const evidenceLinks = panel.getByTestId("pulse-evidence").locator("a");
  await expect(evidenceLinks.first()).toBeVisible();
  const hrefs = await evidenceLinks.evaluateAll((nodes) =>
    nodes.map((node) => node.getAttribute("href")),
  );
  for (const href of hrefs) {
    expect(href).toMatch(
      new RegExp(`^/projects/${projectId}#(tasks|milestones|project-submissions|project-experiments)$`),
    );
  }
  const text = await panel.innerText();
  expect(text).not.toMatch(/NaN|undefined|null/);
  await expect(panel.getByTestId("pulse-note")).toContainText("仅保存在当前浏览器会话");

  // The optional explanation is labelled AI 解释 only when the model answered.
  await control(page, "/model?mode=pulse");
  await items.first().getByTestId("pulse-explain").click();
  const explanation = items.first().getByTestId("pulse-explanation");
  await expect(explanation).toBeVisible();
  await expect(explanation).toHaveAttribute("data-source", "model");
  await expect(explanation).toContainText("AI 解释");
  await expect(explanation).toContainText("可能与");
  await expect(explanation).toContainText("仍需人工核实");

  // Feedback is session-only and never changes what the API returns.
  await items.first().getByTestId("pulse-feedback-helpful").click();
  await expect(items.first().getByTestId("pulse-feedback-state")).toContainText("已标记有帮助");
  await items.first().getByTestId("pulse-feedback-unhelpful").click();
  await expect(items.first().getByTestId("pulse-feedback-state")).toContainText("已标记没帮助");

  await page.reload();
  await expect(items.first().getByTestId("pulse-feedback-state")).toContainText("已标记没帮助");
  const api = await (await page.request.get(`/api/v1/workspaces/${workspaceId}/research-pulse`))
    .json();
  expect(api.items).toHaveLength(4);
  expect(api.items[0].evidence.length).toBeGreaterThan(0);

  await items.first().getByTestId("pulse-feedback-dismiss").click();
  await expect(items).toHaveCount(3);
  await expect(panel.getByTestId("pulse-note")).toBeVisible();
});

test("P2: empty workspaces and quiet projects say so explicitly", async ({ page }) => {
  await signUp(page);
  await page.goto("/analysis");
  const panel = page.getByTestId("research-pulse");
  await expect(panel.getByTestId("pulse-empty")).toHaveText(
    "没有进行中的项目，暂无可计算的提醒。",
  );
  await expect(panel.getByTestId("pulse-item")).toHaveCount(0);

  const workspaces = await (await page.request.get("/api/v1/workspaces")).json();
  expect(
    (
      await page.request.post(`/api/v1/workspaces/${workspaces[0].id}/projects`, {
        data: { name: "Quiet project" },
      })
    ).status(),
  ).toBe(201);
  await page.reload();
  await expect(panel.getByTestId("pulse-empty")).toHaveText(
    "规则没有发现需要提醒的风险信号。",
  );
  await expect(panel.getByTestId("pulse-item")).toHaveCount(0);
  expect(await panel.innerText()).not.toMatch(/NaN|undefined|null/);
});
