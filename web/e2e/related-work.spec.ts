// MATRIX-04: a Related Work draft from matrix cells, reverse evidence links, and an explicit
// append into the existing manuscript. The model is the local fake; /model?mode=down makes the
// deterministic template the observable result.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Browser, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const CONTROL = process.env.E2E_CONTROL ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function control(page: Page, route: string) {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
}

async function signUp(page: Page, name: string) {
  const email = `related-${randomUUID()}@example.com`;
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
  const id = url.split("/projects/")[1]?.split(/[/?#]/)[0];
  expect(id).toBeTruthy();
  return { url, id: id as string };
}

async function upload(page: Page, file: string, title: string): Promise<string> {
  const before = await page.getByTestId("paper-row").count();
  await page.getByTestId("upload-input").setInputFiles(fixture(file));
  await expect(page.getByTestId("paper-row")).toHaveCount(before + 1);
  const row = page.getByTestId("paper-row").filter({ hasText: file }).first();
  await expect(row.getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  const href = await row.getByRole("link").first().getAttribute("href");
  const paperId = href?.split("/papers/")[1]?.split("?")[0];
  expect(paperId).toBeTruthy();
  const projectId = page.url().split("/projects/")[1]?.split(/[/?#]/)[0];
  const patched = await page.request.patch(
    `/api/v1/projects/${projectId}/papers/${paperId}`,
    { data: { title } },
  );
  expect(patched.ok()).toBeTruthy();
  return paperId as string;
}

async function seedCell(
  page: Page,
  projectId: string,
  paperId: string,
  text: string,
): Promise<void> {
  const paper = await (
    await page.request.get(`/api/v1/projects/${projectId}/papers/${paperId}`)
  ).json();
  const versionId = paper.current_version.id;
  const blocks = await (
    await page.request.get(
      `/api/v1/projects/${projectId}/papers/${paperId}/versions/${versionId}/blocks?limit=1`,
    )
  ).json();
  const blockId = blocks.items[0]?.id;
  expect(blockId).toBeTruthy();
  const saved = await page.request.put(
    `/api/v1/projects/${projectId}/literature-matrix/${paperId}/method`,
    { data: { text, block_id: blockId, expected_version: 0 } },
  );
  expect(saved.ok()).toBeTruthy();
}

async function openPanelOnlyMethod(page: Page) {
  const panel = page.getByTestId("related-work-panel");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("related-work-paper")).toHaveCount(2);
  // Leave only the method dimension selected.
  for (const index of [0, 2, 3, 4]) {
    await panel.getByTestId("related-work-dimension").nth(index).uncheck();
  }
  return panel;
}

test("a seeded matrix generates a cited draft, appends it, and leaves the matrix untouched", async ({
  page,
}) => {
  await control(page, "/model?mode=down");
  await signUp(page, "Related work tester");
  const project = await createProject(page, "Related work fixture");
  const first = await upload(page, "multipage.pdf", "Alpha Study");
  const second = await upload(page, "rotate-0.pdf", "Beta Study");
  await seedCell(page, project.id, first, "Uses a controlled trial.");
  await seedCell(page, project.id, second, "Uses a field observation.");
  const question = await page.request.post(
    `/api/v1/projects/${project.id}/research-questions`,
    { data: { question: "How do the two studies compare?" } },
  );
  expect(question.ok()).toBeTruthy();
  const questionId = (await question.json()).id;
  const matrixBefore = await (
    await page.request.get(`/api/v1/projects/${project.id}/literature-matrix`)
  ).json();

  await page.reload();
  const panel = await openPanelOnlyMethod(page);

  // Before selecting papers the panel states the empty selection explicitly.
  await expect(panel.getByTestId("related-work-empty")).toContainText("请选择至少 2 篇");
  await expect(panel.getByTestId("related-work-generate")).toBeDisabled();

  await panel.getByTestId("related-work-paper").nth(0).check();
  await panel.getByTestId("related-work-paper").nth(1).check();
  await panel.getByTestId("related-work-generate").click();

  const result = panel.getByTestId("related-work-result");
  await expect(result).toBeVisible();
  await expect(panel.getByTestId("related-work-mode")).toContainText("已回退到确定性模板");
  await expect(panel.getByTestId("related-work-section")).toHaveCount(1);
  await expect(panel.getByTestId("related-work-paragraph")).toHaveCount(2);
  await expect(panel.getByTestId("related-work-citation")).toHaveCount(2);
  await expect(panel.getByTestId("related-work-reference")).toHaveCount(2);
  const evidence = panel.getByTestId("related-work-evidence-link");
  await expect(evidence).toHaveCount(2);
  await expect(evidence.first()).toHaveAttribute(
    "href",
    new RegExp(`/projects/[^/]+/papers/${first}\\?block=`),
  );
  // The draft is copied explicitly, not persisted by generation.
  await expect(panel.getByTestId("related-work-copy")).toBeVisible();

  const drafted = await (
    await page.request.get(
      `/api/v1/projects/${project.id}/research-questions/${questionId}/manuscript`,
    )
  ).json();
  expect(drafted.latest).toBeNull();

  await panel.getByTestId("related-work-append-target").selectOption(questionId);
  const dialogText = page.waitForEvent("dialog");
  await panel.getByTestId("related-work-append").click();
  const dialog = await dialogText;
  expect(dialog.message()).toContain("追加");
  await dialog.accept();
  await expect(panel.getByTestId("related-work-notice")).toContainText("已追加到稿件第 1 版");

  const manuscript = await (
    await page.request.get(
      `/api/v1/projects/${project.id}/research-questions/${questionId}/manuscript`,
    )
  ).json();
  expect(manuscript.latest.version_no).toBe(1);
  expect(manuscript.latest.draft).toContain("Alpha Study");
  expect(manuscript.latest.citations).toHaveLength(2);

  const matrixAfter = await (
    await page.request.get(`/api/v1/projects/${project.id}/literature-matrix`)
  ).json();
  expect(matrixAfter).toEqual(matrixBefore);
});

test("a viewer can generate but has no append action and cannot write a manuscript", async ({
  browser,
  page,
}) => {
  await control(page, "/model?mode=down");
  await signUp(page, "Owner");
  const project = await createProject(page, "Viewer related work");
  const first = await upload(page, "multipage.pdf", "Alpha Study");
  const second = await upload(page, "rotate-0.pdf", "Beta Study");
  await seedCell(page, project.id, first, "First method.");
  await seedCell(page, project.id, second, "Second method.");
  const question = await page.request.post(
    `/api/v1/projects/${project.id}/research-questions`,
    { data: { question: "Viewer question?" } },
  );
  expect(question.ok()).toBeTruthy();
  const questionId = (await question.json()).id;

  const viewerContext = await browser.newContext();
  const viewer = await viewerContext.newPage();
  const viewerEmail = await signUp(viewer, "Viewer");
  const ownerProject = await (
    await page.request.get(`/api/v1/projects/${project.id}`)
  ).json();
  const added = await page.request.post(
    `/api/v1/workspaces/${ownerProject.workspace_id}/members`,
    { data: { email: viewerEmail, role: "viewer" } },
  );
  expect(added.ok()).toBeTruthy();

  await viewer.goto(project.url);
  const panel = viewer.getByTestId("related-work-panel");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("related-work-paper")).toHaveCount(2);
  await expect(panel.getByTestId("related-work-append")).toHaveCount(0);
  await expect(panel.getByTestId("related-work-append-target")).toHaveCount(0);

  // A viewer still generates; the deterministic template keeps this independent of the model.
  for (const checkbox of await panel.getByTestId("related-work-paper").all()) {
    await checkbox.check();
  }
  await panel.getByTestId("related-work-generate").click();
  await expect(panel.getByTestId("related-work-result")).toBeVisible();

  const forbidden = await viewer.request.put(
    `/api/v1/projects/${project.id}/research-questions/${questionId}/manuscript`,
    {
      data: {
        title: "Viewer cannot write",
        outline: "",
        draft: "No write.",
        citations: [],
        expected_version: 0,
      },
    },
  );
  expect(forbidden.status()).toBe(403);
  await viewerContext.close();
});
