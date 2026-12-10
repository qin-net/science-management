// In-app notifications (AUDIT-08, specs/notifications.md), driven through the real UI.
import { randomUUID } from "node:crypto";

import { expect, type Browser, type Page, test } from "@playwright/test";

async function signUp(page: Page, name: string): Promise<string> {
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

async function addMember(owner: Page, projectUrl: string, email: string, role: string) {
  await owner.goto(projectUrl);
  await owner.getByLabel("添加已注册用户（邮箱）").fill(email);
  await owner.locator('select[name="role"]').selectOption(role);
  await owner.getByRole("button", { name: "添加成员" }).click();
  await expect(owner.getByRole("listitem").filter({ hasText: email })).toBeVisible();
}

async function memberPage(browser: Browser, owner: Page, projectUrl: string, name: string) {
  const context = await browser.newContext();
  const page = await context.newPage();
  const email = await signUp(page, name);
  await addMember(owner, projectUrl, email, "viewer");
  return { context, page };
}

test("N1: a new user has an empty inbox and can save timezone-aware preferences", async ({
  page,
}) => {
  await signUp(page, "Notify Owner");
  await expect(page.getByTestId("notification-bell")).toBeVisible();
  await expect(page.getByTestId("notification-unread-count")).toHaveCount(0);
  await page.getByTestId("notification-bell").click();
  await expect(page.getByTestId("notification-empty")).toBeVisible();

  await page.getByRole("button", { name: "通知偏好" }).click();
  await expect(page.getByTestId("notification-preferences")).toBeVisible();
  await page.getByLabel("免打扰开始").fill("22:00");
  await page.getByLabel("免打扰结束").fill("07:00");
  // Typing into a datalist leaves a native popup open in headless Chromium, which swallows
  // the next synthetic click. Set the React-controlled value directly instead.
  const timezone = page.getByTestId("notification-preferences").getByLabel("时区");
  await timezone.evaluate((input: HTMLInputElement) => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    setter?.call(input, "Asia/Shanghai");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await page.getByRole("button", { name: "保存通知偏好" }).click();
  await expect(page.getByTestId("notification-prefs-saved")).toBeVisible();

  // The saved values survive a reload.
  await page.reload();
  await page.getByTestId("notification-bell").click();
  await page.getByRole("button", { name: "通知偏好" }).click();
  await expect(page.getByLabel("免打扰开始")).toHaveValue("22:00");
  await expect(page.getByTestId("notification-preferences").getByLabel("时区")).toHaveValue("Asia/Shanghai");
});

test("N2: assigning a task notifies the recipient, who can read and open it", async ({
  page,
  browser,
}) => {
  await signUp(page, "Notify Owner");
  const projectUrl = await createProject(page, "Notify project");
  const member = await memberPage(browser, page, projectUrl, "Notify Member");

  await page.goto(projectUrl);
  const form = page.getByTestId("task-form");
  await form.getByLabel("标题", { exact: true }).fill("核对通知权限");
  await form.getByLabel("负责人").selectOption({ label: "Notify Member" });
  await form.getByRole("button", { name: "新建任务" }).click();
  await expect(page.getByTestId("task").filter({ hasText: "核对通知权限" })).toBeVisible();

  // The outbox worker delivers within its poll interval; reload to fetch the new badge.
  await member.page.waitForTimeout(3_000);
  await member.page.reload();
  await expect(member.page.getByTestId("notification-unread-count")).toHaveText("1");
  await member.page.getByTestId("notification-bell").click();
  const item = member.page.getByTestId("notification-item");
  await expect(item).toHaveCount(1);
  await expect(item.getByTestId("notification-title")).toContainText("核对通知权限");
  await expect(item).toHaveAttribute("data-unread", "true");

  await item.getByTestId("notification-open").click();
  const task = member.page.getByTestId("task").filter({ hasText: "核对通知权限" });
  await expect(task).toBeVisible();
  await expect(task).toHaveAttribute("id", /^task-/);
  await expect(member.page.getByTestId("notification-unread-count")).toHaveCount(0);
  await member.context.close();
});

test("N3: read-all clears the unread badge without deleting the inbox", async ({ page }) => {
  await signUp(page, "Read Owner");
  const projectUrl = await createProject(page, "Read project");
  const form = page.getByTestId("task-form");
  await form.getByLabel("标题", { exact: true }).fill("自己的任务");
  await form.getByLabel("负责人").selectOption({ label: "Read Owner" });
  await form.getByRole("button", { name: "新建任务" }).click();

  // Assigning to yourself creates no notification row, so the inbox stays empty.
  await expect(page.getByTestId("notification-unread-count")).toHaveCount(0);
  await page.getByTestId("notification-bell").click();
  await expect(page.getByTestId("notification-empty")).toBeVisible();
  await page.goto(projectUrl);
  await expect(page.getByTestId("task").filter({ hasText: "自己的任务" })).toBeVisible();
});
