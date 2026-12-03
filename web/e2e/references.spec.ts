// Reference list and in-text citation recognition (READ-05), through the real reader UI and
// the deterministic parser over the fixture PDF's parsed lines. No model and no GROBID call.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function signUp(page: Page, name = "E2E User"): Promise<string> {
  const email = `e2e-${randomUUID()}@example.com`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill(name);
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
  return email;
}

/** Signs up, creates a project, uploads the file and opens the reader; returns the project URL. */
async function openReader(page: Page, file: string): Promise<string> {
  await signUp(page);
  const name = "References project";
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  const projectUrl = page.url();
  await page.getByTestId("upload-input").setInputFiles(fixture(file));
  const row = page.getByTestId("paper-row").first();
  await expect(row.getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  await row.getByRole("link").click();
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  return projectUrl;
}

test("READ-05: the reference list, matched citations and page links are shown", async ({
  page,
}) => {
  await openReader(page, "references.pdf");
  const panel = page.getByTestId("references-panel");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("references-disclaimer")).toContainText(
    "不会向外部服务核验",
  );

  await expect(panel.getByTestId("references-counts")).toContainText(
    "参考文献 4 条 · 正文引文 4 处 · 已匹配 3 · 未匹配 1 · 未被引用 1",
  );
  await expect(panel.getByTestId("reference-entry")).toHaveCount(4);
  await expect(panel.getByTestId("reference-label").first()).toHaveText("[1]");
  await expect(panel.getByTestId("reference-entry").first()).toContainText("Scaling laws");
  await expect(panel.getByTestId("reference-entry").first()).toContainText("Tests Journal");
  await expect(panel.getByTestId("reference-doi-status").first()).toHaveText("DOI 未提供");
  await expect(panel.getByTestId("reference-cited").last()).toHaveText("正文未引用");

  await expect(panel.getByTestId("citation-occurrence")).toHaveCount(4);
  await expect(
    panel.getByTestId("citation-occurrence").filter({ hasText: "[2-3]" }),
  ).toContainText("已匹配");
  await expect(
    panel.getByTestId("citation-occurrence").filter({ hasText: "Smith (2020)" }),
  ).toContainText("置信度 高");
  await expect(
    panel.getByTestId("citation-occurrence").filter({ hasText: "[9]" }),
  ).toContainText("未匹配");

  await expect(panel.getByTestId("unmatched-markers")).toContainText("[9]");
  await expect(panel.getByTestId("uncited-references")).toContainText("[4]");

  // A reference entry links back to the exact block on page 2.
  await panel.getByTestId("reference-evidence-link").first().click();
  await expect(page.getByTestId("page-indicator")).toContainText("第 2");
  await expect(page.locator('[data-testid="block"].selected')).toContainText(
    "[1] Smith, J.",
  );
});

test("READ-05: a paper without a reference list says so explicitly", async ({ page }) => {
  await openReader(page, "multipage.pdf");
  const panel = page.getByTestId("references-panel");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("references-empty")).toContainText(
    "未识别到参考文献列表",
  );
  await expect(panel.getByTestId("references-empty")).toContainText("不会虚构任何文献");
  await expect(panel.getByTestId("reference-entry")).toHaveCount(0);
});

test("READ-05: a failed load shows an error and retry recovers", async ({ page }) => {
  let failOnce = true;
  await page.route("**/references", async (route) => {
    if (failOnce) {
      failOnce = false;
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({
          error: {
            code: "backend_unreachable",
            message: "temporary failure",
            details: {},
            request_id: null,
          },
        }),
      });
      return;
    }
    await route.continue();
  });

  await openReader(page, "references.pdf");
  await expect(page.getByTestId("references-error")).toContainText("无法连接后端服务");
  await expect(page.getByTestId("references-counts")).toHaveCount(0);

  await page.getByTestId("references-error").getByRole("button", { name: "重试" }).click();
  await expect(page.getByTestId("references-counts")).toContainText("参考文献 4 条");
  await expect(page.getByTestId("reference-entry")).toHaveCount(4);
});
