// MEET-11: import a real PPTX zip, generate per-slide questions and ask a grounded follow-up.
import { randomUUID } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";
import JSZip from "jszip";

const CONTROL = process.env.E2E_CONTROL ?? "";
const P = "http://schemas.openxmlformats.org/presentationml/2006/main";
const A = "http://schemas.openxmlformats.org/drawingml/2006/main";
const R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const PKG = "http://schemas.openxmlformats.org/package/2006/relationships";

function escapeXml(value: string): string {
  return value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function slideXml(title: string, body: string[]): string {
  const paragraphs = body
    .map((line) => `<a:p><a:r><a:t>${escapeXml(line)}</a:t></a:r></a:p>`)
    .join("");
  return (
    `<p:sld xmlns:p="${P}" xmlns:a="${A}"><p:cSld><p:spTree>` +
    `<p:sp><p:nvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>` +
    `<p:txBody><a:p><a:r><a:t>${escapeXml(title)}</a:t></a:r></a:p></p:txBody></p:sp>` +
    `<p:sp><p:nvSpPr><p:nvPr/></p:nvSpPr><p:txBody>${paragraphs}</p:txBody></p:sp>` +
    `</p:spTree></p:cSld></p:sld>`
  );
}

async function buildPptx(
  slides: { title: string; body: string[]; notes?: string }[],
): Promise<Buffer> {
  const zip = new JSZip();
  const ids = slides
    .map((_, index) => `<p:sldId id="${255 + index + 1}" r:id="rId${index + 1}"/>`)
    .join("");
  zip.file(
    "ppt/presentation.xml",
    `<p:presentation xmlns:p="${P}" xmlns:r="${R}"><p:sldIdLst>${ids}</p:sldIdLst></p:presentation>`,
  );
  zip.file(
    "ppt/_rels/presentation.xml.rels",
    `<Relationships xmlns="${PKG}">${slides
      .map(
        (_, index) =>
          `<Relationship Id="rId${index + 1}" Type="${R}/slide" Target="slides/slide${index + 1}.xml"/>`,
      )
      .join("")}</Relationships>`,
  );
  slides.forEach((slide, index) => {
    zip.file(`ppt/slides/slide${index + 1}.xml`, slideXml(slide.title, slide.body));
    if (slide.notes) {
      zip.file(
        `ppt/notesSlides/notesSlide${index + 1}.xml`,
        `<p:notes xmlns:p="${P}" xmlns:a="${A}"><p:cSld><p:spTree><p:sp><p:txBody>` +
          `<a:p><a:r><a:t>${escapeXml(slide.notes)}</a:t></a:r></a:p></p:txBody></p:sp>` +
          `</p:spTree></p:cSld></p:notes>`,
      );
      zip.file(
        `ppt/slides/_rels/slide${index + 1}.xml.rels`,
        `<Relationships xmlns="${PKG}"><Relationship Id="rNotes" Type="${R}/notesSlide" ` +
          `Target="../notesSlides/notesSlide${index + 1}.xml"/></Relationships>`,
      );
    }
  });
  return zip.generateAsync({ type: "nodebuffer" });
}

async function signUp(page: Page): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("PPT import tester");
  await page.getByLabel("邮箱").fill(`meeting-ppt-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
}

test("MEET-11 imports a PPTX, shows per-slide questions and answers a grounded follow-up", async ({
  page,
}) => {
  expect((await page.request.get(`${CONTROL}/model?mode=meeting_ppt`)).ok()).toBeTruthy();
  await signUp(page);
  await page.getByLabel("项目名称").fill("PPT import project");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "PPT import project" }).first().click();
  await expect(page.getByRole("heading", { name: "PPT import project", level: 1 })).toBeVisible();

  const form = page.getByTestId("meeting-form");
  await form.getByLabel("标题", { exact: true }).fill("周会");
  await form.getByLabel(/开始时间/).fill("2030-06-01T09:30");
  await form.getByRole("button", { name: "登记组会" }).click();
  await expect(form.getByLabel("标题", { exact: true })).toHaveValue("");

  const panel = page.getByTestId("meeting-ppt-import");
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("ppt-meeting-select")).toHaveValue(/.+/);

  const deck = await buildPptx([
    { title: "开场", body: ["研究问题", "baseline accuracy 91%"], notes: "第一页讲稿" },
    { title: "结果", body: ["方法 A 更好"] },
  ]);
  await panel.getByTestId("ppt-file").setInputFiles({
    name: "deck.pptx",
    mimeType: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    buffer: deck,
  });
  await panel.getByTestId("ppt-upload").click();

  await expect(panel.getByTestId("ppt-detail")).toBeVisible();
  await expect(panel.getByTestId("ppt-slide")).toHaveCount(2);
  await expect(panel.getByTestId("ppt-slide-section").first()).toContainText("开场");
  await expect(panel.getByTestId("ppt-slide-section").first()).toContainText("第一页讲稿");

  await panel.getByTestId("ppt-generate").click();
  const questions = panel.getByTestId("ppt-question");
  await expect(questions).toHaveCount(2);
  await expect(questions.first().getByTestId("ppt-ai-label")).toHaveText("AI 模拟提问");
  await expect(panel.getByTestId("ppt-dropped")).toContainText("丢弃了 1 条");

  const first = questions.first();
  await first.getByTestId("ppt-ask-input").fill("这个结论来自验证集吗？");
  await first.getByTestId("ppt-ask-submit").click();
  await expect(first.getByTestId("ppt-turn")).toHaveCount(2);
  await expect(first.getByTestId("ppt-turn").nth(1)).toContainText("回答");
  await expect(first.getByTestId("ppt-turn").nth(1).getByTestId("ppt-ai-label")).toHaveText(
    "AI 模拟提问",
  );
  await expect(first.getByTestId("ppt-citation").first()).toContainText("第 1 页");
});
