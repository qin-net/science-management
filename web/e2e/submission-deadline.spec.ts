// Submission deadlines and the home countdown (specs/submission-deadline.md, V1-V4).
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

test.use({ timezoneId: "Asia/Shanghai", locale: "zh-CN" });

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

async function createProject(page: Page, name: string): Promise<string> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return page.url();
}

const form = (page: Page) => page.getByTestId("submission-form");

async function addSubmission(
  page: Page,
  venue: string,
  local: string,
  source: string,
  verified?: string,
) {
  await form(page).getByLabel("会议或期刊名称").fill(venue);
  await form(page).getByLabel(/截止时间/).fill(local);
  await form(page).getByLabel(/日期来源/).fill(source);
  if (verified) await form(page).getByLabel(/核实时间/).fill(verified);
  await form(page).getByRole("button", { name: "登记投稿" }).click();
  await expect(form(page).getByLabel("会议或期刊名称")).toHaveValue("");
}

/** The browser's own local "YYYY-MM-DDTHH:mm" for now plus an offset, so no clock is assumed. */
function localAfter(page: Page, minutes: number): Promise<string> {
  return page.evaluate((offset) => {
    const d = new Date(Date.now() + offset * 60_000);
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }, minutes);
}

test("V1: a submission is added and counted down on the home page with its source", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page, "Deadline lab");
  await expect(page.getByTestId("submissions-empty")).toBeVisible();

  const minutes = 3 * 1440 + 2 * 60 + 30;
  await addSubmission(
    page,
    "NeurIPS 2030",
    await localAfter(page, minutes),
    "https://example.org/cfp",
    await localAfter(page, -60),
  );

  const row = page.getByTestId("submission");
  await expect(row).toHaveCount(1);
  await expect(row.getByTestId("submission-venue")).toHaveText("NeurIPS 2030");
  await expect(row.getByTestId("submission-time")).toContainText("Asia/Shanghai");
  await expect(row.getByTestId("submission-source")).toHaveText(
    "日期来源：https://example.org/cfp",
  );
  await expect(row.getByTestId("submission-verified")).toBeVisible();

  await page.goto("/");
  const card = page.getByTestId("next-submission");
  await expect(card.getByTestId("next-submission-venue")).toHaveText("NeurIPS 2030");
  await expect(card.getByTestId("next-submission-countdown")).toHaveText("还有 3 天 2 小时");
  await expect(card.getByTestId("next-submission-detail")).toContainText("Deadline lab");
  await expect(card.getByTestId("next-submission-detail")).toContainText("Asia/Shanghai");
  await expect(card.getByTestId("next-submission-source")).toContainText(
    "https://example.org/cfp",
  );
  await expect(card.getByTestId("next-submission-verified")).toBeVisible();

  await page.reload();
  await expect(card.getByTestId("next-submission-countdown")).toHaveText("还有 3 天 2 小时");
  await card.getByTestId("next-submission-venue").click();
  await expect(page.getByRole("heading", { name: "Deadline lab", level: 1 })).toBeVisible();
  await expect(page.getByTestId("submission-venue")).toHaveText("NeurIPS 2030");
});

test("V2: editing the venue updates the project page and the home panel", async ({ page }) => {
  await signUp(page);
  const url = await createProject(page, "Edits");
  await addSubmission(page, "Old venue", await localAfter(page, 120), "source one");

  await page.getByTestId("submission-edit").click();
  await page.getByTestId("submission").getByLabel("会议或期刊名称").fill("New venue");
  await page.getByTestId("submission").getByRole("button", { name: "保存" }).click();
  await expect(page.getByTestId("submission-venue")).toHaveText("New venue");

  await page.goto("/");
  await expect(page.getByTestId("next-submission-venue")).toHaveText("New venue");
  await page.goto(url);
  await expect(page.getByTestId("submission-venue")).toHaveText("New venue");
});

test("V3: deleting the last submission restores both empty states", async ({ page }) => {
  await signUp(page);
  await createProject(page, "Delete");
  await addSubmission(page, "To delete", await localAfter(page, 60), "source");

  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByTestId("submission-delete").click();
  await expect(page.getByTestId("submission")).toHaveCount(0);
  await expect(page.getByTestId("submissions-empty")).toBeVisible();

  await page.goto("/");
  await expect(page.getByTestId("next-submission-empty")).toHaveText("没有登记投稿");
});

test("V4: a workspace without submissions prints no placeholders", async ({ page }) => {
  await signUp(page);
  await createProject(page, "Empty");
  await page.goto("/");
  const card = page.getByTestId("next-submission");
  await expect(card.getByTestId("next-submission-empty")).toHaveText("没有登记投稿");
  const text = (await card.innerText()) + (await page.getByTestId("activity").innerText());
  expect(text).not.toMatch(/NaN|undefined|null/);
});
