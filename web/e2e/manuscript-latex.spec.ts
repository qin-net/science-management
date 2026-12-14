import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Browser, type BrowserContext, type Locator, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function signUp(page: Page, displayName = "LaTeX tester"): Promise<string> {
  const email = `latex-${randomUUID()}@example.com`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill(displayName);
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
  return email;
}

async function secondUser(browser: Browser): Promise<{ context: BrowserContext; page: Page; email: string }> {
  const context = await browser.newContext();
  const page = await context.newPage();
  const email = await signUp(page, "LaTeX viewer");
  return { context, page, email };
}

async function saveSource(page: Page, latex: Locator, source: string) {
  const box = latex.getByTestId("latex-source");
  await box.fill(source);
  const saved = page.waitForResponse(
    (response) =>
      response.request().method() === "PUT" &&
      response.url().includes("/manuscript/latex") &&
      response.status() === 200,
  );
  await latex.getByRole("button", { name: "保存 LaTeX 新版本" }).click();
  await saved;
}

test("WRITE-03/04 edits and versions LaTeX, lints lines, completes real keys and switches templates", async ({
  browser,
  page,
}) => {
  test.setTimeout(180_000);
  await signUp(page);
  await page.getByLabel("项目名称").fill("LaTeX fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "LaTeX fixture" }).first().click();
  await expect(page.getByRole("heading", { name: "LaTeX fixture", level: 1 })).toBeVisible();
  const projectUrl = page.url();

  await page.getByTestId("upload-input").setInputFiles(fixture("multipage.pdf"));
  await expect(page.getByTestId("paper-row").getByTestId("job-status")).toHaveAttribute(
    "data-status",
    "succeeded",
  );
  await page.getByTestId("paper-row").getByRole("link").click();
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  await page.getByLabel(/^标题/).fill("Citable paper");
  await page.getByLabel("BibTeX 引用键").fill("Lit-2026_A");
  const savedPaper = page.waitForResponse((response) => response.request().method() === "PATCH");
  await page.getByRole("button", { name: "保存信息" }).click();
  expect((await savedPaper).status()).toBe(200);
  await page.goto(projectUrl);

  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "新建研究问题" }).click();
  await questions.getByLabel("问题", { exact: true }).fill("How do we compile?");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
  const writing = questions.getByRole("region", { name: "写作工作区" });
  await writing.getByRole("button", { name: "新建稿件" }).click();
  await writing.getByLabel("稿件标题").fill("LaTeX methods");
  await writing.getByLabel("大纲", { exact: true }).fill("Methods");
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill("Draft body.");
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();

  const latex = writing.getByTestId("manuscript-latex");
  await expect(latex.getByTestId("latex-source")).toBeVisible();
  const v1 = [
    String.raw`\documentclass{article}`,
    String.raw`\begin{document}`,
    String.raw`Version one \cite{Lit-2026_A}`,
    String.raw`\end{document}`,
  ].join("\n");
  await saveSource(page, latex, v1);
  await expect(latex.getByLabel("查看 LaTeX 历史版本")).toContainText("第 1 版");

  const v2 = v1.replace("Version one", "Version two");
  await saveSource(page, latex, v2);
  await expect(latex.getByLabel("查看 LaTeX 历史版本")).toContainText("第 2 版");
  await latex.getByLabel("查看 LaTeX 历史版本").selectOption("1");
  await expect(latex.getByTestId("latex-history-source")).toContainText("Version one");
  await latex.getByRole("button", { name: "返回当前编辑" }).click();

  const lintSource = [
    String.raw`\documentclass{article}`,
    String.raw`\begin{document}`,
    String.raw`\section{Introduction`,
    String.raw`\end{document}`,
  ].join("\n");
  await latex.getByTestId("latex-source").fill(lintSource);
  await latex.getByRole("button", { name: "检查 LaTeX" }).click();
  await expect(latex.locator('[data-testid="latex-diagnostic"][data-line="3"]')).toContainText(
    "花括号",
  );

  await latex.getByRole("button", { name: "编译预览" }).click();
  await expect(latex.getByTestId("latex-compile-state")).toContainText("编译器不可用");
  await expect(latex.getByTestId("latex-compile-state")).toContainText(
    "未配置隔离的 LaTeX 编译器",
  );

  const insertionBase = [
    String.raw`\documentclass{article}`,
    String.raw`\begin{document}`,
    "",
    String.raw`\end{document}`,
  ].join("\n");
  await latex.getByTestId("latex-source").fill(insertionBase);
  await latex.getByTestId("latex-source").evaluate((element) => {
    const box = element as HTMLTextAreaElement;
    box.setSelectionRange(box.value.length, box.value.length);
  });
  await latex.getByTestId("latex-bibtex-completion").filter({ hasText: "Lit-2026_A" }).click();
  expect(await latex.getByTestId("latex-source").inputValue()).toContain(
    String.raw`\cite{Lit-2026_A}`,
  );

  await latex.getByLabel("切换到模板").selectOption("article-zh");
  await latex.getByRole("button", { name: "预览模板切换" }).click();
  await expect(latex.getByTestId("latex-switch-preview")).toContainText("ctexart");

  // A viewer can read and lint but cannot save.
  const guest = await secondUser(browser);
  await page.getByLabel("添加已注册用户（邮箱）").fill(guest.email);
  await page.locator('select[name="role"]').selectOption("viewer");
  await page.getByRole("button", { name: "添加成员" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: guest.email })).toBeVisible();
  await guest.page.goto(projectUrl);
  const guestQuestions = guest.page.getByRole("region", { name: "研究问题" });
  await guestQuestions.getByRole("button", { name: "打开写作工作区" }).click();
  const guestLatex = guest.page.getByTestId("manuscript-latex");
  await expect(guestLatex.getByRole("button", { name: "保存 LaTeX 新版本" })).toBeDisabled();
  await expect(guestLatex.getByText("只读成员可以查看和检查，不能保存。")).toBeVisible();
  await guest.context.close();

  // An archived project is read-only even for its owner.
  await page.getByRole("button", { name: "归档项目" }).click();
  await expect(page.getByTestId("project-archived")).toBeVisible();
  await page.reload();
  await expect(page.getByTestId("project-archived")).toBeVisible();
  const archivedQuestions = page.getByRole("region", { name: "研究问题" });
  await archivedQuestions.getByRole("button", { name: "打开写作工作区" }).click();
  const archivedLatex = page.getByTestId("manuscript-latex");
  await expect(archivedLatex.getByRole("button", { name: "保存 LaTeX 新版本" })).toBeDisabled();
});
