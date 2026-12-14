// Project memory and decision reminders (specs/brain-project-memory-decisions.md, V1-V5).
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

test.use({ timezoneId: "Asia/Shanghai", locale: "zh-CN" });

async function signUp(page: Page, name = "E2E User") {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill(name);
  await page.getByLabel("邮箱").fill(`e2e-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

async function createProject(page: Page, name: string): Promise<{ url: string; id: string }> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  const url = page.url();
  return { url, id: url.split("/projects/")[1].split(/[?#]/)[0] };
}

/** The browser's own local "YYYY-MM-DDTHH:mm" for now plus an offset. */
function localAfter(page: Page, minutes: number): Promise<string> {
  return page.evaluate((offset) => {
    const d = new Date(Date.now() + offset * 60_000);
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }, minutes);
}

async function addMemory(
  page: Page,
  kind: "fact" | "context" | "preference" | "constraint",
  title: string,
  body: string,
) {
  const form = page.getByTestId("project-memory-form");
  await form.getByTestId("project-memory-kind").selectOption(kind);
  await form.getByTestId("project-memory-title").fill(title);
  await form.getByTestId("project-memory-body").fill(body);
  await form.getByTestId("project-memory-add").click();
  await expect(form.getByTestId("project-memory-title")).toHaveValue("");
}

async function addDecision(
  page: Page,
  title: string,
  decision: string,
  reviewLocal?: string,
) {
  const form = page.getByTestId("decision-form");
  await form.getByTestId("decision-title-input").fill(title);
  await form.getByTestId("decision-text-input").fill(decision);
  if (reviewLocal) await form.getByTestId("decision-review-input").fill(reviewLocal);
  await form.getByTestId("decision-add").click();
  await expect(form.getByTestId("decision-title-input")).toHaveValue("");
}

function assertNoPlaceholders(text: string) {
  expect(text).not.toMatch(/NaN|undefined|null/);
}

test("V1: a project memory and a due decision appear on the project and home pages", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page, "Memory lab");
  await expect(page.getByTestId("project-memory-empty")).toBeVisible();
  await expect(page.getByTestId("decisions-empty")).toBeVisible();
  await expect(page.getByTestId("decision-reminders-empty")).toBeVisible();

  await addMemory(page, "constraint", "Targets mobile CPUs", "The model must fit 2 GB RAM.");
  await expect(page.getByTestId("project-memory-item-title")).toHaveText(
    "Targets mobile CPUs",
  );
  await expect(page.getByTestId("project-memory-item-body")).toHaveText(
    "The model must fit 2 GB RAM.",
  );
  await expect(page.getByTestId("project-memory-kind-label")).toHaveText("约束");

  await addDecision(
    page,
    "Use the small model",
    "Ship the 4-bit variant.",
    await localAfter(page, -60),
  );
  await expect(page.getByTestId("decision-title")).toHaveText("Use the small model");
  const reminder = page.getByTestId("decision-reminder");
  await expect(reminder).toHaveCount(1);
  await expect(reminder.getByTestId("decision-reminder-title")).toHaveText(
    "Use the small model",
  );
  await expect(reminder).toContainText("已到期");

  assertNoPlaceholders(await page.getByTestId("decisions-panel").innerText());
  assertNoPlaceholders(await page.getByTestId("project-memory").innerText());

  await page.goto("/");
  const home = page.getByTestId("workspace-reminder");
  await expect(home).toHaveCount(1);
  await expect(home).toContainText("Use the small model");
  await expect(home).toContainText("Memory lab");
  assertNoPlaceholders(await page.getByTestId("workspace-reminders").innerText());

  await page.reload();
  await expect(page.getByTestId("workspace-reminder")).toHaveCount(1);
});

test("V2: edit a decision, keep the draft on a conflict, then reject the stale save", async ({
  page,
}) => {
  await signUp(page);
  const { url, id } = await createProject(page, "Edits");
  await addDecision(page, "Old title", "First decision", await localAfter(page, 60));

  await page.getByTestId("decision-edit").click();
  await page.getByTestId("decision-item").getByTestId("decision-title-input").fill("Renamed decision");
  await page.getByTestId("decision-save").click();
  await expect(page.getByTestId("decision-title")).toHaveText("Renamed decision");
  await page.goto("/");
  await expect(page.getByTestId("workspace-reminder")).toContainText("Renamed decision");
  await page.goto(url);

  // Open an edit with version 2, then change it behind the UI to make that version stale.
  await page.getByTestId("decision-edit").click();
  const listed = await (
    await page.request.get(`/api/v1/projects/${id}/decisions`)
  ).json();
  const decisionId = listed.items[0].id;
  const raced = await page.request.patch(`/api/v1/projects/${id}/decisions/${decisionId}`, {
    data: { expected_version: listed.items[0].version, title: "Changed elsewhere" },
  });
  expect(raced.ok()).toBeTruthy();

  await page.getByTestId("decision-item").getByTestId("decision-title-input").fill("My unsaved title");
  await page.getByTestId("decision-save").click();
  await expect(page.getByTestId("decision-item")).toContainText("内容已被他人修改");
  await expect(page.getByTestId("decision-item").getByTestId("decision-title-input")).toHaveValue("My unsaved title");
  await page.getByTestId("decision-item").getByRole("button", { name: "取消" }).click();
  await page.reload();
  await expect(page.getByTestId("decision-title")).toHaveText("Changed elsewhere");
});

test("V3: marking a decision reviewed removes the reminder everywhere", async ({ page }) => {
  await signUp(page);
  const { url } = await createProject(page, "Reviews");
  await addDecision(page, "Revisit the split", "Temporary split", await localAfter(page, -120));
  await expect(page.getByTestId("decision-reminder")).toHaveCount(1);

  await page.getByTestId("decision-mark-reviewed").click();
  await expect(page.getByTestId("decision-reminders-empty")).toHaveText(
    "没有到期的复查提醒。",
  );
  await expect(page.getByTestId("decision-review")).toContainText("未设置");

  await page.goto("/");
  await expect(page.getByTestId("workspace-reminders-empty")).toHaveText(
    "没有到期的长期提醒。",
  );
  await page.goto(url);
  await expect(page.getByTestId("decision-reminders-empty")).toBeVisible();
});

test("V4: an archived project is read-only and an empty workspace has explicit empty states", async ({
  page,
}) => {
  await signUp(page);
  const { url } = await createProject(page, "Frozen");
  await addMemory(page, "fact", "Frozen fact", "Still readable after archiving.");
  await addDecision(page, "Frozen decision", "Keep it for the record.");

  await page.getByRole("button", { name: "归档项目" }).click();
  await expect(page.getByText("已归档，只读")).toBeVisible();
  await expect(page.getByTestId("project-memory-form")).toHaveCount(0);
  await expect(page.getByTestId("decision-form")).toHaveCount(0);
  await expect(page.getByTestId("project-memory-item-title")).toHaveText("Frozen fact");
  await expect(page.getByTestId("decision-title")).toHaveText("Frozen decision");
  await expect(page.getByTestId("project-memory-edit")).toHaveCount(0);
  await expect(page.getByTestId("decision-edit")).toHaveCount(0);

  await page.goto(url);
  assertNoPlaceholders(await page.getByTestId("decisions-panel").innerText());

  // A brand-new project has explicit empty states rather than fabricated reminders.
  await page.goto("/");
  const fresh = await createProject(page, "Fresh");
  await expect(page.getByTestId("project-memory-empty")).toBeVisible();
  await expect(page.getByTestId("decisions-empty")).toBeVisible();
  await expect(page.getByTestId("decision-reminders-empty")).toBeVisible();
  await page.goto("/");
  await expect(page.getByTestId("workspace-reminders-empty")).toHaveText(
    "没有到期的长期提醒。",
  );
  await page.goto(fresh.url);
});

test("V5: deleting both kinds restores the empty states without fake reminders", async ({
  page,
}) => {
  await signUp(page);
  const { url } = await createProject(page, "Deletes");
  await addMemory(page, "preference", "Prefer open code", "Use open implementations.");
  await addDecision(page, "Delete me", "This one goes away.", await localAfter(page, -30));

  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByTestId("project-memory-delete").click();
  await expect(page.getByTestId("project-memory-empty")).toBeVisible();

  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByTestId("decision-delete").click();
  await expect(page.getByTestId("decisions-empty")).toBeVisible();
  await expect(page.getByTestId("decision-reminders-empty")).toBeVisible();

  await page.goto("/");
  await expect(page.getByTestId("workspace-reminders-empty")).toBeVisible();
  await page.goto(url);
  await expect(page.getByTestId("project-memory-empty")).toBeVisible();
  assertNoPlaceholders(await page.getByTestId("decisions-panel").innerText());
});
