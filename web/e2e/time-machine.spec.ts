// Research Time Machine (EXTRA-02): read-only history replay driven through the real UI.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

const CONTROL = process.env.E2E_CONTROL ?? "";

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

async function createProject(page: Page, name = "Time machine project"): Promise<string> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return page.url();
}

const form = (page: Page) => page.getByTestId("task-form");

async function addTask(page: Page, title: string) {
  await form(page).getByLabel("标题", { exact: true }).fill(title);
  await form(page).getByRole("button", { name: "新建任务" }).click();
  await expect(form(page).getByLabel("标题", { exact: true })).toHaveValue("");
}

function projectIdOf(url: string): string {
  return url.split("/").filter(Boolean).pop() as string;
}

function isoDay(offset: number): string {
  const date = new Date();
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0, 10);
}

async function eventsOf(page: Page, projectId: string): Promise<Array<{ id: string; event_type: string }>> {
  const response = await page.request.get(`/api/v1/projects/${projectId}/events?limit=200`);
  expect(response.ok()).toBeTruthy();
  return response.json();
}

async function shiftEvent(page: Page, eventId: string, days: number) {
  const response = await page.request.get(
    `${CONTROL}/shift-event?event_id=${eventId}&days=${days}`,
  );
  expect(response.ok(), "control shift-event").toBeTruthy();
}

async function latestEvent(
  page: Page,
  projectId: string,
  eventType: string,
): Promise<{ id: string; event_type: string }> {
  const events = await eventsOf(page, projectId);
  const found = [...events].reverse().find((event) => event.event_type === eventType);
  expect(found, `event ${eventType}`).toBeTruthy();
  return found!;
}

test("EXTRA-02: history groups by day, filters narrow, links open objects and snapshots stay recorded", async ({
  page,
}) => {
  await signUp(page);
  const projectUrl = await createProject(page, "时间机器项目");
  const projectId = projectIdOf(projectUrl);

  // Two task events on different UTC days; a note on a third day.
  await addTask(page, "两天前的任务");
  await shiftEvent(page, (await latestEvent(page, projectId, "task.created")).id, 2);
  await addTask(page, "今天的任务");

  const noteResponse = await page.request.post(`/api/v1/projects/${projectId}/notes`, {
    data: { body: "昨天写下的笔记" },
  });
  expect(noteResponse.ok(), noteResponse.statusText()).toBeTruthy();
  await shiftEvent(page, (await latestEvent(page, projectId, "note.created")).id, 1);

  const milestoneResponse = await page.request.post(
    `/api/v1/projects/${projectId}/milestones`,
    { data: { title: "版本快照里程碑", criteria: "版本元数据可追溯" } },
  );
  expect(milestoneResponse.ok(), milestoneResponse.statusText()).toBeTruthy();

  // A second project proves the project filter narrows the workspace-wide stream.
  const workspaces = await page.request.get("/api/v1/workspaces");
  const workspaceId = (await workspaces.json())[0].id as string;
  const other = await page.request.post(`/api/v1/workspaces/${workspaceId}/projects`, {
    data: { name: "另一个项目" },
  });
  expect(other.ok()).toBeTruthy();
  const otherProject = await other.json();
  const otherTask = await page.request.post(`/api/v1/projects/${otherProject.id}/tasks`, {
    data: { title: "另一个项目的任务" },
  });
  expect(otherTask.ok()).toBeTruthy();

  await page.goto("/time-machine");
  await expect(page.getByTestId("time-machine")).toBeVisible();
  await page.getByTestId("time-machine-since").fill(isoDay(-5));
  await page.getByTestId("time-machine-until").fill(isoDay(0));
  await expect(page.getByTestId("time-machine-event").first()).toBeVisible();

  // Grouped by UTC day with honest counts from the seeded events.
  const twoDaysAgo = page.locator(
    `[data-testid="time-machine-day"][data-date="${isoDay(-2)}"]`,
  );
  const yesterday = page.locator(
    `[data-testid="time-machine-day"][data-date="${isoDay(-1)}"]`,
  );
  await expect(twoDaysAgo).toContainText("1 条");
  await expect(yesterday).toContainText("1 条");
  await expect(page.getByTestId("time-machine-day")).toHaveCount(3);

  // The slider is labelled and keyboard movable.
  const slider = page.getByTestId("time-machine-slider");
  await expect(slider).toHaveAttribute("aria-label", "浏览日期");
  await slider.focus();
  await slider.press("ArrowRight");
  await expect(page.getByTestId("time-machine-selected-day")).toContainText(
    `${isoDay(-4)}（UTC）`,
  );

  // Project filter excludes the second project's task.
  await page.getByTestId("time-machine-project").selectOption(projectId);
  await expect(page.getByTestId("time-machine-event").first()).toBeVisible();
  for (const row of await page.getByTestId("time-machine-event").all()) {
    await expect(row).toHaveAttribute("data-project-id", projectId);
  }

  // Inside one project the kind filter narrows to the two task events only.
  await page.getByTestId("time-machine-kind").selectOption("task");
  await expect(page.getByTestId("time-machine-event")).toHaveCount(2);
  for (const row of await page.getByTestId("time-machine-event").all()) {
    await expect(row).toHaveAttribute("data-event-type", "task.created");
  }
  await page.getByTestId("time-machine-kind").selectOption("");
  await page.getByTestId("time-machine-project").selectOption("");

  // The snapshot label matches the seeded milestone version (v1, planned).
  const milestoneRow = page.locator(
    '[data-testid="time-machine-event"][data-event-type="milestone.created"]',
  );
  await milestoneRow.getByTestId("time-machine-snapshot").click();
  const snapshot = page.getByTestId("time-machine-snapshot-view");
  await expect(snapshot).toContainText("里程碑版本 v1");
  await expect(snapshot).toContainText("计划中");
  await expect(snapshot).toContainText("已记录的版本");

  // Clicking the event opens its existing milestone route.
  await milestoneRow.getByTestId("time-machine-event-link").click();
  await expect(page).toHaveURL(new RegExp(`/projects/${projectId}.*#milestones`));
  await page.goBack();
  await expect(page.getByTestId("time-machine")).toBeVisible();

  // An empty range says so, and no invalid date ever renders as NaN.
  await page.getByTestId("time-machine-since").fill(isoDay(30));
  await page.getByTestId("time-machine-until").fill(isoDay(31));
  await expect(page.getByTestId("time-machine-empty")).toContainText("没有记录的事件");
  expect(await page.locator("body").innerText()).not.toContain("NaN");
});
