import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, test } from "@playwright/test";

test("S024 links a source, compares draft versions and retains the historical text", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Writing tester");
  await page.getByLabel("邮箱").fill(`writing-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Writing fixture");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Writing fixture" }).first().click();
  const materials = page.getByRole("region", { name: "项目资料" });
  await expect(materials.getByRole("heading", { name: "稿件 · 0" })).toBeVisible();
  await expect(materials.getByRole("heading", { name: "归档成果 · 0" })).toBeVisible();
  await materials.getByRole("link", { name: "研究目标与背景" }).click();
  await expect(page).toHaveURL(/#project-information$/);
  await page.getByTestId("upload-input").setInputFiles(path.join(process.env.E2E_FIXTURES ?? "", "multipage.pdf"));
  await expect(page.getByTestId("paper-row").getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "新建研究问题" }).click();
  await questions.getByLabel("问题", { exact: true }).fill("What can we cite?");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
  const writing = questions.getByRole("region", { name: "写作工作区" });
  await writing.getByRole("button", { name: "新建稿件" }).click();
  await writing.getByLabel("稿件标题").fill("Methods");
  await writing.getByLabel("大纲", { exact: true }).fill("Introduction and methods");
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill(
    "Original paragraph [[cite:marker]]\n实验结论 \\input{private.txt}",
  );
  await writing.getByLabel("引用文献").selectOption({ index: 1 });
  await writing.getByLabel("引用页码").fill("2");
  await writing.getByLabel("引用原文").selectOption({ label: "Marker text 2" });
  await writing.getByLabel("引用键", { exact: true }).fill("marker");
  await writing.getByRole("button", { name: "绑定引用键" }).click();
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
  await expect(writing.getByRole("link", { name: "打开原 PDF" })).toHaveAttribute("href", /\/file#page=2$/);
  await writing.getByRole("button", { name: "修订当前稿件" }).click();
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill("Revised paragraph [[cite:marker]]");
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
  await writing.getByLabel("与另一版本比较").selectOption("1");
  const diff = writing.getByRole("region", { name: "稿件修改差异" });
  await expect(diff).toContainText("-Original paragraph");
  await expect(diff).toContainText("+Revised paragraph");

  await materials.getByRole("button", { name: "刷新项目资料" }).click();
  const index = materials.getByRole("region", { name: "稿件索引" });
  await expect(index).toContainText("稿件 · 1");
  await expect(index).toContainText("第 2 版");
  await expect(index).toContainText("What can we cite?");
  await index.getByRole("button", { name: "查看稿件" }).click();
  const indexedWriting = index.getByRole("region", { name: "写作工作区" });
  await expect(indexedWriting).toContainText("Revised paragraph");
  await indexedWriting.getByRole("button", { name: "修订当前稿件" }).click();
  await indexedWriting.getByLabel("稿件标题").fill("Updated methods");
  await indexedWriting.getByRole("button", { name: "保存稿件新版本" }).click();
  await expect(index.locator("li > div > strong").first()).toHaveText("Updated methods");
  await expect(index).toContainText("第 3 版");
  await page.route("**/materials?*", (route) => route.fulfill({ status: 503 }));
  await page.reload();
  await expect(materials.getByRole("alert")).toBeVisible();
  await page.unroute("**/materials?*");
  await materials.getByRole("button", { name: "刷新项目资料" }).click();
  await expect(index).toContainText("Updated methods");
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
  await writing.getByLabel("打开稿件版本").selectOption("1");
  await expect(writing.getByText("Original paragraph [[cite:marker]]").first()).toBeVisible();
  const pdfEnabled = process.env.E2E_MANUSCRIPT_PDF === "1";
  for (const format of pdfEnabled ? ["docx", "tex", "pdf"] : ["docx", "tex"]) {
    const downloaded = page.waitForEvent("download");
    await writing.getByRole("button", { name: `导出 ${format.toUpperCase()}` }).click();
    const file = await downloaded;
    expect(file.suggestedFilename()).toMatch(new RegExp(`-v1\\.${format}$`));
    execFileSync(process.env.E2E_PYTHON ?? "python3", [
      path.resolve(process.cwd(), "../scripts/check_manuscript_export.py"),
      (await file.path())!, format,
    ]);
  }
  if (!pdfEnabled) {
    await page.route("**/manuscript/versions/1/export?format=pdf", (route) => route.fulfill({
      status: 503, json: { error: { code: "manuscript_pdf_unavailable" } },
    }));
    await writing.getByRole("button", { name: "导出 PDF" }).click();
    await expect(writing.getByRole("alert")).toContainText("PDF 编译环境或中文字体尚不可用");
  }
});
