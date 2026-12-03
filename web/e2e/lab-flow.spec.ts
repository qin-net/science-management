import { randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

async function connect(
  page: Page,
  source: string,
  sourcePort: string,
  target: string,
  targetPort: string,
) {
  await page.getByLabel("源节点").selectOption(source);
  await page.getByLabel("源端口").selectOption(sourcePort);
  await page.getByLabel("目标节点").selectOption(target);
  await page.getByLabel("目标端口").selectOption(targetPort);
  await page.getByRole("button", { name: "连接端口" }).click();
}

test("LAB-22 saves a React Flow DAG version, rejects a cycle and compiles to an explicit unavailable runner", async ({
  page,
}) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Lab flow tester");
  await page.getByLabel("邮箱").fill(`lab-flow-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Experiment flow fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Experiment flow fixture" }).first().click();

  const panel = page.getByRole("region", { name: "实验流程 DAG" });
  await expect(panel).toBeVisible();
  await expect(panel.getByText(/还没有节点/)).toBeVisible();

  for (const kind of ["数据集", "预处理", "训练", "评价", "统计", "图表"]) {
    await panel.getByRole("button", { name: `添加${kind}节点` }).click();
  }
  await expect(panel.getByText("6 个节点 · 0 条连线")).toBeVisible();

  for (const field of ["数据源", "处理方法", "模型", "指标", "检验方法", "图表类型"]) {
    const key = {
      数据源: "dataset_1",
      处理方法: "preprocess_1",
      模型: "train_1",
      指标: "evaluate_1",
      检验方法: "statistics_1",
      图表类型: "chart_1",
    }[field];
    await panel.getByLabel("编辑节点").selectOption(key!);
    await panel.getByLabel(new RegExp(`${field}（必填）`)).fill(`e2e-${field}`);
  }

  await connect(page, "dataset_1", "dataset", "preprocess_1", "data");
  await connect(page, "preprocess_1", "data", "train_1", "data");
  await connect(page, "dataset_1", "dataset", "evaluate_1", "data");
  await connect(page, "train_1", "model", "evaluate_1", "model");
  await connect(page, "evaluate_1", "metrics", "statistics_1", "metrics");
  await connect(page, "statistics_1", "report", "chart_1", "report");
  await expect(panel.getByTestId("flow-connect-feedback")).toHaveCount(0);
  await expect(panel.getByTestId("flow-valid")).toContainText("结构校验通过");

  await panel.getByRole("button", { name: "保存为新版本" }).click();
  const history = panel.getByRole("button", { name: "查看版本 v1" });
  await expect(history).toBeVisible();

  await page.reload();
  const reloaded = page.getByRole("region", { name: "实验流程 DAG" });
  await expect(reloaded.getByText("6 个节点 · 6 条连线")).toBeVisible();
  await reloaded.getByRole("button", { name: "查看版本 v1" }).click();
  await expect(reloaded.getByText(/结构校验通过/)).toBeVisible();

  const twin = page.getByRole("region", { name: "实验数字孪生" });
  await expect(twin.getByTestId("twin-empty")).toBeVisible();
  await reloaded.getByRole("button", { name: "编译并运行" }).click();

  await expect(twin.getByTestId("flow-run-status")).toHaveAttribute("data-status", "unavailable");
  await expect(twin.getByTestId("twin-runner-unavailable")).toContainText("执行器不可用");
  await expect(twin.getByTestId("twin-failure-reason")).toContainText("runner_unavailable");
  const statuses = twin.getByTestId("flow-node-status");
  await expect(statuses).toHaveCount(6);
  for (let index = 0; index < 6; index += 1) {
    await expect(statuses.nth(index)).toHaveText("未执行");
  }

  const datasetNode = twin.getByTestId("flow-node").filter({ hasText: "数据集" }).first();
  await datasetNode.click();
  const detail = twin.getByRole("region", { name: "节点详情" });
  await expect(detail).toBeVisible();
  await expect(detail.getByTestId("twin-node-status")).toHaveText("未执行");
  await expect(detail.getByText("未报告").first()).toBeVisible();
  await expect(detail.getByTestId("twin-evidence")).toContainText("flow_run_node:");

  await reloaded.getByRole("button", { name: "添加预处理节点" }).click();
  await reloaded.getByRole("button", { name: "添加预处理节点" }).click();
  await connect(page, "preprocess_2", "data", "preprocess_3", "data");
  await connect(page, "preprocess_3", "data", "preprocess_2", "data");
  await expect(reloaded.getByTestId("flow-issues")).toContainText("环路");
  await reloaded.getByRole("button", { name: "保存为新版本" }).click();
  await expect(
    reloaded.getByText("实验流程未通过校验，请按列出的问题修改后再保存或运行"),
  ).toBeVisible();
  await expect(reloaded.getByTestId("flow-issues")).toContainText("环路");
  await expect(reloaded.getByRole("button", { name: "查看版本 v2" })).toHaveCount(0);
});
