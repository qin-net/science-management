import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, test } from "@playwright/test";

test("WRITE-01 builds a structured document from real project references", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Rich text tester");
  await page.getByLabel("邮箱").fill(`richtext-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Rich text fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Rich text fixture" }).first().click();
  await expect(page.getByRole("heading", { name: "Rich text fixture", level: 1 })).toBeVisible();

  const projectId = new URL(page.url()).pathname.split("/").filter(Boolean).at(-1)!;

  const materials = page.getByRole("region", { name: "项目资料" });
  await materials.getByRole("link", { name: "研究目标与背景" }).click();
  await page.getByTestId("upload-input").setInputFiles(
    path.join(process.env.E2E_FIXTURES ?? "", "multipage.pdf"),
  );
  await expect(page.getByTestId("paper-row").getByTestId("job-status"))
    .toHaveAttribute("data-status", "succeeded");

  // Seed real references before the panel mounts: a citation key, a run and its artifact.
  const papers = await (await page.request.get(
    `/api/v1/projects/${projectId}/papers?limit=200`,
  )).json();
  const paper = papers.items.find((item: { current_version: unknown }) => item.current_version);
  expect(paper).toBeTruthy();
  const keyed = await page.request.patch(`/api/v1/projects/${projectId}/papers/${paper.id}`, {
    data: { citation_key: "e2e-ref", expected_citation_key: paper.citation_key },
  });
  expect(keyed.ok()).toBeTruthy();
  const runResponse = await page.request.post(`/api/v1/projects/${projectId}/experiment-runs`, {
    data: {
      title: "E2E rich run",
      commit: "c".repeat(40),
      seed: 0,
      dataset_version: "d1",
      environment: "CPU",
      result: "Captured",
      outcome: "completed",
    },
  });
  expect(runResponse.ok()).toBeTruthy();
  const run = await runResponse.json();
  const artifactResponse = await page.request.post(
    `/api/v1/projects/${projectId}/experiment-runs/${run.id}/artifacts`,
    {
      params: { filename: "richtext-result.png" },
      headers: { "Content-Type": "application/octet-stream" },
      data: Buffer.from("\x89PNG\r\n"),
    },
  );
  expect(artifactResponse.status()).toBe(201);

  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "新建研究问题" }).click();
  await questions.getByLabel("问题", { exact: true }).fill("Can we assemble a rich manuscript?");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();

  const writing = questions.getByRole("region", { name: "写作工作区" });
  await writing.getByRole("button", { name: "新建稿件" }).click();
  await writing.getByLabel("稿件标题").fill("Rich methods");
  await writing.getByLabel("大纲", { exact: true }).fill("Rich outline");
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill("Plain draft");
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
  await expect(writing.getByRole("button", { name: "修订当前稿件" })).toBeVisible();

  const rich = writing.getByRole("region", { name: "富文本稿件" });
  await expect(rich.getByTestId("rich-doc-empty")).toBeVisible();

  async function add(type: string) {
    await rich.getByLabel("块类型").selectOption(type);
    await rich.getByRole("button", { name: "添加块" }).click();
    return rich.getByTestId("rich-block").last();
  }

  let card = await add("heading");
  await card.getByLabel("标题级别").selectOption("2");
  await card.getByLabel("标题文字").fill("方法");

  card = await add("paragraph");
  await card.getByLabel("段落文字").fill("一段有结构的正文。");

  card = await add("table");
  await card.getByLabel("表格说明").fill("结果表");
  await card.getByLabel("表格第 1 行第 1 列").fill("方法");
  await card.getByLabel("表格第 1 行第 2 列").fill("数值");
  await card.getByLabel("表格第 2 行第 1 列").fill("基线");
  await card.getByLabel("表格第 2 行第 2 列").fill("71");
  await card.getByRole("button", { name: "增加行" }).click();

  card = await add("image");
  await card.getByLabel("图片来源").selectOption("artifact");
  await expect(card.getByLabel("实验运行").locator("option", { hasText: "E2E rich run" }))
    .toHaveCount(1);
  await card.getByLabel("实验运行").selectOption({ label: "E2E rich run" });
  await expect(card.getByLabel(/^实验附件/).locator("option", { hasText: "richtext-result.png" }))
    .toHaveCount(1);
  await card.getByLabel(/^实验附件/).selectOption({ label: "richtext-result.png" });
  await card.getByLabel("图片说明").fill("结果附件");

  card = await add("formula");
  await card.getByLabel("公式 LaTeX").fill("E=mc^2");
  await card.getByLabel("公式说明").fill("能量");
  await expect(card.locator("pre").filter({ hasText: "E=mc^2" })).toBeVisible();

  card = await add("citation");
  await expect(card.getByLabel("引用键").locator("option", { hasText: "e2e-ref" }))
    .toHaveCount(1);
  await card.getByLabel("引用键").selectOption("e2e-ref");

  card = await add("evidence");
  await card.getByLabel("证据文献").selectOption(paper.id);
  await card.getByLabel("证据页码").fill("2");
  await expect(card.getByLabel("证据原文片段").locator("option", { hasText: "Marker text 2" }))
    .toHaveCount(1);
  await card.getByLabel("证据原文片段").selectOption({ label: "Marker text 2" });
  await expect(card.getByRole("textbox", { name: "证据原文" })).toHaveValue("Marker text 2");

  await expect(rich.getByTestId("rich-block")).toHaveCount(7);
  await rich.getByTestId("rich-doc-save").click();
  await expect(rich.getByTestId("rich-block")).toHaveCount(7);
  await expect(rich).toContainText("第 2 版");

  await rich.getByRole("button", { name: "预览模式" }).click();
  const preview = rich.getByTestId("rich-preview");
  await expect(preview).toContainText("方法");
  await expect(preview).toContainText("一段有结构的正文。");
  await expect(preview).toContainText("结果表");
  await expect(preview).toContainText("结果附件");
  await expect(preview).toContainText("E=mc^2");
  await expect(preview).toContainText("[e2e-ref]");
  await expect(preview).toContainText("Marker text 2");

  await page.reload();
  await expect(questions.getByRole("heading", { name: "Can we assemble a rich manuscript?" }))
    .toBeVisible();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
  const writingAgain = questions.getByRole("region", { name: "写作工作区" });
  await expect(
    writingAgain.getByRole("paragraph").filter({ hasText: "Plain draft" }),
  ).toBeVisible();
  const richAgain = writingAgain.getByRole("region", { name: "富文本稿件" });
  await expect(richAgain.getByTestId("rich-block")).toHaveCount(7);
  await richAgain.getByRole("button", { name: "预览模式" }).click();
  await expect(richAgain.getByTestId("rich-preview")).toContainText("一段有结构的正文。");

  // The API rejects an invented citation key and an oversized block with block-indexed Chinese.
  const questionList = await (await page.request.get(
    `/api/v1/projects/${projectId}/research-questions`,
  )).json();
  const questionId = questionList.items[0].id;
  const latest = await (await page.request.get(
    `/api/v1/projects/${projectId}/research-questions/${questionId}/manuscript`,
  )).json();
  const expected = latest.latest.version_no as number;
  const base = `/api/v1/projects/${projectId}/research-questions/${questionId}/manuscript/versions/${expected}/rich-doc`;

  const invalidCitation = await page.request.put(base, {
    data: {
      expected_version: expected,
      rich_doc: { schema_version: 1, blocks: [{ id: "bad1", type: "citation", key: "missing-key" }] },
    },
  });
  expect(invalidCitation.status()).toBe(422);
  const citationError = (await invalidCitation.json()).error;
  expect(citationError.code).toBe("rich_doc_invalid");
  expect(citationError.message).toContain("第 1 个");
  expect(citationError.details.block_index).toBe(0);

  const oversized = await page.request.put(base, {
    data: {
      expected_version: expected,
      rich_doc: {
        schema_version: 1,
        blocks: [{ id: "big1", type: "paragraph", text: "x".repeat(4001) }],
      },
    },
  });
  expect(oversized.status()).toBe(422);
  const oversizedError = (await oversized.json()).error;
  expect(oversizedError.code).toBe("rich_doc_invalid");
  expect(oversizedError.details.block_index).toBe(0);
});
