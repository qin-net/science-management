// The home-page overview (specs/005, N1-N5), driven through the real UI.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Browser, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function textWithoutDefinitions(page: Page): Promise<string> {
  return (await page.locator("body").innerText())
    .replaceAll("不补零，也不显示 NaN", "")
    .replaceAll("否则为 null", "");
}

async function signUp(page: Page, name = "E2E User"): Promise<string> {
  const email = `e2e-${randomUUID()}@example.com`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill(name);
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "新建研究项目" }),
  ).toBeVisible();
  return email;
}

async function createProject(page: Page, name: string): Promise<string> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return page.url();
}

const form = (page: Page) => page.getByTestId("task-form");

async function addTask(
  page: Page,
  title: string,
  extra: { due?: string; assignee?: string } = {},
) {
  await form(page).getByLabel("标题", { exact: true }).fill(title);
  if (extra.due) await form(page).getByLabel("期限").fill(extra.due);
  if (extra.assignee)
    await form(page)
      .getByLabel("负责人")
      .selectOption({ label: extra.assignee });
  await form(page).getByRole("button", { name: "新建任务" }).click();
  await expect(form(page).getByLabel("标题", { exact: true })).toHaveValue("");
}

const total = (page: Page, key: string) =>
  page.locator(
    `[data-testid="overview-total"][data-key="${key}"] .total-value`,
  );

test("HOME-04: the workspace shows confirmed chapters from the current manuscript version", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page, "Writing progress");
  await page.goto("/");
  const writingProgress = page.getByTestId("project-writing-progress");
  await expect(writingProgress).toContainText("暂无稿件");
  await writingProgress.getByRole("link", { name: "查看稿件" }).click();
  await expect(page).toHaveURL(/#project-questions$/);

  const questions = page.getByRole("region", { name: "研究问题" });
  await questions.getByRole("button", { name: "新建研究问题" }).click();
  await questions.getByLabel("问题", { exact: true }).fill("What can we write?");
  await questions.getByRole("button", { name: "保存研究问题" }).click();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
  const writing = questions.getByRole("region", { name: "写作工作区" });
  await writing.getByRole("button", { name: "新建稿件" }).click();
  await writing.getByLabel("稿件标题").fill("Confirmed methods");
  await writing.getByLabel("草稿", { exact: true }).fill("Original draft");
  await writing.getByRole("button", { name: "添加章节" }).click();
  await writing.getByLabel("第 1 章标题").fill("Methods");
  await writing.getByLabel("确认第 1 章").check();
  await writing.getByRole("button", { name: "添加章节" }).click();
  await writing.getByLabel("第 2 章标题").fill("Results");
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
  await expect(writing.getByText("Methods · 已确认")).toBeVisible();

  await page.goto("/");
  await expect(writingProgress.getByTestId("project-chapter-count")).toHaveText("已确认章节 1 / 2");
  await writingProgress.getByRole("link", { name: "查看稿件" }).click();
  await questions.getByRole("button", { name: "打开写作工作区" }).click();
  await writing.getByRole("button", { name: "修订当前稿件" }).click();
  await writing.getByRole("textbox", { name: "草稿", exact: true }).fill("Edited draft");
  await expect(writing.getByLabel("确认第 1 章")).not.toBeChecked();
  await writing.getByRole("button", { name: "保存稿件新版本" }).click();
  await expect(writing.getByText("Methods · 待确认")).toBeVisible();
  await writing.getByLabel("打开稿件版本").selectOption("1");
  await expect(writing.getByText("Methods · 已确认")).toBeVisible();

  await page.goto("/");
  await expect(writingProgress.getByTestId("project-chapter-count")).toHaveText("已确认章节 0 / 2");
});

async function viewerOf(browser: Browser, owner: Page, projectUrl: string) {
  const context = await browser.newContext();
  const page = await context.newPage();
  const email = await signUp(page, "Viewer");
  await owner.goto(projectUrl);
  await owner.getByLabel("添加已注册用户（邮箱）").fill(email);
  await owner.locator('select[name="role"]').selectOption("viewer");
  await owner.getByRole("button", { name: "添加成员" }).click();
  await expect(
    owner.getByRole("listitem").filter({ hasText: email }),
  ).toBeVisible();
  return { context, page };
}

test("N1: the home page shows the stored counts, and a reload shows the same", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page, "Alpha");
  await page
    .getByTestId("upload-input")
    .setInputFiles(fixture("multipage.pdf"));
  await expect(
    page.getByTestId("paper-row").getByTestId("job-status"),
  ).toHaveAttribute("data-status", "succeeded");
  await addTask(page, "一", { assignee: "E2E User" });
  await addTask(page, "二", { due: "2020-01-01" });

  await page.goto("/");
  await expect(total(page, "projects")).toHaveText("1");
  await expect(total(page, "papers")).toHaveText("1");
  await expect(total(page, "open")).toHaveText("2");
  await expect(total(page, "overdue")).toHaveText("1");
  const line = page.getByTestId("project-counts");
  await expect(line).toContainText("文献 1（已解析 1，有笔记 0）");
  await expect(line).toContainText("待办 2");
  await expect(line).toContainText("逾期 1");

  await page.reload();
  await expect(total(page, "open")).toHaveText("2");
  await expect(page.getByTestId("project-counts")).toContainText("逾期 1");
  await expect(
    page.getByTestId("recent-events").getByTestId("overview-event").first(),
  ).toBeVisible();
  expect(await textWithoutDefinitions(page)).not.toMatch(/NaN|undefined/);
});

test("N2: my overdue task comes first with a mark and links to its project", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page, "Beta");
  await addTask(page, "不急", { due: "2999-01-01", assignee: "E2E User" });
  await addTask(page, "没期限", { assignee: "E2E User" });
  await addTask(page, "已经晚了", { due: "2020-01-01", assignee: "E2E User" });
  await addTask(page, "没人要", { due: "2019-01-01" });

  await page.goto("/");
  const mine = page.getByTestId("my-tasks").getByTestId("my-task");
  await expect(mine).toHaveCount(3);
  await expect(mine.nth(0).getByTestId("my-task-title")).toHaveText("已经晚了");
  await expect(mine.nth(0).getByTestId("my-task-overdue")).toHaveText("已逾期");
  await expect(mine.nth(1).getByTestId("my-task-title")).toHaveText("不急");
  await expect(mine.nth(2).getByTestId("my-task-title")).toHaveText("没期限");
  await expect(page.getByTestId("my-task-overdue")).toHaveCount(1);

  await mine.nth(0).getByTestId("my-task-title").click();
  await expect(
    page.getByRole("heading", { name: "Beta", level: 1 }),
  ).toBeVisible();
});

test("N3: a new workspace shows the empty states and no broken values", async ({
  page,
}) => {
  await signUp(page);
  await expect(page.getByTestId("overview-totals")).toHaveCount(0);
  await expect(page.getByTestId("my-tasks-empty")).toHaveText(
    "没有分给你的未完成任务",
  );
  await expect(page.getByTestId("events-empty")).toHaveText("还没有动态");
  await expect(page.getByText("还没有项目，先创建一个吧。")).toBeVisible();
  expect(await textWithoutDefinitions(page)).not.toMatch(/NaN|undefined|null/);
});

test("N4: a viewer sees the overview, with an explained empty list of their own", async ({
  browser,
  page,
}) => {
  await signUp(page);
  const projectUrl = await createProject(page, "Gamma");
  await addTask(page, "别人的", { due: "2020-01-01", assignee: "E2E User" });
  const viewer = await viewerOf(browser, page, projectUrl);

  await viewer.page.goto("/");

  await expect(viewer.page.getByTestId("project-counts")).toContainText(
    "逾期 1",
  );
  await expect(total(viewer.page, "overdue")).toHaveText("1");
  await expect(viewer.page.getByTestId("my-tasks-empty")).toHaveText(
    "没有分给你的未完成任务",
  );
  await viewer.context.close();
});

test("N5: changing a task moves the numbers, and the definitions can be opened", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page, "Delta");
  await addTask(page, "会完成", { due: "2020-01-01", assignee: "E2E User" });
  await page.goto("/");
  await expect(total(page, "overdue")).toHaveText("1");
  await expect(total(page, "open")).toHaveText("1");

  await page.getByRole("link", { name: "Delta" }).first().click();
  await page
    .getByTestId("task")
    .getByTestId("task-status")
    .selectOption("done");
  await expect(
    page.locator(
      '[data-testid="task-column"][data-status="done"] [data-testid="task"]',
    ),
  ).toHaveCount(1);
  await page.goto("/");
  await expect(total(page, "overdue")).toHaveText("0");
  await expect(total(page, "open")).toHaveText("0");
  await expect(page.getByTestId("project-counts")).toContainText("完成 1");
  await expect(page.getByTestId("my-tasks-empty")).toBeVisible();

  const basis = page.getByTestId("overview-basis");
  await expect(basis.getByText(/逾期：期限早于/)).toBeHidden();
  await basis.getByText("统计口径").click();
  await expect(basis.getByText(/逾期：期限早于/)).toBeVisible();
  await expect(basis.getByText(/已解析：文献的当前版本/)).toBeVisible();
});

test("N6: task progress has an explicit empty state and excludes cancellations", async ({ page }) => {
  await signUp(page);
  const project = await createProject(page, "Progress");
  await page.goto("/");
  const progress = page.getByTestId("project-progress");
  await expect(progress).toContainText("未开始统计");
  await expect(progress.getByRole("progressbar")).toHaveCount(0);

  await page.goto(project);
  await addTask(page, "Keep one open", { due: "2020-01-01" });
  await addTask(page, "Mark one complete");
  await addTask(page, "Cancel this task");
  const status = (title: string) =>
    page.getByTestId("task").filter({ hasText: title }).getByTestId("task-status");
  await status("Mark one complete").selectOption("done");
  await expect(page.locator('[data-testid="task-column"][data-status="done"]'))
    .toContainText("Mark one complete");
  await status("Cancel this task").selectOption("cancelled");
  await expect(page.locator('[data-testid="task-column"][data-status="cancelled"]'))
    .toContainText("Cancel this task");

  await page.goto("/");
  await expect(progress).toContainText("任务进度 50%");
  await expect(progress).toContainText("已完成 1 / 2");
  await expect(progress).toContainText("等待前置 0 · 逾期 1");
  const meter = progress.getByRole("progressbar", { name: "Progress的任务完成进度" });
  await expect(meter).toHaveAttribute("value", "1");
  await expect(meter).toHaveAttribute("max", "2");
});

test("personal reading marks update only the dashboard reading count", async ({ page }) => {
  await signUp(page);
  await createProject(page, "Reading coverage project");
  await page.getByTestId("upload-input").setInputFiles(fixture("multipage.pdf"));
  const paper = page.getByTestId("paper-row");
  await expect(paper.getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  await paper.getByRole("link").click();
  await page.waitForURL(/\/projects\/[^/]+\/papers\/[^/]+$/);
  const reader = page.url();
  const mark = page.getByTestId("paper-reading-mark");
  await mark.getByRole("button", { name: "标记读过" }).click();
  await expect(mark.getByRole("button", { name: "取消已读标记" })).toBeVisible();
  await page.goto("/");
  await expect(total(page, "read")).toHaveText("1 / 1");
  await expect(total(page, "parsed")).toHaveText("1");
  await expect(total(page, "noted")).toHaveText("0");
  await expect(page.getByTestId("project-reading-coverage")).toContainText("我读过 1 / 1");

  await page.goto(reader);
  await mark.getByRole("button", { name: "取消已读标记" }).click();
  await expect(mark.getByRole("button", { name: "标记读过" })).toBeVisible();
  await page.goto("/");
  await expect(total(page, "read")).toHaveText("0 / 1");
});

// --- specs/009: papers with notes, and the last 14 days of activity -----------------------

const dayRow = (page: Page, date?: string) => {
  const rows = page.getByTestId("activity-day");
  return date ? rows.filter({ has: page.locator(`td:text-is("${date}")`) }) : rows.last();
};

test("U1+U2: noted papers and today's activity match what was done, and survive a reload", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page, "Reading");
  await page
    .getByTestId("upload-input")
    .setInputFiles(fixture("multipage.pdf"));
  const row = page.getByTestId("paper-row").first();
  await expect(row.getByTestId("job-status")).toHaveAttribute(
    "data-status",
    "succeeded",
  );
  await addTask(page, "第一个");
  await addTask(page, "第二个");

  await row.getByRole("link").click();
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  await page.getByTestId("block").first().click();
  const notes = page.getByTestId("notes-panel");
  await notes.getByLabel("笔记内容").fill("读到这里");
  await notes.getByTestId("annotate-selected").click();
  await expect(notes.getByTestId("note")).toHaveCount(1);

  await page.goto("/");
  for (const reloaded of [false, true]) {
    if (reloaded) await page.reload();
    await expect(total(page, "papers")).toHaveText("1");
    await expect(total(page, "parsed")).toHaveText("1");
    await expect(total(page, "noted")).toHaveText("1");
    await expect(page.getByTestId("project-counts")).toContainText(
      "已解析 1，有笔记 1",
    );

    await expect(page.getByTestId("activity-day")).toHaveCount(14);
    const today = dayRow(page);
    // project.created, 2 x task.created, paper.imported, paper.parse_queued, paper.parsed,
    // note.created. The parsing events are written by the worker, so they are counted too.
    await expect(today.locator('[data-key="projects"]')).toHaveText("1");
    await expect(today.locator('[data-key="tasks"]')).toHaveText("2");
    await expect(today.locator('[data-key="notes"]')).toHaveText("1");
    await expect(today.locator('[data-key="papers"]')).toHaveText("3");
    await expect(today.locator('[data-key="total"]')).toHaveText("7");
    await expect(page.getByTestId("activity-sum")).toHaveText("共 7 次操作");
  }
  expect(await textWithoutDefinitions(page)).not.toMatch(/NaN|undefined/);
});

test("U3: a new workspace shows fourteen empty days and no broken values", async ({
  page,
}) => {
  await signUp(page);
  await expect(page.getByTestId("activity-day")).toHaveCount(14);
  await expect(page.getByTestId("activity-sum")).toContainText(
    "共 0 次操作（这 14 天没有活动）",
  );
  expect(await textWithoutDefinitions(page)).not.toMatch(/NaN|undefined|null/);
});

test("U4: the definitions say a note is not a read, and that days are UTC", async ({
  page,
}) => {
  await signUp(page);
  const basis = page.getByTestId("overview-basis");
  await basis.getByText("统计口径").click();
  await expect(basis.getByText(/有笔记不等于读过/)).toBeVisible();
  await expect(basis.getByText(/按 UTC 日期统计/)).toBeVisible();
  await expect(basis.getByText(/不是人的阅读/)).toBeVisible();
});
