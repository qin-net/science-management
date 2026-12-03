// BRAIN-11..14: deterministic conflicts and server-verified cross-paper candidates.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const CONTROL = process.env.E2E_CONTROL ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function control(page: Page, route: string) {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
}

async function openProject(page: Page, name: string) {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Conflict E2E User");
  await page.getByLabel("邮箱").fill(`conflicts-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return new URL(page.url()).pathname.split("/").pop() ?? "";
}

async function seedMismatch(page: Page, projectId: string) {
  const list = await page.request.get(`/api/v1/projects/${projectId}/papers?limit=50`);
  expect(list.ok()).toBeTruthy();
  const papers = (await list.json()).items as { id: string }[];
  expect(papers.length).toBeGreaterThanOrEqual(1);

  const question = await page.request.post(
    `/api/v1/projects/${projectId}/research-questions`,
    { data: { question: "结果是否一致？" } },
  );
  expect(question.ok()).toBeTruthy();
  const questionId = (await question.json()).id as string;

  const run = await page.request.post(
    `/api/v1/projects/${projectId}/experiment-runs`,
    {
      data: {
        title: "Seed run",
        commit: "a".repeat(40),
        dataset_version: "eval-v1",
        environment: "CPU · Python 3.12",
        seed: 0,
        parameters: "batch=4",
        result: "observed",
        outcome: "completed",
        metrics: [{ name: "准确率", unit: "%", value: 88.0 }],
      },
    },
  );
  expect(run.ok()).toBeTruthy();

  const manuscript = await page.request.put(
    `/api/v1/projects/${projectId}/research-questions/${questionId}/manuscript`,
    {
      data: {
        title: "结果章节",
        outline: "大纲",
        draft: "准确率 91.5%，显著优于基线。\n该方法在全部数据集上证明我们的结论始终成立。",
        citations: [],
        expected_version: 0,
      },
    },
  );
  expect(manuscript.ok()).toBeTruthy();
}

test("BRAIN-13/14: a seeded manuscript and run show mismatch and missing citations", async ({
  page,
}) => {
  const projectId = await openProject(page, "Conflict fixture");
  await page.getByTestId("upload-input").setInputFiles([fixture("multipage.pdf")]);
  await expect(
    page.getByTestId("paper-row").locator('[data-status="succeeded"]'),
  ).toHaveCount(1);
  await seedMismatch(page, projectId);
  await page.reload();

  const panel = page.getByRole("region", { name: "矛盾与证据检查" });
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("conflicts-summary")).toContainText("稿件与数据");
  const mismatch = panel.getByTestId("conflict-finding").filter({ hasText: "准确率" }).first();
  await expect(mismatch).toBeVisible();
  await expect(mismatch).toContainText("不一致");
  await expect(mismatch.getByTestId("conflict-why")).toContainText("为什么不确定");
  await expect(
    panel.getByTestId("conflict-finding").filter({ hasText: "断言没有引用任何来源" }).first(),
  ).toBeVisible();
  await expect(panel.getByText("已登记记录").first()).toBeVisible();
});

test("BRAIN-11: candidates show pending-review uncertainty and drop invented quotes", async ({
  page,
}) => {
  await control(page, "/model?mode=conflicts");
  const projectId = await openProject(page, "Conflict candidates");
  await page.getByTestId("upload-input").setInputFiles([
    fixture("multipage.pdf"),
    fixture("outline.pdf"),
  ]);
  await expect(
    page.getByTestId("paper-row").locator('[data-status="succeeded"]'),
  ).toHaveCount(2);

  const panel = page.getByRole("region", { name: "矛盾与证据检查" });
  await expect(panel.getByTestId("conflict-paper")).toHaveCount(2);
  await panel.getByTestId("conflict-paper").nth(0).check();
  await panel.getByTestId("conflict-paper").nth(1).check();
  await panel.getByTestId("conflict-candidates-run").click();

  const result = panel.getByTestId("conflict-candidate-result");
  await expect(result).toBeVisible();
  await expect(panel.getByTestId("conflict-candidate")).toHaveCount(1);
  const candidate = panel.getByTestId("conflict-candidate").first();
  await expect(candidate).toContainText("待人工确认");
  await expect(candidate).toContainText("候选，不是事实");
  await expect(candidate.getByTestId("conflict-candidate-why")).toContainText("为什么不确定");
  await expect(panel.getByTestId("conflict-candidate-dropped")).toContainText("引文 1 条");
  await expect(panel.getByTestId("conflict-candidate-dropped")).toContainText("候选 1 条");
  await expect(candidate.getByRole("link").first()).toHaveAttribute(
    "href",
    new RegExp(`/projects/${projectId}/papers/`),
  );
});

test("BRAIN-11..14: an empty project and a model failure show explicit states", async ({
  page,
}) => {
  await control(page, "/model?mode=conflicts");
  const projectId = await openProject(page, "Conflict empty");
  const panel = page.getByRole("region", { name: "矛盾与证据检查" });
  await expect(panel.getByTestId("conflicts-empty")).toContainText("项目还没有稿件");
  await expect(panel.getByTestId("conflict-candidates-empty")).toContainText("至少需要 2 篇");

  await page.getByTestId("upload-input").setInputFiles([
    fixture("multipage.pdf"),
    fixture("outline.pdf"),
  ]);
  await expect(
    page.getByTestId("paper-row").locator('[data-status="succeeded"]'),
  ).toHaveCount(2);
  await page.reload();
  await expect(panel.getByTestId("conflict-paper")).toHaveCount(2);

  await control(page, "/model?mode=down");
  await panel.getByTestId("conflict-paper").nth(0).check();
  await panel.getByTestId("conflict-paper").nth(1).check();
  await panel.getByTestId("conflict-candidates-run").click();
  await expect(panel.getByRole("alert")).toContainText("模型服务暂时不可用");
  await expect(panel.getByTestId("conflict-candidate-result")).toHaveCount(0);
});
