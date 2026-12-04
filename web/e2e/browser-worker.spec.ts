// Browser Worker UI (specs/browser-worker.md B1-B12). The browser backend is replaced by
// route fixtures: this test exercises the panel, not Playwright page rendering, so no live
// network or Chromium-backed fetch is required.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
  "base64",
);

async function signUp(page: Page): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Browser worker user");
  await page.getByLabel("邮箱").fill(`e2e-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

async function createProject(page: Page): Promise<{ id: string; version: number }> {
  const workspaces = await (await page.request.get("/api/v1/workspaces")).json();
  const response = await page.request.post(
    `/api/v1/workspaces/${workspaces[0].id}/projects`,
    { data: { name: "Browser project" } },
  );
  expect(response.ok()).toBeTruthy();
  return response.json() as Promise<{ id: string; version: number }>;
}

function artifact(kind: "screenshot" | "download", overrides: Record<string, unknown> = {}) {
  return {
    id: randomUUID(),
    kind,
    filename: kind === "download" ? "paper.pdf" : null,
    media_type: kind === "download" ? "application/pdf" : "image/png",
    size_bytes: 1024,
    sha256: "a".repeat(64),
    import_status: kind === "download" ? "staged" : null,
    paper_id: null,
    created_at: new Date().toISOString(),
    ...overrides,
  };
}

function fetchPayload(projectId: string, overrides: Record<string, unknown> = {}) {
  const fetchedAt = "2026-12-03T08:30:00+00:00";
  const id = randomUUID();
  return {
    id,
    project_id: projectId,
    requested_url: "https://example.org/start",
    final_url: "https://example.org/final",
    title: "Example page",
    text: "正文摘要：这是一段从页面提取的可见文本。",
    text_truncated: false,
    status: "succeeded",
    error_code: null,
    error_message: null,
    fetched_at: fetchedAt,
    created_at: fetchedAt,
    source: {
      kind: "web_page",
      fetch_id: id,
      project_id: projectId,
      url: "https://example.org/start",
      final_url: "https://example.org/final",
      title: "Example page",
      fetched_at: fetchedAt,
    },
    screenshot: artifact("screenshot"),
    downloads: [artifact("download")],
    ...overrides,
  };
}

test("reads a page, shows the source card and imports a staged download", async ({ page }) => {
  await signUp(page);
  const project = await createProject(page);
  const payload = fetchPayload(project.id);
  const download = payload.downloads[0] as { id: string };

  await page.route(`**/api/v1/projects/${project.id}/browser-fetches`, async (route) => {
    if (route.request().method() !== "POST") {
      await route.continue();
      return;
    }
    await route.fulfill({ status: 201, json: payload });
  });
  await page.route(
    `**/api/v1/projects/${project.id}/browser-fetches/${payload.id}/screenshot`,
    (route) => route.fulfill({ status: 200, contentType: "image/png", body: PNG }),
  );
  await page.route(
    `**/api/v1/projects/${project.id}/browser-fetches/${payload.id}` +
      `/downloads/${download.id}/import`,
    (route) =>
      route.fulfill({
        status: 201,
        json: {
          fetch_id: payload.id,
          download_id: download.id,
          import_status: "imported",
          paper_id: randomUUID(),
        },
      }),
  );

  await page.goto(`/projects/${project.id}`);
  await expect(page.getByRole("heading", { name: "网页资料" })).toBeVisible();
  await expect(page.getByTestId("browser-empty")).toBeVisible();

  await page.getByTestId("browser-url-input").fill("https://example.org/start");
  await page.getByTestId("browser-read-button").click();

  await expect(page.getByTestId("browser-result")).toBeVisible();
  await expect(page.getByTestId("browser-title")).toHaveText("Example page");
  await expect(page.getByTestId("browser-final-url-text")).toHaveText(
    "https://example.org/final",
  );
  await expect(page.getByTestId("browser-fetched-at")).toContainText("抓取于");
  await expect(page.getByTestId("browser-text")).toContainText("正文摘要");
  await expect(page.getByTestId("browser-screenshot")).toBeVisible();
  await expect(page.getByTestId("browser-download-status")).toContainText("待导入");

  await page.getByTestId("browser-import").click();

  await expect(page.getByTestId("browser-download-status")).toContainText("已导入文献库");
  await expect(page.getByRole("link", { name: "打开已导入文献" })).toBeVisible();
});

test("a failed read is shown as no content, not as no research", async ({ page }) => {
  await signUp(page);
  const project = await createProject(page);

  await page.route(`**/api/v1/projects/${project.id}/browser-fetches`, async (route) => {
    if (route.request().method() !== "POST") {
      await route.continue();
      return;
    }
    await route.fulfill({
      status: 504,
      json: {
        error: {
          code: "browser_timeout",
          message: "the page did not load before the timeout",
          details: {
            fetch_id: randomUUID(),
            content_available: false,
            research_absence: false,
          },
          request_id: "e2e-request",
        },
      },
    });
  });

  await page.goto(`/projects/${project.id}`);
  await page.getByTestId("browser-url-input").fill("https://example.org/slow");
  await page.getByTestId("browser-read-button").click();

  await expect(page.getByTestId("browser-error")).toBeVisible();
  await expect(page.getByTestId("browser-error")).toContainText("读取网页超时");
  await expect(page.getByTestId("browser-error")).toContainText("这不代表没有相关研究");
  await expect(page.getByTestId("browser-result")).toHaveCount(0);
});

test("an archived project shows the read-only state", async ({ page }) => {
  await signUp(page);
  const project = await createProject(page);
  const archived = await page.request.patch(`/api/v1/projects/${project.id}`, {
    data: { status: "archived", expected_version: project.version },
  });
  expect(archived.ok()).toBeTruthy();

  await page.goto(`/projects/${project.id}`);

  await expect(page.getByRole("heading", { name: "网页资料" })).toBeVisible();
  await expect(page.getByTestId("browser-url-input")).toBeDisabled();
  await expect(page.getByTestId("browser-read-button")).toBeDisabled();
  await expect(page.getByText("只读成员或已归档项目不能读取网页。")).toBeVisible();
});
