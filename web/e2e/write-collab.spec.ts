// WRITE-02: manuscript comments and the collaborative room, driven through two real browsers.
// If a deployment blocks a second context, the WebSocket path itself is still covered by
// backend/tests/test_write_collab.py; this spec always verifies the explicit transport label.
import { randomUUID } from "node:crypto";

import { expect, type BrowserContext, type Locator, type Page, test } from "@playwright/test";

async function signUp(page: Page, name: string): Promise<string> {
  const email = `collab-${randomUUID()}@example.com`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill(name);
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
  return email;
}

async function createProject(page: Page, name: string): Promise<string> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return page.url();
}

async function createManuscript(page: Page) {
  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "新建研究问题" }).click();
  await questions.getByLabel("问题", { exact: true }).fill("How do collaborators edit?");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
  const writing = questions.getByRole("region", { name: "写作工作区" });
  await writing.getByRole("button", { name: "新建稿件" }).click();
  await writing.getByLabel("稿件标题").fill("Collaboration manuscript");
  await writing.getByLabel("大纲", { exact: true }).fill("Introduction");
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill(
    "这是协作测试句，需要两位作者一起补充。",
  );
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
  await expect(writing.getByTestId("write-collab")).toBeVisible();
  return writing;
}

async function selectSource(writing: Locator, quote: string) {
  await writing.getByTestId("comment-source").evaluate((element, target) => {
    const area = element as HTMLTextAreaElement;
    const start = area.value.indexOf(String(target));
    if (start < 0) throw new Error(`quote not found: ${String(target)}`);
    area.focus();
    area.setSelectionRange(start, start + String(target).length);
    area.dispatchEvent(new Event("select", { bubbles: true }));
    area.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
  }, quote);
}

async function invite(
  owner: Page,
  email: string,
): Promise<void> {
  const members = owner
    .locator("section.panel")
    .filter({ has: owner.getByRole("heading", { name: "工作区成员" }) });
  await members.getByLabel("添加已注册用户（邮箱）").fill(email);
  await members.getByLabel("角色").selectOption("member");
  await members.getByRole("button", { name: "添加成员" }).click();
  await expect(members).toContainText(email);
}

async function openWriting(page: Page, projectUrl: string) {
  await page.goto(projectUrl);
  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
  return questions.getByRole("region", { name: "写作工作区" });
}

test("S-WRITE-02 comments, replies, resolve and collaboration transport", async ({ browser }) => {
  const ownerContext: BrowserContext = await browser.newContext();
  const memberContext: BrowserContext = await browser.newContext();
  const owner = await ownerContext.newPage();
  const member = await memberContext.newPage();

  await signUp(owner, "Owner writer");
  const projectUrl = await createProject(owner, "Collab fixture");
  const ownerWriting = await createManuscript(owner);
  const quote = "协作测试句";

  await selectSource(ownerWriting, quote);
  await expect(ownerWriting.getByTestId("comment-selection")).toContainText(quote);
  await ownerWriting.getByLabel("批注内容", { exact: true }).fill("请补充数据来源。");
  await ownerWriting.getByRole("button", { name: "添加批注" }).click();
  const ownerThread = ownerWriting.getByTestId("comment-thread").first();
  await expect(ownerThread).toContainText(quote);
  await expect(ownerThread).toContainText("请补充数据来源。");

  // A second account joins the same workspace and sees the version-scoped thread.
  const memberEmail = await signUp(member, "Second writer");
  await invite(owner, memberEmail);
  const memberWriting = await openWriting(member, projectUrl);
  await expect(memberWriting.getByTestId("write-collab")).toBeVisible();
  const memberThread = memberWriting.getByTestId("comment-thread").first();
  await expect(memberThread).toContainText(quote);
  await memberThread.getByLabel("回复这条批注").fill("已补充实验记录编号。");
  await memberThread.getByRole("button", { name: "发送回复" }).click();
  await expect(memberThread).toContainText("已补充实验记录编号。");

  // The author can edit their own reply; the other member does not get that control.
  await memberThread.getByRole("button", { name: "编辑" }).click();
  await memberThread.getByLabel("编辑这条批注").fill("已补充实验记录编号与日期。");
  await memberThread.getByRole("button", { name: "保存修改" }).click();
  await expect(memberThread).toContainText("已补充实验记录编号与日期。");

  await ownerWriting.getByRole("button", { name: "标记已解决" }).click();
  await expect(ownerWriting.getByTestId("comment-thread").first()).toContainText("已解决");
  await expect(
    ownerWriting.getByTestId("comment-thread").first().getByRole("button", { name: "编辑" }),
  ).toHaveCount(0);

  // Collaboration must state what transport is actually in use.
  const ownerStatus = ownerWriting.getByTestId("collab-status");
  const memberStatus = memberWriting.getByTestId("collab-status");
  await expect.poll(() => ownerStatus.getAttribute("data-transport"), { timeout: 15_000 }).toMatch(
    /^(websocket|polling|offline)$/,
  );
  await expect(ownerStatus).toContainText(/实时协作已连接|轮询回退|协作连接中断/);
  await expect(memberStatus).toContainText(/实时协作已连接|轮询回退|协作连接中断/);

  const initButton = ownerWriting.getByRole("button", { name: "用当前稿件草稿初始化协作文档" });
  if (await initButton.isVisible()) await initButton.click();
  const ownerEditor = ownerWriting.getByRole("textbox", { name: "协作草稿编辑器" });
  await ownerEditor.click();
  await owner.keyboard.press("Control+End");
  await owner.keyboard.type("协作增量");
  const memberEditor = memberWriting.getByRole("textbox", { name: "协作草稿编辑器" });
  await expect(memberEditor).toContainText("协作增量", { timeout: 20_000 });

  // Snapshots are versioned documents; restore copies instead of overwriting the manuscript.
  await ownerWriting.getByTestId("collab-save-snapshot").click();
  await expect(ownerWriting.getByTestId("collab-snapshot").first()).toContainText("第 1 版");
  await ownerWriting
    .getByTestId("collab-snapshot")
    .first()
    .getByRole("button", { name: "恢复为新快照" })
    .click();
  await expect(ownerWriting.getByTestId("collab-snapshot").first()).toContainText("第 2 版");

  await ownerContext.close();
  await memberContext.close();
});
