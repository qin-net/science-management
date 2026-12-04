// WRITE-07 (specs/writing-polish): select text in the manuscript editor, see the original and
// one suggestion, replace only the selection on accept, translate both ways, and keep text on
// failure. The fake model echoes the selection and appends a visible mark, so citation markers
// come back verbatim.
import { randomUUID } from "node:crypto";

import { expect, type Locator, type Page, test } from "@playwright/test";

const CONTROL = process.env.E2E_CONTROL ?? "";

const DRAFT = "We analyze the results [12] and report them.";
const SELECTED = "We analyze the results [12]";
const POLISHED = `${SELECTED}（已润色）`;
const ZH = `${POLISHED}（已译为中文）`;
const EN = `${ZH}（已译为英文）`;

async function control(page: Page, route: string): Promise<void> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
}

/** Select an exact substring the way a drag would, then let React see the selection. */
async function selectIn(locator: Locator, text: string): Promise<void> {
  await locator.evaluate((element, needle) => {
    const area = element as HTMLTextAreaElement;
    const start = area.value.indexOf(needle);
    if (start < 0) throw new Error(`not in the textarea: ${needle}`);
    area.focus();
    area.setSelectionRange(start, start + needle.length);
    area.dispatchEvent(new Event("select", { bubbles: true }));
    area.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
    area.dispatchEvent(new KeyboardEvent("keyup", { bubbles: true }));
  }, text);
}

async function signUpAndOpen(page: Page): Promise<void> {
  const name = "Writing polish fixture";
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Polish tester");
  await page.getByLabel("邮箱").fill(`polish-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "新建研究问题" }).click();
  await questions.getByLabel("问题", { exact: true }).fill("How should we phrase this?");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
}

async function openVersionOne(page: Page): Promise<Locator> {
  const questions = page.getByRole("region", { name: "研究问题" });
  const writing = questions.getByRole("region", { name: "写作工作区" });
  await writing.getByRole("button", { name: "新建稿件" }).click();
  await writing.getByLabel("稿件标题").fill("Methods");
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill(DRAFT);
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
  await writing.getByRole("button", { name: "修订当前稿件" }).click();
  return writing;
}

test("WRITE-07 polishes, translates both ways and leaves text alone on failure", async ({ page }) => {
  await control(page, "/model?mode=suggestion");
  await signUpAndOpen(page);
  let writing = await openVersionOne(page);
  let draft = writing.getByRole("textbox", { name: "草稿", exact: true });

  await selectIn(draft, SELECTED);
  await expect(writing.getByTestId("suggestion-selection")).toContainText("已选");
  await writing.getByRole("button", { name: "润色所选文本" }).click();
  const result = writing.getByTestId("suggestion-result");
  await expect(result.getByTestId("suggestion-original")).toHaveText(SELECTED);
  await expect(result.getByTestId("suggestion-text")).toHaveText(POLISHED);
  await expect(result).toContainText("引用标记已保留");
  // Showing a suggestion is not applying it: the stored and local text stay as they were.
  await expect(draft).toHaveValue(DRAFT);

  await result.getByRole("button", { name: "应用建议" }).click();
  await expect(draft).toHaveValue(`${POLISHED} and report them.`);
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();

  // The next suggestion is bound to the newly saved version and translates English to Chinese.
  await writing.getByRole("button", { name: "修订当前稿件" }).click();
  draft = writing.getByRole("textbox", { name: "草稿", exact: true });
  await selectIn(draft, POLISHED);
  await writing.getByLabel("翻译目标语言").selectOption("zh");
  await writing.getByRole("button", { name: "翻译所选文本" }).click();
  await expect(result.getByTestId("suggestion-text")).toHaveText(ZH);
  await result.getByRole("button", { name: "应用建议" }).click();
  await expect(draft).toHaveValue(`${ZH} and report them.`);
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();

  // And Chinese to English on the next version.
  await writing.getByRole("button", { name: "修订当前稿件" }).click();
  draft = writing.getByRole("textbox", { name: "草稿", exact: true });
  await selectIn(draft, ZH);
  await writing.getByLabel("翻译目标语言").selectOption("en");
  await writing.getByRole("button", { name: "翻译所选文本" }).click();
  await expect(result.getByTestId("suggestion-text")).toHaveText(EN);
  await result.getByRole("button", { name: "放弃建议" }).click();

  // A failed model call shows the repo's Chinese message and changes no text.
  await control(page, "/model?mode=down");
  await selectIn(draft, ZH);
  await writing.getByRole("button", { name: "润色所选文本" }).click();
  await expect(writing.getByRole("alert")).toContainText("模型服务暂时不可用");
  await expect(draft).toHaveValue(`${ZH} and report them.`);
});
