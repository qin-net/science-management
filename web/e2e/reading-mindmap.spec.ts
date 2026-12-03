// Paper structure mind map (specs/reading-mindmap.md S1-S6), driven through the real reader.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function signUp(page: Page): Promise<string> {
  const email = `e2e-${randomUUID()}@example.com`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("E2E User");
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
  return email;
}

async function createProject(page: Page, name = "Mindmap project"): Promise<string> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return page.url();
}

async function uploadAndOpen(page: Page, file: string) {
  await page.getByTestId("upload-input").setInputFiles(fixture(file));
  const row = page.getByTestId("paper-row").first();
  await expect(row.getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  await row.getByRole("link").click();
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  await expect(page.getByTestId("block").first()).toBeVisible();
}

const panel = (page: Page) => page.getByTestId("mindmap-panel");
const nodes = (page: Page) => panel(page).getByTestId("mindmap-node");

async function apiPaper(page: Page) {
  const apiBase = `/api/v1${new URL(page.url()).pathname}`;
  return { apiBase, paper: await (await page.request.get(apiBase)).json() };
}

test("READ-16 S1-S3/S7: generates the page fallback on demand and jumps from a leaf", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page);
  await uploadAndOpen(page, "multipage.pdf");

  // S8: the panel renders before generating without a request or a canvas.
  await expect(panel(page)).toBeVisible();
  await expect(nodes(page)).toHaveCount(0);
  await expect(panel(page).getByTestId("mindmap-flow")).toHaveCount(0);

  await panel(page).getByTestId("mindmap-generate").click();
  await expect(panel(page).getByTestId("mindmap-source")).toContainText("按页分组");
  await expect(nodes(page)).toHaveCount(9); // root + 4 pages + 4 text blocks

  await expect(panel(page).locator('[data-kind="root"]')).toContainText("multipage.pdf");
  await expect(panel(page).locator('[data-kind="page"]')).toHaveCount(4);
  await expect(panel(page).locator('[data-kind="page"]').nth(0)).toContainText("第 1 页");
  await expect(panel(page).locator('[data-kind="page"]').nth(3)).toContainText("第 4 页");
  await expect(panel(page).locator('[data-kind="block"]')).toHaveCount(4);

  const labels = (await nodes(page).allInnerTexts()).sort();

  // S3: a text-block leaf opens its real page and selects the block in the reader.
  await nodes(page).filter({ hasText: "Marker text 3" }).click();
  await expect(page.getByTestId("page-indicator")).toHaveText("第 3 / 4 页");
  await expect(
    page.getByTestId("block").filter({ hasText: "Marker text 3" }),
  ).toHaveClass(/selected/);

  // S7: generating again produces the same node labels and count.
  await panel(page).getByTestId("mindmap-generate").click();
  await expect(nodes(page)).toHaveCount(9);
  expect((await nodes(page).allInnerTexts()).sort()).toEqual(labels);
});

test("READ-16 S4/S6: capped section structure reports truncation and loads explicitly", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page, "Capped mindmap");
  await uploadAndOpen(page, "multipage.pdf");
  const { apiBase, paper } = await apiPaper(page);
  const version = paper.current_version;
  // Twelve headings: the builder keeps the first eight by page and marks the rest as truncated.
  const headings = Array.from({ length: 12 }, (_, index) => ({
    id: randomUUID(),
    seq: index * 10 - 1,
    kind: "section_header",
    title: `Section ${String(index + 1).padStart(2, "0")}`,
    page_no: index + 1,
    bbox: null,
  }));
  await page.route(`**${apiBase}/versions/${version.id}/structure`, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 800));
    await route.fulfill({
      json: {
        version_id: version.id,
        parse_job_id: version.current_parse_job_id,
        parser: "docling",
        docling_available: true,
        truncated: false,
        items: headings,
      },
    });
  });

  await panel(page).getByTestId("mindmap-generate").click();
  await expect(panel(page).getByTestId("mindmap-loading")).toBeVisible();
  await expect(panel(page).getByTestId("mindmap-truncated")).toContainText("已截断");
  await expect(panel(page).getByTestId("mindmap-truncated")).toContainText("省略 4 个顶层分组");
  await expect(panel(page).getByTestId("mindmap-source")).toContainText("Docling 章节结构");
  // root + 8 kept sections + the four real blocks that fall in Section 01's range.
  await expect(nodes(page)).toHaveCount(13);
  await expect(panel(page).locator('[data-kind="section"]')).toHaveCount(8);
  await expect(panel(page).locator('[data-kind="section"]').filter({ hasText: "Section 08" }))
    .toHaveCount(1);
  await expect(panel(page).locator('[data-kind="section"]').filter({ hasText: "Section 09" }))
    .toHaveCount(0);

  // S3: a section without a matching block still opens its page.
  await nodes(page).filter({ hasText: "Section 02" }).click();
  await expect(page.getByTestId("page-indicator")).toHaveText("第 2 / 4 页");
});

test("READ-16 S5: an unparsed version shows the empty state", async ({ page }) => {
  await signUp(page);
  await createProject(page, "Empty mindmap");
  await page.getByTestId("upload-input").setInputFiles(fixture("scanned.pdf"));
  const row = page.getByTestId("paper-row").first();
  await expect(row.getByTestId("job-error")).toHaveAttribute("data-code", "no_extractable_text");
  await row.getByRole("link").click();
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  await expect(page.getByTestId("blocks-unavailable")).toBeVisible();

  await panel(page).getByTestId("mindmap-generate").click();
  await expect(panel(page).getByTestId("mindmap-empty")).toBeVisible();
  await expect(nodes(page)).toHaveCount(0);
  await expect(panel(page).getByTestId("mindmap-flow")).toHaveCount(0);
});

test("READ-16 S6: a failed structure request is shown with a retry, not an empty map", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page, "Broken mindmap");
  await uploadAndOpen(page, "multipage.pdf");
  const { apiBase, paper } = await apiPaper(page);
  const version = paper.current_version;
  await page.route(`**${apiBase}/versions/${version.id}/structure`, (route) =>
    route.fulfill({
      status: 500,
      json: {
        error: { code: "database_unavailable", message: "database unavailable", retryable: true },
      },
    }),
  );

  await panel(page).getByTestId("mindmap-generate").click();
  await expect(panel(page).getByTestId("mindmap-error")).toContainText("数据库不可用");
  await expect(panel(page).getByTestId("mindmap-error").getByRole("button", { name: "重试" }))
    .toBeVisible();
  await expect(nodes(page)).toHaveCount(0);
  await expect(panel(page).getByTestId("mindmap-flow")).toHaveCount(0);
});
