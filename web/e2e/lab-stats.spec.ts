import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

test("LAB-13 adds a statistical comparison table with explicit warnings", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Statistics tester");
  await page.getByLabel("邮箱").fill(`stats-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Statistics fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Statistics fixture" }).first().click();
  const panel = page.getByRole("region", { name: "实验运行记录" });

  async function record(title: string, commit: string, value: string) {
    await panel.getByRole("button", { name: "登记外部实验" }).click();
    await panel.getByLabel("实验名称").fill(title);
    await panel.getByLabel("Git 提交").fill(commit.repeat(40));
    await panel.getByRole("textbox", { name: "数据版本", exact: true }).fill("frozen sample v1");
    await panel.getByLabel("环境", { exact: true }).fill("Python CPU");
    await panel.getByLabel("随机种子").fill("0");
    await panel.getByLabel("结果或失败说明").fill("Observed outside ResearchOS");
    await panel.getByRole("button", { name: "添加指标" }).click();
    await panel.getByLabel("指标名称 1").fill("Accuracy");
    await panel.getByLabel("指标单位 1").fill("%");
    await panel.getByLabel("指标数值 1").fill(value);
    await panel.getByRole("button", { name: "保存实验记录" }).click();
    await expect(panel.getByText(title, { exact: true })).toBeVisible();
  }

  await record("Baseline run", "a", "80");
  await record("Candidate run", "b", "87");

  const comparison = panel.getByRole("region", { name: "实验对比" });
  for (const [name, title] of [["基线实验", "Baseline run"], ["对比实验", "Candidate run"]] as const) {
    const select = comparison.getByRole("combobox", { name });
    const id = await select.getByRole("option", { name: new RegExp(title) }).getAttribute("value");
    if (!id) throw new Error("run not available");
    await select.selectOption(id);
  }
  await comparison.getByRole("button", { name: "比较指标" }).click();

  const stats = comparison.getByRole("region", { name: "统计检验" });
  const table = stats.getByTestId("experiment-stats");
  await expect(table).toBeVisible();
  const row = table.getByTestId("experiment-stats-row").filter({ hasText: "Accuracy" });
  await expect(row).toHaveCount(1);
  const cells = row.getByRole("cell");
  // Baseline n, candidate n, baseline mean±sd, candidate mean±sd, difference, CI, p, effect,
  // warnings. With one run per side only the descriptive difference is trustworthy.
  await expect(cells.nth(0)).toHaveText("1");
  await expect(cells.nth(1)).toHaveText("1");
  await expect(cells.nth(2)).toHaveText("80");
  await expect(cells.nth(3)).toHaveText("87");
  await expect(cells.nth(4)).toHaveText("7");
  await expect(cells.nth(5)).toHaveText("—");
  await expect(cells.nth(6)).toHaveText("—");
  await expect(cells.nth(7)).toHaveText("—");
  await expect(row).toContainText("样本量不足，仅描述");
  // With no computable p-values there is nothing to adjust, so the top-level warning stays empty
  // rather than claiming a correction that never happened.
  await expect(stats.getByTestId("experiment-stats-warnings")).toHaveText("警告：");

  // The rank-based method is selectable; n=1 still yields no fabricated p-value.
  await stats.getByRole("combobox", { name: "检验方法" }).selectOption("mann_whitney");
  await expect(table).toBeVisible();
  await expect(table.getByRole("columnheader", { name: /Mann–Whitney/ })).toBeVisible();
  await expect(row).toContainText("样本量不足，仅描述");

  // The existing metric chart and exact-value table are not replaced by the statistics table.
  await expect(comparison.getByRole("region", { name: "指标对比图" })).toBeVisible();
  const compareTable = comparison.locator("table").first();
  await expect(compareTable.getByRole("row").filter({ hasText: "Accuracy" })
    .getByRole("cell")).toHaveText(["%", "80", "87", "7"]);
});
