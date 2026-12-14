// User memory (specs/017, R1-R4), driven through the real UI against the local fake model.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

const CONTROL = process.env.E2E_CONTROL ?? "";

async function control<T = { count?: number }>(page: Page, route: string): Promise<T> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
  return response.json();
}

test.beforeEach(async ({ page }) => {
  await control(page, "/reset");
});

async function signUp(page: Page) {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("E2E User");
  await page.getByLabel("邮箱").fill(`e2e-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

async function newProject(page: Page, name: string) {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await expect(page.getByRole("link", { name })).toBeVisible();
}

const panel = (page: Page) => page.getByTestId("memories");
const items = (page: Page) => panel(page).getByTestId("memory-item");

async function add(page: Page, text: string, kind: "direction" | "preference" = "direction") {
  await panel(page).getByTestId("memory-kind").selectOption(kind);
  await panel(page).getByTestId("memory-text-input").fill(text);
  await panel(page).getByTestId("memory-add").click();
}

test("R1: add, edit and delete a memory; it stays after a reload", async ({ page }) => {
  await signUp(page);
  await page.goto("/memories");
  await expect(panel(page).getByTestId("memory-privacy")).toContainText("只有你自己能看到");
  await add(page, "  lightweight   vision  ");
  await expect(items(page)).toHaveCount(1);
  await add(page, "Only English papers", "preference");
  await expect(
    panel(page).getByTestId("memory-group-direction").getByTestId("memory-text"),
  ).toHaveText(["lightweight vision"]);
  await expect(
    panel(page).getByTestId("memory-group-preference").getByTestId("memory-text"),
  ).toHaveText(["Only English papers"]);
  await expect(items(page).getByTestId("memory-origin")).toHaveText(["我说的", "我说的"]);
  await expect(panel(page).getByTestId("memory-text-input")).toHaveValue("");

  await add(page, "LIGHTWEIGHT vision");
  await expect(panel(page).getByTestId("memory-error")).toContainText("已有这条记忆");

  const first = items(page).first();
  await first.getByTestId("memory-edit").click();
  await first.getByTestId("memory-edit-text").fill("Lightweight vision on phones");
  await first.getByTestId("memory-edit-kind").selectOption("preference");
  await first.getByTestId("memory-save").click();
  await expect(
    panel(page).getByTestId("memory-group-preference").getByTestId("memory-text"),
  ).toHaveText(["Lightweight vision on phones", "Only English papers"]); // by creation time
  await expect(panel(page).getByTestId("memory-group-direction")).toContainText("还没有");

  await page.reload();
  await expect(items(page).getByTestId("memory-text")).toHaveText([
    "Lightweight vision on phones",
    "Only English papers",
  ]);
  await items(page).last().getByTestId("memory-delete").click();
  await expect(items(page).getByTestId("memory-text")).toHaveText(["Lightweight vision on phones"]);
  await page.reload();
  await expect(items(page).getByTestId("memory-text")).toHaveText(["Lightweight vision on phones"]);
});

test("R2: inferred entries are marked with their projects; confirming makes them mine", async ({
  page,
}) => {
  await signUp(page);
  await control(page, "/model?mode=memory"); // also clears the calls earlier specs left
  await page.goto("/memories");
  await panel(page).getByTestId("memory-infer").click();
  await expect(panel(page).getByTestId("memory-error")).toContainText("没有进行中的项目");
  expect((await control(page, "/model-seen")).count).toBe(0);

  await page.goto("/");
  await newProject(page, "Leaf project");
  await page.goto("/memories");
  await panel(page).getByTestId("memory-infer").click();
  await expect(panel(page).getByTestId("memory-outcome")).toHaveText("新增 2 条，舍弃 1 条。");
  await expect(items(page).getByTestId("memory-text")).toHaveText([
    "Leaf disease on phones",
    "Recent English papers",
  ]);
  await expect(items(page).getByTestId("memory-origin")).toHaveText(["AI 推断", "AI 推断"]);
  await expect(items(page).first().getByTestId("memory-basis")).toHaveText("依据：Leaf project");

  await items(page).first().getByTestId("memory-confirm").click();
  await expect(items(page).first().getByTestId("memory-origin")).toHaveText("我说的");
  await expect(items(page).first().getByTestId("memory-text")).toHaveText("Leaf disease on phones");
  await expect(items(page).first().getByTestId("memory-basis")).toHaveCount(0);
  await expect(items(page).first().getByTestId("memory-confirm")).toHaveCount(0);
  await page.reload();
  await expect(items(page).getByTestId("memory-origin")).toHaveText(["我说的", "AI 推断"]);
});

test("R3: another user does not see my memories", async ({ page, browser }) => {
  await signUp(page);
  await page.goto("/memories");
  await add(page, "my-private-direction");
  await expect(items(page)).toHaveCount(1);

  const other = await browser.newContext();
  const second = await other.newPage();
  await signUp(second);
  await second.goto("/memories");
  await expect(panel(second).getByTestId("memory-group-direction")).toContainText("还没有");
  await expect(second.getByText("my-private-direction")).toHaveCount(0);
  await other.close();
});

test("R4: model text stays text; a failed inference shows an error and changes nothing", async ({
  page,
}) => {
  await signUp(page);
  await newProject(page, "Leaf project");
  await page.goto("/memories");
  await add(page, "kept");
  await control(page, "/model?mode=memory_hostile");
  await panel(page).getByTestId("memory-infer").click();
  await expect(items(page)).toHaveCount(3);
  await expect(items(page).nth(1).getByTestId("memory-text")).toHaveText(
    "<img src=x onerror=window.__pwned=1>Leaf disease on phones",
  );
  expect(await page.evaluate(() => (window as { __pwned?: number }).__pwned)).toBeUndefined();
  await expect(panel(page).locator("img")).toHaveCount(0);

  await control(page, "/model?mode=down");
  await panel(page).getByTestId("memory-infer").click();
  await expect(panel(page).getByTestId("memory-error")).toContainText("模型服务暂时不可用");
  await expect(panel(page).getByTestId("memory-outcome")).toHaveCount(0);
  await expect(items(page)).toHaveCount(3);
});
