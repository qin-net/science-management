// EXTRA-05 Idea Galaxy: seeded nodes and edges, expansion, empty and error states.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

async function signIn(page: Page, name = "Galaxy tester"): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill(name);
  await page.getByLabel("邮箱").fill(`galaxy-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
}

async function createProject(page: Page, name: string): Promise<void> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
}

test("EXTRA-05 shows recorded nodes and edges and expands a neighbour", async ({ page }) => {
  await signIn(page);
  await createProject(page, "灵感星系项目");

  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "新建研究问题" }).click();
  await questions.getByLabel("问题", { exact: true }).fill("Does treatment change the score?");
  await questions.getByLabel("范围", { exact: true }).fill("The original benchmark only");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "添加假设" }).click();
  await questions.getByLabel("假设陈述").fill("Treatment increases the score");
  await questions.getByLabel("可证伪条件").fill("The score does not rise under the same protocol");
  await questions.getByRole("button", { name: "保存假设" }).click();
  await expect(questions.getByText("Treatment increases the score · 草案")).toBeVisible();

  await questions.getByRole("button", { name: "查看研究方案" }).click();
  const plan = page.getByRole("region", { name: "研究方案" });
  await plan.getByRole("button", { name: "新建研究方案" }).click();
  await plan.getByLabel("方案标题").fill("Controlled comparison");
  await plan.getByLabel("研究方法").fill("Run a controlled comparison on the recorded benchmark");
  await plan.getByLabel("验证标准").fill("Compare the primary metric at a fixed threshold");
  await plan.getByRole("button", { name: "保存方案新版本" }).click();
  await expect(plan.getByText("Controlled comparison · 第 1 版")).toBeVisible();

  const experiments = page.getByRole("region", { name: "实验运行记录" });
  await experiments.getByText("数据集与环境版本目录", { exact: true }).click();
  const environments = experiments.getByRole("region", { name: "环境版本目录" });
  await environments.getByLabel("环境名称").fill("PyTorch");
  await environments.getByLabel("版本标签").fill("2.4");
  await environments.getByLabel("来源说明").fill("requirements.txt");
  await environments.getByRole("button", { name: "登记环境版本" }).click();
  await expect(environments.getByText(/PyTorch · 2.4/)).toBeVisible();

  // The panel reads once on load, so reload after seeding the recorded objects.
  await page.reload();
  const galaxy = page.getByRole("region", { name: "灵感星系" });
  await expect(galaxy.getByTestId("idea-counts")).toContainText("问题 1");
  await expect(galaxy.getByTestId("idea-counts")).toContainText("假设 1");
  await expect(galaxy.getByTestId("idea-counts")).toContainText("方法组合 1");
  await expect(galaxy.getByTestId("idea-counts")).toContainText("技术 1");
  await expect(galaxy.getByTestId("idea-node")).toHaveCount(4);
  for (const kind of ["problem", "hypothesis", "method", "technology"]) {
    await expect(galaxy.locator(`[data-testid="idea-node"][data-kind="${kind}"]`)).toHaveCount(1);
  }

  await galaxy.getByTestId("idea-view-table").click();
  await expect(galaxy.getByTestId("idea-table")).toContainText("Does treatment change the score?");
  await expect(galaxy.getByTestId("idea-edge-table")).toContainText("属于研究问题");
  await expect(galaxy.getByTestId("idea-edge-table")).toContainText("方法针对问题");

  await galaxy.getByTestId("idea-view-graph").click();
  await galaxy.locator('[data-testid="idea-node"][data-kind="problem"]').click();
  const details = galaxy.getByTestId("idea-details");
  await expect(details).toContainText("问题：Does treatment change the score?");
  await expect(details.getByRole("link", { name: "研究问题" })).toBeVisible();
  await details.getByRole("button", { name: "展开邻居（1 层）" }).click();
  const expansion = details.getByTestId("idea-expansion");
  await expect(expansion).toBeVisible();
  await expect(expansion).toContainText("邻居：");
  await expect(expansion.getByRole("button", { name: /假设/ })).toBeVisible();
  await expect(expansion.getByRole("button", { name: /方法组合/ })).toBeVisible();
  await expect(expansion).toContainText("来源");
  await details.getByRole("button", { name: "收起邻居" }).click();
  await expect(expansion).toHaveCount(0);
});

test("EXTRA-05 shows an explicit empty project and a retryable error", async ({ page }) => {
  await signIn(page, "Galaxy empty");
  await createProject(page, "空白灵感项目");

  const galaxy = page.getByRole("region", { name: "灵感星系" });
  await expect(galaxy.getByTestId("idea-empty")).toBeVisible();
  await expect(galaxy.getByTestId("idea-empty")).toContainText("图谱不会凭空生成节点");
  await expect(galaxy.getByTestId("idea-node")).toHaveCount(0);

  await page.route("**/api/v1/projects/*/idea-galaxy", async (route) => {
    await route.fulfill({
      status: 503,
      contentType: "application/json",
      body: JSON.stringify({
        error: {
          code: "backend_unreachable",
          message: "graph unavailable",
          details: {},
          request_id: null,
        },
      }),
    });
  });
  await page.reload();
  await expect(galaxy.getByTestId("idea-error")).toBeVisible();
  await expect(galaxy.getByTestId("idea-error")).toContainText("操作失败");
});
