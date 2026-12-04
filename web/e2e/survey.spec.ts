// Automatic literature surveys (LIT-13), driven through the real UI against the fake model.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const CONTROL = process.env.E2E_CONTROL ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function control(page: Page, route: string) {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
}

async function openProject(page: Page, name = "Survey project") {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("E2E User");
  await page.getByLabel("邮箱").fill(`e2e-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
}

async function upload(page: Page) {
  await page.getByTestId("upload-input").setInputFiles(fixture("multipage.pdf"));
  await expect(page.getByTestId("paper-row").getByTestId("job-status")).toHaveAttribute(
    "data-status",
    "succeeded",
  );
  const href = await page.getByTestId("paper-row").getByRole("link").first().getAttribute("href");
  expect(href).toBeTruthy();
  return href as string;
}

async function prepare(page: Page) {
  const href = await upload(page);
  const paperId = href.split("/papers/")[1]?.split("?")[0];
  expect(paperId).toBeTruthy();
  await page.getByTestId("survey-paper").first().check();
  await page.getByLabel("综述主题或问题").fill("How is marker text used?");
  return paperId as string;
}

test("a survey renders structured sections, evidence and real paper links", async ({ page }) => {
  await control(page, "/model?mode=survey");
  await openProject(page);
  const paperId = await prepare(page);

  await page.getByRole("button", { name: "生成综述" }).click();
  const panel = page.getByTestId("survey-panel");
  await expect(panel.getByTestId("survey-result")).toBeVisible();
  await expect(panel.getByTestId("survey-title")).toHaveText("A survey of marker studies");
  // Introduction, four thematic sections and gaps/future directions.
  await expect(panel.getByTestId("survey-section")).toHaveCount(6);
  await expect(panel.getByTestId("survey-reference")).toHaveCount(1);

  const evidenceLinks = panel.getByTestId("survey-evidence-link");
  await expect(evidenceLinks).toHaveCount(6);
  await expect(evidenceLinks.first()).toHaveAttribute(
    "href",
    new RegExp(`/projects/[^/]+/papers/${paperId}\\?.*version=`),
  );
  await expect(panel.getByTestId("survey-reference").getByRole("link")).toHaveAttribute(
    "href",
    new RegExp(`/papers/${paperId}\\?version=`),
  );

  // The invented reference and the [999] markers never reach the reader.
  await expect(panel.getByTestId("survey-dropped-references")).toContainText("已丢弃");
  await expect(panel.getByTestId("survey-dropped-citations")).toContainText("已移除");
  await expect(panel.getByText(/\[999\]/)).toHaveCount(0);
  await expect(panel.getByText(/\[1\]/).first()).toBeVisible();
});

test("an evidence quote that is not in the paper rejects the survey", async ({ page }) => {
  await control(page, "/model?mode=survey_bad_evidence");
  await openProject(page);
  await prepare(page);

  await page.getByRole("button", { name: "生成综述" }).click();
  const panel = page.getByTestId("survey-panel");
  await expect(panel.getByTestId("survey-error")).toContainText("无法核对");
  await expect(panel.getByTestId("survey-result")).toHaveCount(0);
});

test("a failing model shows an error and the retry button generates the survey", async ({
  page,
}) => {
  await control(page, "/model?mode=down");
  await openProject(page);
  await prepare(page);

  await page.getByRole("button", { name: "生成综述" }).click();
  const panel = page.getByTestId("survey-panel");
  await expect(panel.getByTestId("survey-error")).toContainText("模型服务暂时不可用");

  await control(page, "/model?mode=survey");
  await panel.getByRole("button", { name: "重试" }).click();
  await expect(panel.getByTestId("survey-result")).toBeVisible();
  await expect(panel.getByTestId("survey-section")).toHaveCount(6);
});

test("an empty literature set shows an empty state without calling the model", async ({
  page,
}) => {
  await control(page, "/model?mode=survey");
  await openProject(page);
  const panel = page.getByTestId("survey-panel");
  await expect(panel.getByTestId("survey-empty")).toContainText("还没有已解析的文献");
  await expect(panel.getByRole("button", { name: "生成综述" })).toHaveCount(0);

  const seen = await page.request.get(`${CONTROL}/model-seen`);
  expect((await seen.json()).count).toBe(0);
});
