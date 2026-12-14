// Cited questions (specs/007, Y1-Y4), driven through the real UI. The language model is a local
// stand-in (backend/tests/fake_model.py) steered through the control URL from scripts/e2e.py.
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const CONTROL = process.env.E2E_CONTROL ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function control(page: Page, route: string): Promise<{ count?: number }> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
  return response.json();
}

async function signUp(page: Page) {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("E2E User");
  await page.getByLabel("邮箱").fill(`e2e-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

async function projectWithPaper(page: Page, file: string) {
  await signUp(page);
  const name = "Ask project";
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  await page.getByTestId("upload-input").setInputFiles(fixture(file));
  await expect(page.getByTestId("paper-row").getByTestId("job-status")).toHaveAttribute(
    "data-status",
    "succeeded",
  );
}

async function ask(page: Page, question = "What is studied?") {
  await page.getByTestId("ask-question").fill(question);
  await page.getByTestId("ask-submit").click();
}

test("Y1: a cited answer shows its evidence and opens the reader on that block", async ({
  page,
}) => {
  await control(page, "/model?mode=ok");
  await projectWithPaper(page, "multipage.pdf");
  await ask(page);

  const segments = page.getByTestId("ask-segment");
  await expect(segments).toHaveCount(2);
  await expect(segments.first()).toContainText("Answer with evidence.");
  await expect(page.getByTestId("ask-dropped")).toContainText("1");
  await expect(segments.nth(1).getByTestId("ask-unsupported")).toBeVisible();

  await segments.first().getByText(/有依据/).click();
  await expect(segments.first().getByTestId("ask-evidence-text")).toContainText("Marker text");
  await expect(segments.first()).toContainText("第 1 页");

  await segments.first().getByTestId("ask-evidence-link").click();
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  await expect(page.locator('[data-testid="block"].selected')).toHaveCount(1);
});

test("Y1: an answer with no basis says so", async ({ page }) => {
  await control(page, "/model?mode=unanswerable");
  await projectWithPaper(page, "multipage.pdf");
  await ask(page);
  await expect(page.getByTestId("ask-unanswerable")).toBeVisible();
  await expect(page.getByTestId("ask-segment")).toHaveCount(0);
});

test("Y2: a failing or busy model is reported, not hidden", async ({ page }) => {
  await control(page, "/model?mode=down");
  await projectWithPaper(page, "multipage.pdf");
  await ask(page);
  await expect(page.getByTestId("ask-error")).toContainText("模型服务暂时不可用");
  await expect(page.getByTestId("ask-answer")).toHaveCount(0);

  await control(page, "/model?mode=busy");
  await ask(page);
  await expect(page.getByTestId("ask-error")).toContainText("繁忙");
  await expect(page.getByTestId("ask-answer")).toHaveCount(0);
});

test("Y3: markup in the answer and in the paper stays text", async ({ page }) => {
  await control(page, "/model?mode=hostile");
  await projectWithPaper(page, "hostile.pdf");
  await ask(page);
  const segment = page.getByTestId("ask-segment").first();
  await expect(segment).toContainText("<img src=x onerror=window.__pwned=1>claim");
  await segment.getByText(/有依据/).click();
  await expect(segment.getByTestId("ask-evidence-text")).toContainText("<img src=x");
  await expect(page.getByTestId("ask-panel").locator("img")).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBe(
    undefined,
  );
});

test("Y4: the panel says who receives the question", async ({ page }) => {
  await control(page, "/model?mode=ok");
  await projectWithPaper(page, "multipage.pdf");
  await expect(page.getByTestId("ask-privacy")).toContainText("Anthropic");
  const seen = (await control(page, "/model-seen")).count;
  expect(seen).toBe(0); // nothing is sent until someone asks
});

test("Y5: a cited answer opens its original PDF version after a replacement upload", async ({ page }) => {
  await control(page, "/model?mode=ok");
  await projectWithPaper(page, "multipage.pdf");
  await ask(page);
  const segment = page.getByTestId("ask-segment").first();
  await segment.getByText(/有依据/).click();
  const link = segment.getByTestId("ask-evidence-link").first();
  const href = await link.getAttribute("href");
  expect(href).toMatch(/&version=[0-9a-f-]+/);

  const editor = await page.context().newPage();
  const paperPath = new URL(href!, page.url()).pathname;
  await editor.goto(paperPath);
  await editor.getByLabel("上传新版本").setInputFiles(fixture("figures.pdf"));
  await expect(editor.getByRole("button", { name: /v2.*当前/ })).toBeDisabled();
  await expect(editor.getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  await editor.close();

  await link.click();
  await expect(page.getByRole("button", { name: "v1", exact: true })).toBeDisabled();
  await expect(page.locator('[data-testid="block"].selected')).toContainText("Marker text");
  await page.getByRole("button", { name: /v2.*当前/ }).click();
  await expect(page.getByRole("button", { name: /v2.*当前/ })).toBeDisabled();
  await expect(page.getByText("这个版本的解析结果中找不到引用的原文块。")).toHaveCount(0);
});

test("Y6: missing versions and missing evidence blocks identify the broken destination", async ({ page }) => {
  await projectWithPaper(page, "multipage.pdf");
  const reader = page.getByTestId("paper-row").getByRole("link");
  const url = new URL((await reader.getAttribute("href"))!, page.url());
  url.searchParams.set("block", randomUUID());
  url.searchParams.set("version", randomUUID());
  await page.goto(url.href);
  await expect(page.getByRole("main").getByRole("alert")).toHaveText("找不到出处记录中的 PDF 版本。");
  await expect(page.getByTestId("page-indicator")).toHaveCount(0);
  url.searchParams.delete("version");
  await page.goto(url.href);
  await expect(page.getByRole("alert").filter({ hasText: "找不到引用的原文块" })).toBeVisible();
  await expect(page.locator('[data-testid="block"].selected')).toHaveCount(0);
});

test("Y7: the reading assistant asks the open PDF version and keeps its answer during navigation", async ({ page }) => {
  await control(page, "/model?mode=ok");
  await projectWithPaper(page, "multipage.pdf");
  await page.getByTestId("paper-row").getByRole("link").click();
  const assistant = page.getByRole("region", { name: "阅读助手" });
  await expect(assistant.getByRole("heading")).toHaveText("阅读助手 · v1");
  await page.getByLabel("上传新版本").setInputFiles(fixture("figures.pdf"));
  await expect(assistant.getByRole("heading")).toHaveText("阅读助手 · v2");
  await expect(page.getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  await page.getByRole("button", { name: "v1", exact: true }).click();
  await expect(assistant.getByRole("heading")).toHaveText("阅读助手 · v1");

  await assistant.getByTestId("ask-question").fill("What is studied in this version?");
  await assistant.getByTestId("ask-submit").click();
  const segment = assistant.getByTestId("ask-segment").first();
  await segment.getByText(/有依据/).click();
  await expect(segment.getByTestId("ask-evidence-text")).toContainText("Marker text");
  const href = page.url();
  await segment.getByTestId("ask-evidence-link").click();
  await expect(page.locator('[data-testid="block"].selected')).toContainText("Marker text");
  await expect(assistant.getByTestId("ask-answer")).toBeVisible();
  expect(page.url()).toBe(href);
  await page.getByRole("button", { name: /v2.*当前/ }).click();
  await expect(assistant.getByRole("heading")).toHaveText("阅读助手 · v2");
  await expect(assistant.getByTestId("ask-answer")).toHaveCount(0);
});

test("U4: the reader asks about an excerpt and keeps its own follow-up history", async ({ page }) => {
  await control(page, "/model?mode=ok");
  await projectWithPaper(page, "multipage.pdf");
  await page.getByTestId("paper-row").getByRole("link").click();
  const assistant = page.getByRole("region", { name: "阅读助手" });
  const block = page.getByTestId("block").filter({ hasText: "Marker text 1" });
  await block.evaluate((element) => {
    const text = element.querySelector("span")?.firstChild;
    if (!text) throw new Error("missing source text");
    const range = document.createRange();
    range.setStart(text, 7);
    range.setEnd(text, 11);
    const selection = window.getSelection();
    selection?.removeAllRanges();
    selection?.addRange(range);
    element.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
  });
  await assistant.getByRole("button", { name: "用选区提问" }).click();
  await expect(assistant.getByTestId("ask-selected-text")).toContainText("text");

  async function submit(question: string) {
    const request = page.waitForRequest((candidate) =>
      candidate.method() === "POST" && candidate.url().endsWith("/ask"),
    );
    await assistant.getByTestId("ask-question").fill(question);
    await assistant.getByTestId("ask-submit").click();
    return (await request).postDataJSON();
  }

  const first = await submit("What is this word?");
  expect(first.selection).toMatchObject({ start: 7, end: 11 });
  expect(first.history).toBeUndefined();
  const firstEvidence = assistant.getByTestId("ask-segment").first();
  await firstEvidence.getByText(/有依据/).click();
  await expect(firstEvidence.getByTestId("ask-evidence-text")).toHaveText("text");
  await firstEvidence.getByTestId("ask-evidence-link").click();
  await expect(page.getByTestId("pdf-highlight")).toBeVisible();

  const follow = await submit("Explain that word again");
  expect(follow.selection).toEqual(first.selection);
  expect(follow.history).toEqual([{ question: "What is this word?", answer: "Answer with evidence." }]);
  const conversation = assistant.getByTestId("ask-conversation");
  await conversation.locator("summary").click();
  await conversation.getByRole("button", { name: "What is this word?" }).click();
  await expect(assistant.getByTestId("ask-answer")).toBeVisible();
  await assistant.getByRole("button", { name: "新对话" }).click();
  await expect(assistant.getByTestId("ask-answer")).toHaveCount(0);
  const restarted = await submit("Start over");
  expect(restarted.selection).toEqual(first.selection);
  expect(restarted.history).toBeUndefined();
});

test("K1: long project questions retrieve the last page and open the cited range", async ({
  page,
}) => {
  test.skip(!process.env.E2E_PRIVATE_MODEL_DIR, "requires local E5 weights");
  await control(page, "/model?mode=late_fact");
  await projectWithPaper(page, "late-fact.pdf");
  // Release the indexer's model before the server loads its query model on small test hosts.
  execFileSync(process.env.E2E_PYTHON!, ["-m", "researchos.knowledge_worker", "--drain"], {
    cwd: path.resolve("..", "backend"),
    timeout: 180_000,
  });
  const projectId = new URL(page.url()).pathname.split("/").pop();
  const question = "What success percentage did Orion achieve in validation?";
  const origin = new URL(page.url()).origin;
  await expect.poll(async () => (
    await page.request.post(`/api/v1/projects/${projectId}/knowledge/query`, {
      data: { question, limit: 1 },
      headers: { Origin: origin },
    })
  ).status(), { timeout: 60000 }).toBe(200);
  await ask(page, question);
  await expect(page.getByTestId("ask-answer")).toContainText("从全文索引选取相关段落");
  const first = page.getByTestId("ask-segment").first();
  await first.getByText(/有依据/).click();
  const fact = "The Orion trial achieved a 71 percent success rate in validation runs.";
  await expect(first.getByTestId("ask-evidence-text")).toHaveText(fact);
  await expect(first).toContainText("第 13 页");
  const citation = first.getByTestId("ask-evidence-link");
  await expect(citation).toHaveAttribute("href", new RegExp(`start=0&end=${fact.length}$`));
  await citation.click();
  await expect(page.getByTestId("pdf-preview-highlight")).toBeVisible();
  await expect(page.getByTestId("page-indicator")).toHaveText(/第 13 \/ 13 页/);
});
