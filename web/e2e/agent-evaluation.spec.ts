// AUDIT-09: frozen datasets, explicit results, deterministic report and run comparison.
import { randomUUID } from "node:crypto";

import { expect, type Locator, type Page, test } from "@playwright/test";

async function signUpAndOpenProject(page: Page): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Agent evaluation");
  await page.getByLabel("邮箱").fill(`agent-eval-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  const name = "Agent evaluation fixture";
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
}

async function submitResult(panel: Locator, model: string): Promise<void> {
  await panel.getByLabel("观察输出").fill("没有找到可引用的答案。");
  await panel.getByLabel("声称无答案").check();
  await panel.getByLabel("延迟（毫秒）").fill("100");
  await panel.getByLabel("Token").fill("10");
  await panel.getByLabel("费用").fill("0.001");
  await panel.getByRole("button", { name: "提交结果" }).click();
  await expect(panel.getByTestId("agent-eval-notice")).toContainText("结果已显式提交");
  await expect(panel.getByTestId("agent-eval-run-detail")).toContainText(model);
}

test("AUDIT-09: freeze a dataset, submit results, report and compare", async ({ page }) => {
  await signUpAndOpenProject(page);

  const panel = page.getByRole("region", { name: "Agent 评测" });
  await expect(panel).toBeVisible();

  await panel.getByLabel("数据集名称").fill("Retrieval evaluation");
  await panel.getByLabel("评测任务").selectOption("retrieval_qa");
  await panel.getByLabel(/用例 JSON/).fill(
    JSON.stringify(
      [
        {
          case_key: "q1",
          question: "论文是否报告了尚未公开的秘密结果？",
          no_answer: true,
        },
      ],
      null,
      2,
    ),
  );
  await panel.getByRole("button", { name: "创建数据集" }).click();
  await expect(panel.getByTestId("agent-eval-dataset-detail")).toContainText("冻结修订 v1");
  await expect(panel.getByTestId("agent-eval-case")).toContainText("q1");

  await panel.getByRole("button", { name: "创建评测运行" }).click();
  await expect(panel.getByTestId("agent-eval-run-detail")).toBeVisible();
  await submitResult(panel, "model-a");

  await panel.getByTestId("agent-eval-run-detail").getByRole("button", { name: "查看报告" }).click();
  const report = panel.getByTestId("agent-eval-report");
  await expect(report).toBeVisible();
  await expect(report).toContainText("样本数 1");
  await expect(report).toContainText("不含综合质量分或验收概率");
  const trace = report.getByTestId("agent-eval-trace-status");
  await expect(trace).toHaveAttribute("data-status", "configured_not_sent");
  await expect(trace).toContainText("已配置但未上传");
  await expect(report.getByTestId("agent-eval-report-case")).toContainText("q1");

  // A second explicit run with the same frozen revision and the same submitted case set.
  await panel.getByLabel("模型名称").fill("model-b");
  await panel.getByRole("button", { name: "创建评测运行" }).click();
  await submitResult(panel, "model-b");

  const compareForm = panel.getByTestId("agent-eval-compare-form");
  await expect(compareForm).toBeVisible();
  const baseline = compareForm.getByLabel("基线运行");
  const baselineValue = await baseline
    .locator("option")
    .filter({ hasText: "model-a" })
    .getAttribute("value");
  expect(baselineValue).toBeTruthy();
  await baseline.selectOption(baselineValue!);
  const candidate = compareForm.getByLabel("候选运行");
  const candidateValue = await candidate
    .locator("option")
    .filter({ hasText: "model-b" })
    .getAttribute("value");
  expect(candidateValue).toBeTruthy();
  await candidate.selectOption(candidateValue!);
  await compareForm.getByRole("button", { name: "比较运行" }).click();

  const verdict = compareForm.getByTestId("agent-eval-verdict");
  await expect(verdict).toHaveAttribute("data-verdict", "no_quality_gain");
  await expect(verdict).toContainText("质量未下降");
  await expect(compareForm.getByTestId("agent-eval-compare-trace")).toHaveAttribute(
    "data-status",
    "configured_not_sent",
  );
});
