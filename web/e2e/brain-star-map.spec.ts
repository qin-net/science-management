// BRAIN-05: 3D/2D/list star map over the shared brain-graph API.
// The graph is rendered by react-force-graph; these checks drive the real UI and API.
import { randomUUID } from "node:crypto";

import { expect, type Browser, type Page, test } from "@playwright/test";

test.use({ locale: "zh-CN" });

async function signUp(page: Page, name = "Star map tester"): Promise<string> {
  const email = `star-map-${randomUUID()}@example.com`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill(name);
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
  return email;
}

async function createProject(page: Page, name: string): Promise<{ url: string; id: string }> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  const url = page.url();
  return { url, id: url.split("/projects/")[1].split(/[?#]/)[0] };
}

async function seedTypedGraph(page: Page, id: string) {
  const question = await page.request.post(`/api/v1/projects/${id}/research-questions`, {
    data: { question: "Does the treatment change the score?", scope: "One benchmark" },
  });
  expect(question.ok()).toBeTruthy();
  const q = await question.json();
  const hypothesis = await page.request.post(
    `/api/v1/projects/${id}/research-questions/${q.id}/hypotheses`,
    { data: { statement: "The treatment raises the score", falsification: "No rise" } },
  );
  expect(hypothesis.ok()).toBeTruthy();
  const dataset = await page.request.post(`/api/v1/projects/${id}/experiment-input-versions`, {
    data: { kind: "dataset", name: "Benchmark", version: "v1" },
  });
  expect(dataset.ok()).toBeTruthy();
  const run = await page.request.post(`/api/v1/projects/${id}/experiment-runs`, {
    data: {
      title: "Baseline run",
      commit: "b".repeat(40),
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
  return { q, hypothesis: await hypothesis.json() };
}

function graphPayload(projectId: string, nodes: Record<string, unknown>[], edges: Record<string, unknown>[]) {
  return {
    project_id: projectId,
    generated_at: new Date().toISOString(),
    empty: nodes.length === 0,
    nodes,
    edges,
    table: [],
    node_types: [
      { type: "paper", label: "论文" },
      { type: "question", label: "问题" },
      { type: "hypothesis", label: "假设" },
      { type: "technique", label: "技术" },
    ],
    relation_types: [
      { relation: "派生", label: "派生" },
      { relation: "依赖", label: "依赖" },
    ],
    counts: { nodes: nodes.length, edges: edges.length, table_rows: nodes.length },
    coverage: {
      source_objects: { questions: nodes.length },
      candidate_edges: edges.length,
      accepted_edges: edges.length,
      dropped_edges: 0,
      dropped_by_reason: {},
      truncated: false,
      node_cap: 300,
      edge_cap: 600,
      notes: "e2e fixture",
    },
    expansion: null,
  };
}

test("S1: an empty project explains that the star map has no objects", async ({ page }) => {
  await signUp(page);
  await createProject(page, "Empty star map");
  const panel = page.getByTestId("brain-star-map-panel");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("brain-star-map-empty")).toHaveText(
    "这个项目还没有可组成知识星图的科研对象。",
  );
  await expect(panel.getByTestId("brain-star-map-node-row")).toHaveCount(0);
});

test("S2: view toggles, typed nodes, node detail, evidence and bounded expansion", async ({ page }) => {
  await signUp(page);
  const { id } = await createProject(page, "Star map fixture");
  const { hypothesis } = await seedTypedGraph(page, id);
  await page.reload();

  const panel = page.getByTestId("brain-star-map-panel");
  await expect(panel.getByTestId("brain-star-map-counts")).toContainText("节点 5");
  await expect(panel.getByTestId("brain-star-map-counts")).toContainText("关系 2");
  // Bounds/caps are visible and come from the API coverage object.
  await expect(panel.getByTestId("brain-star-map-counts")).toContainText("显示上限");

  // Colour-by-type legend only lists types that the API actually returned.
  const legend = panel.getByTestId("brain-star-map-legend");
  await expect(legend).toContainText("问题");
  await expect(legend).toContainText("假设");
  await expect(legend).not.toContainText("技术");

  // Toggle through the three views; the 3D default depends on WebGL support.
  const three = panel.getByTestId("brain-star-map-3d-toggle");
  const two = panel.getByTestId("brain-star-map-2d-toggle");
  await expect(three).toBeVisible();
  await expect(two).toBeVisible();
  if (await three.isEnabled()) {
    // In headless Chromium WebGL may be software-rendered; either the 3D canvas
    // renders or the error boundary falls back to 2D. Both keep the same data.
    await three.click();
    await expect(panel.getByTestId("brain-star-map-counts")).toBeVisible();
  }
  await two.click();
  await expect(two).toHaveAttribute("aria-pressed", "true");
  await expect(panel.getByTestId("brain-star-map-2d")).toBeVisible();

  // The list is the accessible fallback and exposes exactly the returned nodes.
  await panel.getByTestId("brain-star-map-list-toggle").click();
  await expect(panel.getByTestId("brain-star-map-list")).toBeVisible();
  const rows = panel.getByTestId("brain-star-map-node-row");
  await expect(rows).toHaveCount(5);
  await expect(panel.locator('[data-node-type="question"]')).toHaveCount(1);
  await expect(panel.locator('[data-node-type="hypothesis"]')).toHaveCount(1);
  await expect(panel.locator('[data-node-type="method"]')).toHaveCount(0);

  // Selecting a node opens its detail: type, title, evidence and routes.
  await panel.locator('[data-testid="brain-star-map-node-row"][data-node-type="question"]')
    .getByTestId("brain-star-map-row-select").click();
  const detail = panel.getByTestId("brain-star-map-detail");
  await expect(detail).toBeVisible();
  await expect(detail).toContainText("问题");
  await expect(detail).toContainText("Does the treatment change the score?");
  await expect(detail.getByTestId("brain-star-map-provenance")).toContainText("研究问题");
  await expect(detail.getByTestId("brain-star-map-provenance")
    .getByRole("link", { name: "查看来源" }))
    .toHaveAttribute("href", new RegExp(`/projects/${id}/planning#project-questions`));
  await expect(detail).toContainText("派生");
  // Clicking the explicit action opens the underlying object route from the API.
  await expect(detail.getByTestId("brain-star-map-open-link"))
    .toHaveAttribute("href", new RegExp(`/projects/${id}`));

  // Bounded depth expansion uses the same API and can return to the full graph.
  await detail.getByTestId("brain-star-map-depth").selectOption("1");
  await detail.getByTestId("brain-star-map-expand").click();
  await expect(panel.getByTestId("brain-star-map-expanded")).toContainText("已展开");
  await expect(panel.getByTestId("brain-star-map-expanded")).toContainText("深度 1");
  await expect(panel.locator('[data-node-type="hypothesis"]')).toHaveCount(1);
  await panel.getByTestId("brain-star-map-back").click();
  await expect(panel.getByTestId("brain-star-map-expanded")).toHaveCount(0);

  // The seeded hypothesis id is in the API response; nothing is invented by the UI.
  const response = await page.request.get(`/api/v1/projects/${id}/brain-graph`);
  expect(response.ok()).toBeTruthy();
  const body = await response.json();
  expect(body.nodes.map((node: { id: string }) => node.id)).toContain(
    `hypothesis:${hypothesis.id}`,
  );
  expect(body.coverage.dropped_by_reason).toEqual({});
});

test("S3: reduced motion falls back to the 2D view with a visible explanation", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await signUp(page);
  const { id } = await createProject(page, "Calm star map");
  await seedTypedGraph(page, id);
  await page.reload();

  const panel = page.getByTestId("brain-star-map-panel");
  await expect(panel.getByTestId("brain-star-map-2d-toggle"))
    .toHaveAttribute("aria-pressed", "true");
  await expect(panel.getByTestId("brain-star-map-notice")).toContainText("减弱动效");
  await expect(panel.getByTestId("brain-star-map-2d")).toBeVisible();
  // The list remains available as the keyboard/touch fallback.
  await panel.getByTestId("brain-star-map-list-toggle").click();
  await expect(panel.getByTestId("brain-star-map-list")).toBeVisible();
});

test("S4: an API error shows retry, and only API-returned nodes are drawn", async ({ page }) => {
  await signUp(page);
  const { id } = await createProject(page, "Broken star map");
  await page.route("**/api/v1/projects/*/brain-graph", async (route) => {
    await route.fulfill({
      status: 500,
      contentType: "application/json",
      body: JSON.stringify({
        error: {
          code: "internal_error",
          message: "boom",
          details: {},
          request_id: "e2e-star-map",
        },
      }),
    });
  });
  await page.reload();
  const panel = page.getByTestId("brain-star-map-panel");
  await expect(panel.getByTestId("brain-star-map-error")).toContainText("操作失败");
  await expect(panel.getByTestId("brain-star-map-error")).toContainText("e2e-star-map");
  await expect(panel.getByTestId("brain-star-map-node-row")).toHaveCount(0);

  // A response that omits an edge endpoint must not cause the UI to invent that node.
  await page.unroute("**/api/v1/projects/*/brain-graph");
  const allowedNode = {
    id: "question:permitted",
    type: "question",
    type_label: "问题",
    title: "Permitted question",
    detail: "Only this node is permitted.",
    created_at: null,
    updated_at: null,
    link: `/projects/${id}#project-questions`,
    provenance: [{
      object_type: "research_question",
      object_id: "00000000-0000-0000-0000-000000000001",
      field: "question",
      quote: null,
    }],
  };
  const forbiddenNode = {
    ...allowedNode,
    id: "hypothesis:forbidden",
    type: "hypothesis",
    type_label: "假设",
    title: "Forbidden hypothesis",
  };
  await page.route("**/api/v1/projects/*/brain-graph", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(graphPayload(id, [allowedNode], [{
        id: "question:permitted|派生|hypothesis:forbidden",
        source: "question:permitted",
        target: "hypothesis:forbidden",
        relation: "派生",
        relation_label: "派生",
        provenance: allowedNode.provenance,
      }])),
    });
  });
  await page.reload();
  await panel.getByTestId("brain-star-map-list-toggle").click();
  await expect(panel.getByTestId("brain-star-map-node-row")).toHaveCount(1);
  await expect(panel.getByTestId("brain-star-map-list")).toContainText("Permitted question");
  await expect(panel.getByTestId("brain-star-map-list")).not.toContainText("Forbidden hypothesis");
  await expect(panel.getByTestId("brain-star-map-list")).not.toContainText(forbiddenNode.id);
});

test("S5: a non-member cannot read another project's graph", async ({ page, browser }) => {
  await signUp(page);
  const { id } = await createProject(page, "Private star map");
  await seedTypedGraph(page, id);

  const context = await browser.newContext();
  const outsider = await context.newPage();
  await signUp(outsider, "Star map outsider");
  const denied = await outsider.request.get(`/api/v1/projects/${id}/brain-graph`);
  expect(denied.status()).toBe(404);

  // Their own empty project still renders the normal empty state, without leaked nodes.
  await createProject(outsider, "Outsider star map");
  const panel = outsider.getByTestId("brain-star-map-panel");
  await expect(panel.getByTestId("brain-star-map-empty")).toBeVisible();
  await expect(panel.getByTestId("brain-star-map-node-row")).toHaveCount(0);
  await context.close();
});
