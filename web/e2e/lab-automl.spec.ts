// LAB-14..17 through the real UI: bounded study, injected readings, Pareto chart,
// AutoML candidates, active-learning queue and budget alerts.
import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

test("LAB-14..17 records a bounded study without inventing results", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("AutoML tester");
  await page.getByLabel("邮箱").fill(`automl-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("AutoML fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "AutoML fixture" }).first().click();

  const panel = page.getByRole("region", { name: "AutoML 与超参搜索" });
  const form = panel.getByTestId("lab-study-form");
  await form.getByLabel("研究名称").fill("E2E 搜索");
  await form.getByLabel("搜索引擎").selectOption({ label: "确定性回退" });
  await form.getByLabel("最大试验次数").fill("1");
  await form.getByRole("button", { name: "添加目标" }).click();
  await form.getByLabel("目标名称 2").fill("cost");
  await form.getByLabel("指标名称 2").fill("Cost");
  await form.getByLabel("指标单位 2").fill("s");
  await form.getByLabel("目标方向 2").selectOption({ label: "最小化" });
  await form.getByRole("button", { name: "创建搜索研究" }).click();

  const detail = panel.getByRole("region", { name: "搜索研究详情" });
  await expect(detail.getByRole("heading", { name: "E2E 搜索" })).toBeVisible();
  await expect(detail.getByTestId("lab-engine")).toContainText("确定性回退");
  await expect(detail.getByText("搜索空间不合法")).toHaveCount(0);

  const trial = detail.getByTestId("lab-trial-form");
  await trial.getByLabel(/参数 lr/).fill("0.1");
  await trial.getByLabel(/目标 accuracy/).fill("80");
  await trial.getByLabel(/目标 cost/).fill("4");
  await trial.getByLabel("本次运行时长（秒）").fill("8");
  await trial.getByLabel("本次 Token").fill("90");
  await trial.getByLabel("本次 GPU 秒").fill("4");
  await trial.getByRole("button", { name: "登记已测试验" }).click();

  const table = detail.getByTestId("lab-trial-table");
  await expect(table.getByText("accuracy=80")).toBeVisible();
  await expect(table.getByText("cost=4")).toBeVisible();
  await expect(table.getByText("请求读数")).toBeVisible();
  const analysis = detail.getByTestId("lab-analysis");
  await expect(analysis).toContainText("本轮分析：确定性回退");
  await expect(analysis).toContainText("建议下一组参数");
  const chart = detail.getByRole("img", { name: /Pareto 前沿图/ });
  await expect(chart).toBeVisible();
  await expect(chart.locator("svg")).toHaveCount(1);
  await expect(detail.getByText(/前沿试验：1/)).toBeVisible();
  await expect(detail.getByText(/最优试验：1/)).toBeVisible();

  const alerts = detail.getByTestId("lab-alerts");
  await expect(alerts).toContainText("试验次数已使用 1/1（100%），达到上限阈值");
  await expect(alerts).toContainText("预警");

  // The second write is denied before it is recorded.
  await trial.getByLabel(/参数 lr/).fill("0.2");
  await trial.getByLabel(/目标 accuracy/).fill("90");
  await trial.getByLabel(/目标 cost/).fill("3");
  await trial.getByRole("button", { name: "登记已测试验" }).click();
  await expect(trial.getByRole("alert")).toContainText("已超过该研究的预算上限");
  await expect(table.getByTestId("lab-trial-row")).toHaveCount(1);

  const automl = detail.getByRole("region", { name: "AutoML 候选配置" });
  await automl.getByRole("button", { name: "生成候选配置" }).click();
  await expect(automl.getByText(/逻辑回归（logistic_regression）/)).toBeVisible();
  await expect(automl.getByText("已训练：否")).toBeVisible();
  await expect(automl.getByText(/未执行/).first()).toBeVisible();

  const active = detail.getByRole("region", { name: "主动学习队列" });
  await active.getByRole("button", { name: "生成队列" }).click();
  const rows = active.getByTestId("lab-active-row");
  await expect(rows).toHaveCount(3);
  await expect(rows.first()).toContainText("a");
  await expect(rows.first()).toContainText("高不确定性");
  await expect(rows.first()).toContainText("启发式");

  await page.reload();
  await expect(detail.getByTestId("lab-trial-table").getByText("accuracy=80")).toBeVisible();
  await expect(detail.getByTestId("lab-alerts")).toContainText("达到上限阈值");
});
