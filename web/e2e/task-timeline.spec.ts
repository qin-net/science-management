// Task timeline and calendar (specs/042, S7-S12), driven through the real UI.
import { randomUUID } from "node:crypto";

import { expect, type Browser, type Locator, type Page, test } from "@playwright/test";

const DAYS = 56;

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

async function createProject(page: Page, name = "Schedule project"): Promise<string> {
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

async function otherUser(browser: Browser, owner: Page, projectUrl: string, role: string, name: string) {
  const context = await browser.newContext();
  const page = await context.newPage();
  const email = await signUp(page, name);
  await addMember(owner, projectUrl, email, role);
  return { context, page };
}

const form = (page: Page) => page.getByTestId("task-form");
const schedule = (page: Page) => page.getByTestId("task-schedule");

function iso(offset: number): string {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}

/** A date inside the current month, so a multi-day span never leaves the shown grid. */
function dayOfMonth(day: number): string {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${String(day).padStart(2, "0")}`;
}

async function addTask(
  page: Page,
  title: string,
  dates: { start?: string; due?: string } = {},
) {
  await form(page).getByLabel("标题", { exact: true }).fill(title);
  if (dates.start) await form(page).getByLabel("开始日期").fill(dates.start);
  if (dates.due) await form(page).getByLabel("期限").fill(dates.due);
  await form(page).getByRole("button", { name: "新建任务" }).click();
  await expect(form(page).getByLabel("标题", { exact: true })).toHaveValue("");
}

async function openTimeline(page: Page) {
  await page.getByTestId("tasks-view-timeline").click();
  await expect(schedule(page).getByTestId("gantt")).toBeVisible();
}

async function openCalendar(page: Page) {
  await page.getByTestId("tasks-view-calendar").click();
  await expect(schedule(page).getByTestId("calendar")).toBeVisible();
}

const bar = (page: Page, title: string) =>
  page.getByTestId("task-bar").filter({ hasText: title });

async function dragBy(page: Page, target: Locator, days: number, from: "body" | "left" | "right" = "body") {
  const handle = from === "left" ? ".gantt-handle.left" : from === "right" ? ".gantt-handle.right" : null;
  const source = handle ? target.locator(handle) : target;
  await target.scrollIntoViewIfNeeded();
  const box = await source.boundingBox();
  if (!box) throw new Error("the drag source has no box");
  const trackWidth = await target.evaluate(
    (element) => element.parentElement?.getBoundingClientRect().width ?? 0,
  );
  const dx = (days * trackWidth) / DAYS;
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + dx, y, { steps: 12 });
  await page.mouse.up();
}

async function taskOf(page: Page, projectId: string, title: string) {
  const response = await page.request.get(`/api/v1/projects/${projectId}/tasks?limit=200`);
  expect(response.ok()).toBeTruthy();
  const pageData = await response.json();
  const found = pageData.items.find((item: { title: string }) => item.title === title);
  expect(found, `task ${title}`).toBeTruthy();
  return found;
}

test("S7: the timeline places spans, single dates and undated tasks differently", async ({ page }) => {
  await signUp(page);
  await createProject(page);
  await addTask(page, "跨一周", { start: iso(-3), due: iso(2) });
  await addTask(page, "只有期限", { due: iso(1) });
  await addTask(page, "只有开始", { start: iso(-1) });
  await addTask(page, "未排期");

  await openTimeline(page);
  await expect(page.getByTestId("task-bar")).toHaveCount(3);
  await expect(bar(page, "跨一周")).toHaveAttribute("data-start", iso(-3));
  await expect(bar(page, "跨一周")).toHaveAttribute("data-due", iso(2));
  await expect(bar(page, "只有期限")).toHaveAttribute("data-start", iso(1));
  await expect(bar(page, "只有期限")).toHaveAttribute("data-due", iso(1));
  await expect(bar(page, "只有开始")).toHaveAttribute("data-start", iso(-1));
  await expect(bar(page, "只有开始")).toHaveAttribute("data-due", iso(-1));
  const undated = page.getByTestId("task-undated");
  await expect(undated).toBeVisible();
  await expect(undated).toContainText("未排期");
  await expect(undated).not.toContainText("跨一周");

  await page.getByTestId("timeline-next").click();
  await expect(bar(page, "跨一周")).toHaveCount(0);
  await page.getByTestId("timeline-today").click();
  await expect(bar(page, "跨一周")).toHaveCount(1);
});

test("S8: dragging moves both dates, resizing moves one edge, and a zero move saves nothing", async ({
  page,
}) => {
  await signUp(page);
  const url = await createProject(page);
  const projectId = new URL(url).pathname.split("/")[2];
  await addTask(page, "拖动我", { start: iso(0), due: iso(2) });
  await openTimeline(page);

  await dragBy(page, bar(page, "拖动我"), 3);
  await expect(bar(page, "拖动我")).toHaveAttribute("data-start", iso(3));
  await expect(bar(page, "拖动我")).toHaveAttribute("data-due", iso(5));

  await dragBy(page, bar(page, "拖动我"), 2, "right");
  await expect(bar(page, "拖动我")).toHaveAttribute("data-start", iso(3));
  await expect(bar(page, "拖动我")).toHaveAttribute("data-due", iso(7));

  await dragBy(page, bar(page, "拖动我"), -1, "left");
  await expect(bar(page, "拖动我")).toHaveAttribute("data-start", iso(2));
  await expect(bar(page, "拖动我")).toHaveAttribute("data-due", iso(7));

  const before = await taskOf(page, projectId, "拖动我");
  await dragBy(page, bar(page, "拖动我"), 0);
  const after = await taskOf(page, projectId, "拖动我");
  expect(after.version).toBe(before.version);
  expect(after.start_date).toBe(iso(2));
  expect(after.due_date).toBe(iso(7));

  await page.reload();
  await openTimeline(page);
  await expect(bar(page, "拖动我")).toHaveAttribute("data-start", iso(2));
  await expect(bar(page, "拖动我")).toHaveAttribute("data-due", iso(7));
});

test("S9: a viewer sees the bars and calendar but no drag handles or date editor", async ({
  browser,
  page,
}) => {
  await signUp(page);
  const projectUrl = await createProject(page);
  await addTask(page, "只读任务", { start: iso(0), due: iso(0) });
  const viewer = await otherUser(browser, page, projectUrl, "viewer", "Viewer");

  await viewer.page.goto(projectUrl);
  await openTimeline(viewer.page);
  const viewerBar = bar(viewer.page, "只读任务");
  await expect(viewerBar).toBeVisible();
  await expect(viewerBar).toHaveAttribute("data-editable", "false");
  await expect(viewerBar.locator(".gantt-handle")).toHaveCount(0);
  await expect(viewer.page.getByTestId("task-dates-edit")).toHaveCount(0);

  await openCalendar(viewer.page);
  await expect(viewer.page.getByTestId("calendar-chip").filter({ hasText: "只读任务" })).toHaveCount(1);
  await viewer.context.close();
});

test("S10: a stale drag reports the conflict and reloads the other tab's dates", async ({
  browser,
  page,
}) => {
  await signUp(page);
  const projectUrl = await createProject(page);
  await addTask(page, "并发任务", { start: iso(0), due: iso(2) });

  const other = await page.context().newPage();
  await other.goto(projectUrl);
  await openTimeline(page);
  await openTimeline(other);

  await page.getByTestId("task-dates-edit").first().click();
  const editor = schedule(page).locator(".schedule-dates");
  await editor.getByLabel("开始日期").fill(iso(1));
  await editor.getByLabel("期限").fill(iso(3));
  await editor.getByRole("button", { name: "保存日期" }).click();
  await expect(bar(page, "并发任务")).toHaveAttribute("data-start", iso(1));

  await dragBy(other, bar(other, "并发任务"), 2);
  await expect(other.getByTestId("schedule-message")).toContainText("已被他人修改");
  await expect(bar(other, "并发任务")).toHaveAttribute("data-start", iso(1));
  await expect(bar(other, "并发任务")).toHaveAttribute("data-due", iso(3));
  await other.close();
});

test("S11: the calendar repeats a span on every day, caps the chips and lists the day", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page);
  const base = dayOfMonth(5);
  await addTask(page, "同日一", { due: base });
  await addTask(page, "同日二", { due: base });
  await addTask(page, "同日三", { due: base });
  await addTask(page, "同日四", { due: base });
  await addTask(page, "跨五天", { start: base, due: dayOfMonth(9) });

  await openCalendar(page);
  await expect(page.getByTestId("calendar-chip").filter({ hasText: "跨五天" })).toHaveCount(5);
  // Newest tasks come first, so only the first three of five fit in the cell.
  await expect(page.getByTestId("calendar-chip").filter({ hasText: "同日四" })).toHaveCount(1);

  const todayCell = page.locator(`[data-testid="calendar-cell"][data-date="${base}"]`);
  await expect(todayCell).toContainText("还有 2 个");
  await todayCell.locator(".calendar-day").click();
  const detail = page.getByTestId("calendar-day-detail");
  await expect(detail).toBeVisible();
  for (const title of ["跨五天", "同日一", "同日二", "同日三", "同日四"]) {
    await expect(detail).toContainText(title);
  }

  const title = await page.getByTestId("calendar-title").innerText();
  await page.getByTestId("calendar-next").click();
  await expect(page.getByTestId("calendar-title")).not.toHaveText(title);
  await page.getByTestId("calendar-today").click();
  await expect(page.getByTestId("calendar-title")).toHaveText(title);
});

test("S12: switching views keeps the board and its counts intact", async ({ page }) => {
  await signUp(page);
  await createProject(page);
  await addTask(page, "视图任务", { due: iso(1) });
  await expect(page.getByTestId("task-column").first()).toBeVisible();
  await openTimeline(page);
  await page.getByTestId("tasks-view-board").click();
  await expect(page.getByTestId("task-column").first()).toBeVisible();
  await expect(page.getByTestId("tasks-panel").getByTestId("task")).toHaveCount(1);
});
