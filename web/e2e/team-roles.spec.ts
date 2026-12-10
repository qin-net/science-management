// TEAM-02/TEAM-03: assign research roles, capabilities and external expiry in the
// workspace panel; a member sees only shared literature they are authorized for; an
// expired external collaborator is denied with a visible permission error.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Browser, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function signUp(page: Page): Promise<string> {
  const email = `e2e-team-${randomUUID()}@example.com`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Team E2E");
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
  return email;
}

async function createProject(page: Page, name = "Team project"): Promise<string> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return page.url();
}

async function upload(page: Page, file: string) {
  await page.getByTestId("upload-input").setInputFiles(fixture(file));
  await expect(page.getByText("正在上传")).toBeHidden();
}

function localDateTime(offsetMs: number): string {
  const date = new Date(Date.now() + offsetMs);
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 16);
}

async function secondUser(browser: Browser) {
  const context = await browser.newContext();
  const page = await context.newPage();
  const email = await signUp(page);
  return { context, page, email };
}

test("roles, capabilities and expiry drive shared-literature access", async ({ page, browser }) => {
  await signUp(page);
  const projectUrl = await createProject(page, "Shared team project");
  await upload(page, "rotate-0.pdf");
  await upload(page, "rotate-90.pdf");

  const guest = await secondUser(browser);
  const student = await secondUser(browser);

  // Assign a student with the run capability explicitly removed.
  await page.getByLabel("添加协作成员（邮箱）").fill(student.email);
  await page.locator('select[name="team_add_role"]').selectOption("student");
  await page.locator('input[name="team_add_capability_run"]').uncheck();
  await page.getByRole("button", { name: "添加协作成员", exact: true }).click();
  const studentRow = page.getByTestId("team-member-row").filter({ hasText: student.email });
  await expect(studentRow).toBeVisible();
  await expect(studentRow.locator('input[name="team_capability_view"]')).toBeChecked();
  await expect(studentRow.locator('input[name="team_capability_run"]')).not.toBeChecked();

  // Assign an external collaborator with an expiry.
  await page.getByLabel("添加协作成员（邮箱）").fill(guest.email);
  await page.locator('select[name="team_add_role"]').selectOption("external");
  await page
    .locator('input[name="team_add_expiry"]')
    .fill(localDateTime(24 * 60 * 60 * 1000));
  await page.getByRole("button", { name: "添加协作成员", exact: true }).click();
  const guestRow = page.getByTestId("team-member-row").filter({ hasText: guest.email });
  await expect(guestRow).toBeVisible();
  await expect(guestRow.locator('select[name="team_research_role"]')).toHaveValue("external");

  // The owner creates a shared view and adds one of the two papers.
  await page.getByLabel("共享视图名称").fill("团队共享方向");
  await page.getByRole("button", { name: "创建共享视图" }).click();
  const sharedRow = page
    .getByTestId("shared-list-row")
    .filter({ hasText: "团队共享方向" });
  await expect(sharedRow).toBeVisible();
  await sharedRow.getByRole("button", { name: "查看文献" }).click();
  await expect(
    sharedRow.locator('select[name="team_shared_paper"] option'),
  ).toHaveCount(3);
  await sharedRow.locator('select[name="team_shared_paper"]').selectOption({ index: 1 });
  await sharedRow.getByRole("button", { name: "加入共享视图" }).click();
  await expect(sharedRow.getByTestId("shared-paper")).toHaveCount(1);

  // The external collaborator can read the workspace and exactly the shared paper.
  await guest.page.goto(projectUrl);
  await expect(guest.page.getByTestId("team-member-row").filter({ hasText: guest.email })).toBeVisible();
  const guestShared = guest.page
    .getByTestId("shared-list-row")
    .filter({ hasText: "团队共享方向" });
  await expect(guestShared).toBeVisible();
  await expect(guest.page.getByRole("button", { name: "创建共享视图" })).toHaveCount(0);
  await guestShared.getByRole("button", { name: "查看文献" }).click();
  await expect(guestShared.getByTestId("shared-paper")).toHaveCount(1);

  // Expire the collaborator from the settings panel; the next request is denied.
  await guestRow.locator('input[name="team_expires_at"]').fill(
    localDateTime(-24 * 60 * 60 * 1000),
  );
  await guestRow.getByRole("button", { name: "保存角色" }).click();
  await expect(page.locator('.notice.error[role="alert"]')).toHaveCount(0);

  await guest.page.goto(projectUrl);
  const notice = guest.page.locator('.notice.error[role="alert"]');
  await expect(notice).toBeVisible();
  await expect(notice).toContainText("拒绝访问");
  await expect(notice).toContainText("过期");
  await expect(guest.page.getByTestId("shared-paper")).toHaveCount(0);

  await guest.context.close();
  await student.context.close();
});
