// Consent-gated recording, transcript, minutes and virtual advisor (MEET-07/08/09/12), driven
// through the real UI. The language model is the local stand-in steered via E2E_CONTROL.
import { randomUUID } from "node:crypto";

import { expect, type Browser, type Page, test } from "@playwright/test";

const CONTROL = process.env.E2E_CONTROL ?? "";

async function control(page: Page, route: string): Promise<void> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
}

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

async function addMeeting(page: Page, title = "周会"): Promise<void> {
  const form = page.getByTestId("meeting-form");
  await form.getByLabel("标题", { exact: true }).fill(title);
  await form.getByLabel(/开始时间/).fill("2030-06-01T09:30");
  await form.getByRole("button", { name: "登记组会" }).click();
  await expect(page.getByTestId("meeting").filter({ hasText: title })).toBeVisible();
}

async function openRecording(page: Page): Promise<void> {
  await page
    .getByTestId("meeting")
    .filter({ hasText: "周会" })
    .getByText("录音、转写、纪要与虚拟导师", { exact: true })
    .click();
  await expect(page.getByTestId("recording-panel")).toBeVisible();
}

async function addSegment(
  page: Page,
  text: string,
  start = "0",
  end = "5",
  speaker = "speaker_1",
): Promise<void> {
  const form = page.getByTestId("segment-form");
  await form.getByTestId("segment-start").fill(start);
  await form.getByTestId("segment-end").fill(end);
  await form.getByTestId("segment-speaker").fill(speaker);
  await form.getByTestId("segment-text").fill(text);
  await form.getByTestId("segment-add").click();
  await expect(
    page.getByTestId("transcript-segment").filter({ hasText: text }),
  ).toBeVisible();
}

test("consent, chunks, transcript names, final minutes and advisor evidence", async ({ page }) => {
  await signUp(page);
  await createProject(page, "Recording lab");
  await addMeeting(page);
  await openRecording(page);

  // Consent is recorded with a timestamp before any session exists.
  await expect(page.getByTestId("consent-status")).toContainText("尚未记录同意");
  await page.getByTestId("consent-grant").click();
  await expect(page.getByTestId("consent-status")).toContainText("已同意");
  await expect(page.getByTestId("asr-status")).toContainText("服务器 ASR 不可用");

  // Start, upload a bounded chunk through the file input, then stop.
  await page.getByTestId("session-start").click();
  await expect(page.getByTestId("recording-session-status")).toHaveAttribute(
    "data-status",
    "recording",
  );
  await expect(page.getByTestId("recording-reconnect")).toContainText("第 1 段");
  await page.getByTestId("chunk-upload").setInputFiles({
    name: "chunk.webm",
    mimeType: "audio/webm",
    buffer: Buffer.from("not-a-real-codec-but-bounded-bytes"),
  });
  await expect(page.getByTestId("chunk-note")).toContainText("第 1 段已上传");
  await page.getByTestId("session-stop").click();
  await expect(page.getByTestId("recording-session-status")).toHaveAttribute("data-status", "idle");

  // A transcript segment arrives from the clearly-labelled manual/browser fallback.
  await expect(page.getByTestId("transcript-empty")).toBeVisible();
  await addSegment(page, "我们下周做消融实验。");
  const segment = page.getByTestId("transcript-segment").filter({ hasText: "我们下周做消融实验。" });
  await expect(segment).toContainText("speaker_1");
  await expect(segment).toContainText("人工录入");

  // Anonymous id first, manual name second; the id stays visible.
  await page.getByText("说话人（匿名编号，可手动对应姓名）").click();
  await page.getByTestId("speaker-name-input").first().fill("张三");
  await page.getByTestId("speaker-save").first().click();
  await expect(segment).toContainText("张三（speaker_1）");

  // Provisional minutes are saved, then finalized as an immutable v2.
  await page.getByTestId("minutes-text").fill("临时纪要：下周做消融实验。");
  await page.getByTestId("minutes-highlight-text").fill("重点：消融实验");
  await page.getByTestId("minutes-highlight-at").fill("1");
  await page.getByTestId("minutes-add-highlight").click();
  await page.getByTestId("minutes-save").click();
  await expect(page.getByTestId("minutes-provisional")).toContainText("临时修订 v1");
  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByTestId("minutes-finalize").click();
  await expect(page.getByTestId("minutes-final")).toContainText("最终修订 v2（只读）");
  await expect(page.getByTestId("minutes-final")).toContainText("临时纪要：下周做消融实验。");

  // The virtual advisor answers with a validated transcript quote and the fixed AI label.
  await control(page, "/model?mode=advisor");
  await page.getByTestId("advisor-question").fill("下周做什么？");
  await page.getByTestId("advisor-ask").click();
  const answer = page.getByTestId("advisor-answer");
  await expect(answer.getByTestId("advisor-answer-label")).toHaveText("虚拟导师，非真实导师");
  await expect(answer).toContainText("下周按计划进行消融实验。");
  await expect(answer.getByTestId("advisor-citation")).toContainText("我们下周做消融实验。");
  await expect(answer.getByTestId("advisor-tts-note")).toContainText("服务器 TTS 不可用");

  // Everything is persisted through the real API.
  await page.reload();
  await openRecording(page);
  await expect(page.getByTestId("consent-status")).toContainText("已同意");
  await expect(
    page.getByTestId("transcript-segment").filter({ hasText: "我们下周做消融实验。" }),
  ).toContainText("张三（speaker_1）");
  await expect(page.getByTestId("minutes-final")).toContainText("临时纪要：下周做消融实验。");
  await page.getByText(/历史问答/).click();
  await expect(page.getByTestId("advisor-turn").first()).toContainText("下周做什么？");
});

test("empty transcript and a failing model are shown as explicit errors", async ({ page }) => {
  await signUp(page);
  await createProject(page, "Recording errors");
  await addMeeting(page);
  await openRecording(page);

  await expect(page.getByTestId("advisor-empty")).toBeVisible();
  await page.getByTestId("advisor-question").fill("下周做什么？");
  await page.getByTestId("advisor-ask").click();
  await expect(page.getByTestId("advisor-error")).toContainText("还没有转写片段");

  await page.getByTestId("consent-grant").click();
  await page.getByTestId("session-start").click();
  await addSegment(page, "我们下周做消融实验。");
  await page.getByTestId("session-stop").click();

  await control(page, "/model?mode=down");
  await page.getByTestId("advisor-ask").click();
  await expect(page.getByTestId("advisor-error")).toContainText("模型服务暂时不可用");
  await expect(page.getByTestId("advisor-answer")).toHaveCount(0);
});

async function viewerOf(browser: Browser, owner: Page, projectUrl: string) {
  const context = await browser.newContext({ timezoneId: "Asia/Shanghai", locale: "zh-CN" });
  const page = await context.newPage();
  const email = await signUp(page, "Viewer");
  await owner.goto(projectUrl);
  await owner.getByLabel("添加已注册用户（邮箱）").fill(email);
  await owner.locator('select[name="role"]').selectOption("viewer");
  await owner.getByRole("button", { name: "添加成员" }).click();
  await expect(owner.getByRole("listitem").filter({ hasText: email })).toBeVisible();
  return { context, page };
}

test("a viewer can read the recording history but cannot record or edit", async ({
  page,
  browser,
}) => {
  await signUp(page);
  const project = await createProject(page, "Recording viewer");
  await addMeeting(page);
  await openRecording(page);
  await page.getByTestId("consent-grant").click();
  await page.getByTestId("session-start").click();
  await addSegment(page, "只有组会成员能补充转写。");
  await page.getByTestId("session-stop").click();

  const { context, page: viewer } = await viewerOf(browser, page, project);
  await viewer.goto(project);
  await openRecording(viewer);
  await expect(viewer.getByTestId("recording-readonly")).toBeVisible();
  await expect(viewer.getByTestId("consent-grant")).toHaveCount(0);
  await expect(viewer.getByTestId("session-start")).toHaveCount(0);
  await expect(viewer.getByTestId("minutes-text")).toHaveCount(0);
  await expect(
    viewer.getByTestId("transcript-segment").filter({ hasText: "只有组会成员能补充转写。" }),
  ).toBeVisible();
  await context.close();
});

test("an archived project stays readable but recording controls are gone", async ({ page }) => {
  await signUp(page);
  await createProject(page, "Recording archive");
  await addMeeting(page);
  await openRecording(page);
  await page.getByTestId("consent-grant").click();
  await page.getByTestId("session-start").click();
  await addSegment(page, "归档后仍可回看这句。");
  await page.getByTestId("session-stop").click();

  await page.getByRole("button", { name: "归档项目" }).click();
  await expect(page.getByText("已归档，只读")).toBeVisible();
  await page.reload();
  await openRecording(page);
  await expect(page.getByTestId("recording-readonly")).toBeVisible();
  await expect(page.getByTestId("session-start")).toHaveCount(0);
  await expect(page.getByTestId("consent-grant")).toHaveCount(0);
  await expect(
    page.getByTestId("transcript-segment").filter({ hasText: "归档后仍可回看这句。" }),
  ).toBeVisible();
});
