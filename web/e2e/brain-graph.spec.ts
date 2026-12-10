// BRAIN-01/03/04: typed project graph, accessible table, expansion and empty/error states.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

test.use({ locale: "zh-CN" });

async function signUp(page: Page) {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Graph tester");
  await page.getByLabel("邮箱").fill(`graph-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

async function createProject(page: Page, name: string): Promise<{ url: string; id: string }> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  const url = page.url();
  return { url, id: url.split("/projects/")[1].split(/[?#]/)[0] };
}

function assertNoPlaceholders(text: string) {
  expect(text).not.toMatch(/NaN|undefined|null/);
}

test("V1: an empty project states that the graph has no objects", async ({ page }) => {
  await signUp(page);
  await createProject(page, "Empty graph");
  await expect(page.getByTestId("brain-graph-empty")).toHaveText(
    "这个项目还没有可组成图谱的科研对象。",
  );
  await expect(page.getByTestId("brain-graph-panel")).not.toContainText("NaN");
  await expect(page.getByTestId("brain-graph-panel")).not.toContainText("undefined");
});

test("V2/V3: typed nodes, provenance, table and bounded expansion come from stored objects", async ({
  page,
}) => {
  await signUp(page);
  const { id } = await createProject(page, "Graph fixture");

  const question = await page.request.post(
    `/api/v1/projects/${id}/research-questions`,
    { data: { question: "Does the treatment change the score?", scope: "One benchmark" } },
  );
  expect(question.ok()).toBeTruthy();
  const q = await question.json();
  const hypothesis = await page.request.post(
    `/api/v1/projects/${id}/research-questions/${q.id}/hypotheses`,
    { data: { statement: "The treatment raises the score", falsification: "No rise" } },
  );
  expect(hypothesis.ok()).toBeTruthy();
  const h = await hypothesis.json();
  const dataset = await page.request.post(
    `/api/v1/projects/${id}/experiment-input-versions`,
    { data: { kind: "dataset", name: "Benchmark", version: "v1" } },
  );
  expect(dataset.ok()).toBeTruthy();
  const run = await page.request.post(`/api/v1/projects/${id}/experiment-runs`, {
    data: {
      title: "Baseline run",
      commit: "a".repeat(40),
      environment: "Python 3.12",
      seed: 0,
      result: "Baseline measured",
      outcome: "completed",
      dataset_input_id: (await dataset.json()).id,
    },
  });
  expect(run.ok()).toBeTruthy();
  const decision = await page.request.post(`/api/v1/projects/${id}/decisions`, {
    data: { title: "Keep the benchmark", decision: "Use the original split" },
  });
  expect(decision.ok()).toBeTruthy();

  await page.reload();
  const panel = page.getByTestId("brain-graph-panel");
  await expect(panel.getByTestId("brain-graph-counts")).toContainText("节点 5");
  await expect(panel.getByTestId("brain-graph-counts")).toContainText("关系 2");
  assertNoPlaceholders(await panel.innerText());

  // Typed nodes from the real API, no invented method/technique nodes.
  const graphNodes = panel.getByTestId("brain-graph-node");
  await expect(graphNodes).toHaveCount(5);
  await expect(panel.locator('[data-node-type="question"]')).toHaveCount(1);
  await expect(panel.locator('[data-node-type="hypothesis"]')).toHaveCount(1);
  await expect(panel.locator('[data-node-type="dataset"]')).toHaveCount(1);
  await expect(panel.locator('[data-node-type="experiment"]')).toHaveCount(1);
  await expect(panel.locator('[data-node-type="decision"]')).toHaveCount(1);
  await expect(panel.locator('[data-node-type="method"]')).toHaveCount(0);

  // Accessible table fallback with the same typed relations and provenance columns.
  await panel.getByTestId("brain-graph-table-toggle").click();
  const table = panel.getByTestId("brain-graph-table");
  await expect(table.getByRole("columnheader", { name: "类型" })).toBeVisible();
  await expect(table.getByRole("columnheader", { name: "标题" })).toBeVisible();
  await expect(table.getByRole("columnheader", { name: "关系" })).toBeVisible();
  await expect(table.getByRole("columnheader", { name: "来源" })).toBeVisible();
  await expect(table).toContainText("派生 → The treatment raises the score");
  await expect(table).toContainText("复用 → Benchmark · v1");
  await expect(table).toContainText("研究假设");
  await expect(table).toContainText("question_id");

  // Select a node from the table, then inspect provenance links and expand neighbours.
  await table.getByRole("button", { name: "Does the treatment change the score?" }).click();
  const detail = panel.getByTestId("brain-graph-detail");
  await expect(detail).toBeVisible();
  await expect(detail.getByTestId("brain-graph-provenance")).toContainText("研究问题");
  await expect(detail.getByTestId("brain-graph-provenance").getByRole("link", { name: "查看来源" }))
    .toHaveAttribute("href", new RegExp(`/projects/${id}/planning#project-questions`));
  await expect(detail).toContainText("派生");

  await detail.getByTestId("brain-graph-expand").click();
  await expect(panel.getByTestId("brain-graph-expanded")).toContainText("已展开");
  await expect(panel.getByTestId("brain-graph-expanded")).toContainText("深度 1");
  await expect(panel.locator('[data-node-type="hypothesis"]')).toHaveCount(1);
  await panel.getByTestId("brain-graph-back").click();
  await expect(panel.getByTestId("brain-graph-expanded")).toHaveCount(0);

  // The seeded hypothesis id is used by the API; proving this is not a UI-only invention.
  const response = await page.request.get(`/api/v1/projects/${id}/brain-graph`);
  const body = await response.json();
  expect(body.nodes.map((node: { id: string }) => node.id)).toContain(`hypothesis:${h.id}`);
  expect(body.coverage.dropped_by_reason).toEqual({});
});

test("V4: an API failure shows an error with retry and no fabricated nodes", async ({ page }) => {
  await signUp(page);
  await createProject(page, "Broken graph");
  await page.route("**/api/v1/projects/*/brain-graph", async (route) => {
    await route.fulfill({
      status: 500,
      contentType: "application/json",
      body: JSON.stringify({
        error: {
          code: "internal_error",
          message: "boom",
          details: {},
          request_id: "e2e-graph",
        },
      }),
    });
  });
  await page.reload();
  await expect(page.getByTestId("brain-graph-error")).toContainText("操作失败");
  await expect(page.getByTestId("brain-graph-error")).toContainText("e2e-graph");
  await expect(page.getByTestId("brain-graph-node")).toHaveCount(0);
});
