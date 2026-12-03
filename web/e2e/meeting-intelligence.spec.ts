// Meeting transcript proposals and answer diagnosis (MEET-10, MEET-13), through the real UI and
// the local fake language model. The fake replies quote the fixed transcripts below verbatim.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

const CONTROL = process.env.E2E_CONTROL ?? "";

const TRANSCRIPT =
  "导师建议：先固定数据划分，再补消融实验。\n" +
  "实验任务：小王在下周五前整理数据集 v2。\n" +
  "研究决策：我们采用随机种子 42。\n" +
  "待讨论：是否需要加入外部对照？";

const QA_TRANSCRIPT =
  "问：你的方法在哪些数据集上验证过？\n" +
  "答：我们只在自建数据集上做实验，没有与公开基准比较。";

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

async function projectWithMeeting(page: Page, name: string): Promise<void> {
  await signUp(page);
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  const form = page.getByTestId("meeting-form");
  await form.getByLabel("标题", { exact: true }).fill("组会 A");
  await form.getByLabel(/开始时间/).fill("2030-06-01T09:30");
  await form.getByRole("button", { name: "登记组会" }).click();
  await expect(form.getByLabel("标题", { exact: true })).toHaveValue("");
  // The intelligence panel loads the meeting list on mount; refresh so it sees the new meeting.
  await page.reload();
  await expect(page.getByTestId("meeting-intelligence-panel")).toBeVisible();
  await page.getByTestId("meeting-intelligence-meeting").selectOption({ index: 1 });
}

const panel = (page: Page) => page.getByTestId("meeting-intelligence-panel");

test("MEET-10: quoted proposals are shown, then confirmed into a task and a decision", async ({
  page,
}) => {
  await control(page, "/model?mode=meeting_extract");
  await projectWithMeeting(page, "Meeting extraction");

  await panel(page).getByTestId("meeting-intelligence-transcript").fill(TRANSCRIPT);
  await panel(page).getByTestId("meeting-intelligence-extract").click();

  const result = panel(page).getByTestId("meeting-intelligence-extraction");
  await expect(result).toBeVisible();
  await expect(result.getByTestId("meeting-intelligence-extraction-warnings")).toContainText(
    "舍弃",
  );
  await expect(result.getByTestId("meeting-proposal-quote").first()).toContainText("原文：");

  const suggestions = result.getByTestId("meeting-proposals-advisor_suggestion");
  await expect(suggestions).toContainText("先固定数据划分，再补一组消融实验");
  await expect(suggestions).not.toContainText("记录中不存在的建议");

  const tasks = result.getByTestId("meeting-proposals-experiment_task");
  await expect(tasks).toContainText("整理数据集 v2");
  await expect(tasks.getByTestId("meeting-proposal-confirmation")).toContainText("小王");
  await expect(tasks.getByTestId("meeting-proposal-confirmation")).toContainText("下周五");

  const decisions = result.getByTestId("meeting-proposals-research_decision");
  await expect(decisions).toContainText("采用随机种子 42");

  // Apply the experiment task after confirming owner and due through the existing task API.
  const taskForm = tasks.getByTestId("meeting-task-apply");
  await taskForm.getByLabel("负责人（需确认）").selectOption({ label: "E2E User" });
  await taskForm.getByLabel("期限（需确认）").fill("2030-01-05");
  await taskForm.getByTestId("meeting-task-confirm").click();
  await expect(tasks.getByTestId("meeting-task-applied")).toContainText("已创建任务");

  await decisions.getByTestId("meeting-decision-confirm").click();
  await expect(decisions.getByTestId("meeting-decision-applied")).toContainText("已创建研究决策");

  // Reload: the task and decision now live in their normal panels, not in the analysis output.
  await page.reload();
  const taskRow = page.getByTestId("tasks-panel").getByTestId("task").filter({ hasText: "整理数据集 v2" });
  await expect(taskRow).toHaveCount(1);
  await expect(taskRow.getByTestId("task-due")).toContainText("2030-01-05");
  await expect(taskRow.getByTestId("task-assignee")).toContainText("E2E User");
  await expect(
    page.getByTestId("decisions-panel").getByTestId("decision-item").filter({ hasText: "采用随机种子 42" }),
  ).toHaveCount(1);
});

test("MEET-13: the rubric diagnosis carries evidence and an explicit AI-simulation label", async ({
  page,
}) => {
  await control(page, "/model?mode=meeting_diagnose");
  await projectWithMeeting(page, "Answer diagnosis");

  await panel(page).getByTestId("meeting-intelligence-transcript").fill(QA_TRANSCRIPT);
  await panel(page).getByTestId("meeting-intelligence-diagnose").click();

  const result = panel(page).getByTestId("meeting-intelligence-diagnosis");
  await expect(result).toBeVisible();
  const disclaimer = result.getByTestId("meeting-intelligence-disclaimer");
  await expect(disclaimer).toContainText("AI 模拟");
  await expect(disclaimer).toContainText("不代表任何真实导师");
  await expect(result.getByTestId("meeting-intelligence-rubric")).toContainText("meet-rubric-v1");

  const comparison = result.getByTestId("meeting-findings-missing_comparison");
  await expect(comparison).toContainText("缺失对照/证据");
  await expect(comparison.getByTestId("meeting-finding")).toHaveCount(1);
  await expect(comparison.getByTestId("meeting-finding-quote")).toContainText("没有与公开基准比较");
  await expect(comparison.getByTestId("meeting-finding-suggestion")).toContainText("公开基准");
  await expect(comparison.getByTestId("meeting-finding").getByText("严重")).toBeVisible();

  const completeness = result.getByTestId("meeting-findings-completeness");
  await expect(completeness.getByTestId("meeting-finding-quote")).toContainText("只在自建数据集上");
  await expect(completeness).toContainText("中等");

  // The unsupported quote is dropped and counted, never shown as evidence.
  await expect(result.getByTestId("meeting-intelligence-diagnosis-warnings")).toContainText("舍弃");
  await expect(result).not.toContainText("回答里没有这句话");
  await expect(result).not.toContainText("%");
});

test("MEET-10/13: empty results and a failing model keep the states distinct", async ({ page }) => {
  await control(page, "/model?mode=meeting_extract_empty");
  await projectWithMeeting(page, "Empty extraction");
  await panel(page).getByTestId("meeting-intelligence-transcript").fill(TRANSCRIPT);
  await panel(page).getByTestId("meeting-intelligence-extract").click();
  await expect(panel(page).getByTestId("meeting-intelligence-no-items")).toContainText(
    "没有找到带原文引用的提议",
  );

  await control(page, "/model?mode=down");
  await panel(page).getByTestId("meeting-intelligence-diagnose").click();
  await expect(panel(page).getByTestId("meeting-intelligence-diagnose-error")).toContainText(
    "模型服务暂时不可用",
  );
  await expect(panel(page).getByTestId("meeting-intelligence-diagnosis")).toHaveCount(0);
});
