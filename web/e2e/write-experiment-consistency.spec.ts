import { randomUUID } from "node:crypto";

import { expect, test } from "@playwright/test";

test("WRITE-10 shows table/number mismatches and keeps confirmation in localStorage", async ({
  page,
}) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Consistency tester");
  await page.getByLabel("邮箱").fill(`consistency-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Consistency fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Consistency fixture" }).first().click();

  const runs = page.getByRole("region", { name: "实验运行记录" });
  await runs.getByRole("button", { name: "登记外部实验" }).click();
  await runs.getByLabel("实验名称").fill("Ours");
  await runs.getByLabel("Git 提交").fill("a".repeat(40));
  await runs.getByRole("textbox", { name: "数据版本", exact: true }).fill("eval-v1");
  await runs.getByLabel("环境", { exact: true }).fill("Python CPU");
  await runs.getByLabel("随机种子").fill("0");
  await runs.getByLabel("结果或失败说明").fill("Observed outside ResearchOS");
  await runs.getByRole("button", { name: "添加指标" }).click();
  await runs.getByLabel("指标名称 1").fill("准确率");
  await runs.getByLabel("指标单位 1").fill("%");
  await runs.getByLabel("指标数值 1").fill("87.5");
  await runs.getByRole("button", { name: "保存实验记录" }).click();
  await expect(runs.getByText("Observed outside ResearchOS")).toBeVisible();

  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "新建研究问题" }).click();
  await questions.getByLabel("问题", { exact: true }).fill("Do the numbers match?");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();

  const writing = questions.getByRole("region", { name: "写作工作区" });
  await writing.getByRole("button", { name: "新建稿件" }).click();
  await writing.getByLabel("稿件标题").fill("Results");
  await writing.getByLabel("大纲", { exact: true }).fill("研究大纲");
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill(
    "# 结果\n准确率 90.0%。\n正文引用了图 3。\n"
      + "表 1：主要结果\n| 方法 | 准确率 (%) |\n| --- | --- |\n| Ours | 90.0 |",
  );
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();

  const panel = page.getByRole("region", { name: "实验数据一致性" });
  await expect(panel).toHaveAttribute("data-version", "1");
  await panel.getByTestId("experiment-consistency-run").click();
  await expect(panel.getByTestId("experiment-consistency-summary")).toContainText("表格");
  const findings = panel.getByTestId("experiment-consistency-finding");
  await expect(findings.filter({ hasText: "表格" }).first()).toBeVisible();
  await expect(panel.getByTestId("experiment-consistency-table-cell")).toContainText("Ours");
  await expect(
    findings.filter({ hasText: "正文引用了图 3" }).first(),
  ).toBeVisible();
  await expect(panel.getByTestId("experiment-consistency-coverage")).toContainText("图表编号");

  const triage = panel.getByTestId("experiment-consistency-triage").first();
  await triage.selectOption("confirmed");
  await expect(triage).toHaveValue("confirmed");
  await expect(panel.getByTestId("experiment-consistency-triage-note")).toContainText(
    "只保存在此浏览器",
  );

  await page.reload();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
  const reloaded = page.getByRole("region", { name: "实验数据一致性" });
  await expect(reloaded.getByTestId("experiment-consistency-triage").first()).toHaveValue(
    "confirmed",
  );
});
