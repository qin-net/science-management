// Paper outcomes: registration, explicit transitions, immutable history, validation and the
// archived read-only state (specs/project-outcomes.md, V1-V5).
import { randomUUID } from "node:crypto";

import { expect, type Locator, type Page, test } from "@playwright/test";

async function signUp(page: Page, name = "Outcome tester"): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill(name);
  await page.getByLabel("邮箱").fill(`outcome-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
}

async function createProject(page: Page, name: string): Promise<string> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return page.url().split("/").pop()!;
}

async function openWriting(page: Page) {
  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "新建研究问题" }).click();
  await questions.getByLabel("问题", { exact: true }).fill("Which final draft?");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
  return questions.getByRole("region", { name: "写作工作区" });
}

async function saveManuscript(
  writing: Locator,
  title: string,
  draft: string,
): Promise<void> {
  const editor = writing.locator('form[aria-label="编辑稿件"]');
  await editor.getByLabel("稿件标题").fill(title);
  // After a revision the outline label is not always exposed as an exact accessible
  // name; the form's two textareas are always outline then draft.
  await editor.locator("textarea").nth(0).fill("Outline");
  await editor.locator("textarea").nth(1).fill(draft);
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
}

async function selectFinalVersion(row: Locator): Promise<void> {
  const select = row.getByLabel("最终稿版本");
  const value = await select.locator("option", { hasText: "第 2 版" }).getAttribute("value");
  expect(value, "the second manuscript version option").toBeTruthy();
  await select.selectOption(value!);
}

test("V1-V3: register a submission, revise, accept the final version and show history", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page, "Outcome lab");
  const panel = page.getByTestId("outcomes-panel");
  await expect(panel.getByTestId("outcomes-empty")).toBeVisible();

  const writing = await openWriting(page);
  await writing.getByRole("button", { name: "新建稿件" }).click();
  await saveManuscript(writing, "First draft", "First version text.");
  await expect(writing.getByRole("button", { name: "修订当前稿件" })).toBeVisible();
  await writing.getByRole("button", { name: "修订当前稿件" }).click();
  await saveManuscript(writing, "Final draft", "Final version text.");
  await expect(writing.getByRole("button", { name: "修订当前稿件" })).toBeVisible();

  const form = panel.getByTestId("outcome-form");
  await form.getByLabel("标题").fill("Paper One");
  await form.getByLabel("目标会议或期刊").fill("NeurIPS 2030");
  await form.getByLabel("初始阶段").selectOption("submitted");
  await form.getByLabel("投稿日期").fill("2030-01-01");
  await form.getByLabel(/DOI/).fill("10.1234/example");
  await form.getByLabel(/代码链接/).fill("https://example.org/code");
  await form.getByRole("button", { name: "登记成果" }).click();

  const row = panel.getByTestId("outcome");
  await expect(row).toHaveCount(1);
  await expect(row.getByTestId("outcome-title")).toHaveText("Paper One");
  await expect(row.getByTestId("outcome-stage")).toHaveText("已投稿");
  await expect(row.getByTestId("outcome-dates")).toContainText("投稿 2030-01-01");
  await expect(row.getByTestId("outcome-doi")).toContainText("10.1234/example");
  await expect(row.getByTestId("outcome-history-item")).toHaveCount(1);
  await expect(row.getByTestId("outcome-history")).toContainText("创建 → 已投稿");

  await row.getByRole("button", { name: "变更状态" }).click();
  await row.getByLabel("变更为").selectOption("revision");
  await row.getByLabel("修回日期").fill("2030-02-01");
  await row.getByLabel("变更原因（可选）").fill("Major revision");
  await row.getByRole("button", { name: "确认变更" }).click();
  await expect(row.getByTestId("outcome-stage")).toHaveText("修回");
  await expect(row.getByTestId("outcome-history-item")).toHaveCount(2);
  await expect(row.getByTestId("outcome-history")).toContainText("已投稿 → 修回");
  await expect(row.getByTestId("outcome-history")).toContainText("Major revision");

  await row.getByRole("button", { name: "变更状态" }).click();
  await row.getByLabel("变更为").selectOption("accepted");
  await row.getByLabel("录用日期").fill("2030-03-01");
  await selectFinalVersion(row);
  await row.getByLabel("变更原因（可选）").fill("Accepted after revision");
  await row.getByRole("button", { name: "确认变更" }).click();
  await expect(row.getByTestId("outcome-stage")).toHaveText("已录用");
  await expect(row.getByTestId("outcome-manuscript")).toContainText("第 2 版");
  await expect(row.getByTestId("outcome-manuscript")).toContainText("Final draft");
  await expect(row.getByTestId("outcome-history-item")).toHaveCount(3);
  await expect(row.getByTestId("outcome-history")).toContainText("修回 → 已录用");

  // A missing published date is rejected with a Chinese required-field message.
  await row.getByRole("button", { name: "变更状态" }).click();
  await row.getByLabel("变更为").selectOption("published");
  await row.getByRole("button", { name: "确认变更" }).click();
  await expect(row.getByRole("alert")).toContainText("该状态缺少必填信息");
  await row.getByLabel("发表日期").fill("2030-04-01");
  await row.getByRole("button", { name: "确认变更" }).click();
  await expect(row.getByTestId("outcome-stage")).toHaveText("已发表");
  await expect(row.getByTestId("outcome-history-item")).toHaveCount(4);

  // The client only offers valid edges, but the server still rejects an invalid transition.
  const projectId = page.url().split("/").pop()!;
  const outcomeId = await row.getAttribute("data-outcome-id");
  const version = Number(await row.getAttribute("data-version"));
  const invalid = await page.request.post(
    `/api/v1/projects/${projectId}/outcomes/${outcomeId}/transitions`,
    { data: { expected_version: version, stage: "draft" } },
  );
  expect(invalid.status()).toBe(422);
  expect((await invalid.json()).error.code).toBe("invalid_transition");
});

test("V4-V5: required fields, invalid transitions and the archived read-only panel", async ({
  page,
}) => {
  await signUp(page);
  const projectId = await createProject(page, "Outcome archive");
  const panel = page.getByTestId("outcomes-panel");
  await expect(panel.getByTestId("outcomes-empty")).toBeVisible();

  const created = await page.request.post(`/api/v1/projects/${projectId}/outcomes`, {
    data: {
      title: "Archive test",
      venue: "Journal of Tests",
      stage: "submitted",
      submitted_on: "2030-01-01",
    },
  });
  expect(created.status()).toBe(201);
  const outcome = await created.json();
  await page.reload();

  const row = page.getByTestId("outcomes-panel").getByTestId("outcome");
  await expect(row).toHaveCount(1);
  await row.getByRole("button", { name: "变更状态" }).click();
  await row.getByLabel("变更为").selectOption("accepted");
  await row.getByRole("button", { name: "确认变更" }).click();
  await expect(row.getByRole("alert")).toContainText("该状态缺少必填信息");
  await expect(row.getByTestId("outcome-stage")).toHaveText("已投稿");

  const invalid = await page.request.post(
    `/api/v1/projects/${projectId}/outcomes/${outcome.id}/transitions`,
    { data: { expected_version: outcome.version, stage: "published" } },
  );
  expect(invalid.status()).toBe(422);
  expect((await invalid.json()).error.code).toBe("invalid_transition");

  const project = await (await page.request.get(`/api/v1/projects/${projectId}`)).json();
  const archived = await page.request.patch(`/api/v1/projects/${projectId}`, {
    data: { status: "archived", expected_version: project.version },
  });
  expect(archived.status()).toBe(200);
  await page.reload();

  const archivedPanel = page.getByTestId("outcomes-panel");
  await expect(archivedPanel.getByTestId("outcome")).toHaveCount(1);
  await expect(archivedPanel.getByTestId("outcome-stage")).toHaveText("已投稿");
  await expect(archivedPanel.getByTestId("outcome-form")).toHaveCount(0);
  await expect(archivedPanel.getByRole("button", { name: "编辑信息" })).toHaveCount(0);
  await expect(archivedPanel.getByRole("button", { name: "变更状态" })).toHaveCount(0);
  await expect(archivedPanel.getByTestId("outcome-history-item")).toHaveCount(1);
});
