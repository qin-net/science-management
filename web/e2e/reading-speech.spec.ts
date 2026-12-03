// Browser speech reading (specs/reading-speech.md S1-S6), driven through the real UI with a
// deterministic speechSynthesis stand-in. No real audio is produced.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

type SpeechState = {
  utterances: { text: string; rate: number; lang: string }[];
  cancels: number;
  paused: boolean;
  speaking: boolean;
  cancelTotal: number;
};

/** Installs a fake speechSynthesis that records utterances and supports the controls the UI uses. */
async function installFakeSpeech(page: Page) {
  await page.addInitScript(() => {
    const CANCEL_TOTAL = "__speech_cancel_total";
    const bumpCancel = () => {
      try {
        const next = Number(sessionStorage.getItem(CANCEL_TOTAL) ?? "0") + 1;
        sessionStorage.setItem(CANCEL_TOTAL, String(next));
      } catch {
        // about:blank and opaque origins have no usable storage; the in-memory count still works.
      }
    };
    const total = () => {
      try {
        return Number(sessionStorage.getItem(CANCEL_TOTAL) ?? "0");
      } catch {
        return 0;
      }
    };

    type FakeUtterance = {
      text: string;
      rate: number;
      lang: string;
      voice: null;
      onend: (() => void) | null;
      onerror: ((event: { error: string }) => void) | null;
    };
    const utterances: FakeUtterance[] = [];
    class Utterance implements FakeUtterance {
      text: string;
      rate = 1;
      lang = "";
      voice = null;
      onend: (() => void) | null = null;
      onerror: ((event: { error: string }) => void) | null = null;
      constructor(text: string) {
        this.text = text;
      }
    }

    let cancels = 0;
    const synth = {
      paused: false,
      speaking: false,
      getVoices: () => [{ name: "E2E fake voice", lang: "en-US" }],
      speak(utterance: FakeUtterance) {
        utterances.push(utterance);
        synth.speaking = true;
        synth.paused = false;
      },
      cancel() {
        cancels += 1;
        bumpCancel();
        synth.speaking = false;
        synth.paused = false;
      },
      pause() {
        synth.paused = true;
      },
      resume() {
        synth.paused = false;
      },
      addEventListener() {
        return undefined;
      },
      removeEventListener() {
        return undefined;
      },
    };

    Object.defineProperty(window, "speechSynthesis", { configurable: true, get: () => synth });
    Object.defineProperty(window, "SpeechSynthesisUtterance", {
      configurable: true,
      value: Utterance,
    });
    (window as unknown as {
      __speech: {
        utterances: FakeUtterance[];
        readonly cancels: number;
        readonly paused: boolean;
        readonly speaking: boolean;
        end: () => void;
        cancelTotal: () => number;
      };
    }).__speech = {
      utterances,
      get cancels() {
        return cancels;
      },
      get paused() {
        return synth.paused;
      },
      get speaking() {
        return synth.speaking;
      },
      end() {
        const last = utterances.at(-1);
        synth.speaking = false;
        last?.onend?.();
      },
      cancelTotal: total,
    };
  });
}

async function speechState(page: Page): Promise<SpeechState> {
  return page.evaluate(() => {
    const fake = (window as unknown as {
      __speech?: {
        utterances: { text: string; rate: number; lang: string }[];
        cancels: number;
        paused: boolean;
        speaking: boolean;
        cancelTotal: () => number;
      };
    }).__speech;
    if (!fake) {
      throw new Error("fake speechSynthesis is not installed");
    }
    return {
      utterances: fake.utterances.map((item) => ({
        text: item.text,
        rate: item.rate,
        lang: item.lang,
      })),
      cancels: fake.cancels,
      paused: fake.paused,
      speaking: fake.speaking,
      cancelTotal: fake.cancelTotal(),
    };
  });
}

async function signUp(page: Page): Promise<string> {
  const email = `e2e-${randomUUID()}@example.com`;
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("E2E User");
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await expect(page.getByRole("heading", { name: "新建研究项目" })).toBeVisible();
  return email;
}

async function createProject(page: Page, name = "Speech project"): Promise<string> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return page.url();
}

async function uploadAndOpen(page: Page, file: string) {
  await page.getByTestId("upload-input").setInputFiles(fixture(file));
  const row = page.getByTestId("paper-row").first();
  await expect(row.getByTestId("job-status")).toHaveAttribute("data-status", "succeeded");
  await row.getByRole("link").click();
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  await expect(page.getByTestId("block").first()).toBeVisible();
}

const blockRow = (page: Page, text: string) =>
  page.getByTestId("block-row").filter({ hasText: text });

test("READ-09 S1-S4: reads only the block text, applies the rate, and replaces the previous block", async ({
  page,
}) => {
  await installFakeSpeech(page);
  await signUp(page);
  await createProject(page);
  await uploadAndOpen(page, "multipage.pdf");

  const panel = page.getByTestId("speech-panel");
  await expect(panel).toBeVisible();
  await expect(panel).toContainText("可用音色因设备而异");
  await expect(panel).toContainText("不发送到服务器");

  // S1: the utterance is exactly the block's text, not the page label or a decoration.
  await blockRow(page, "Marker text 2").getByTestId("speak-block").click();
  await expect.poll(async () => (await speechState(page)).utterances.length).toBe(1);
  expect((await speechState(page)).utterances).toEqual([
    { text: "Marker text 2", rate: 1, lang: "en-US" },
  ]);
  await expect(page.getByTestId("speech-status")).toHaveText("正在朗读");

  // S2 and S3: choosing 1.5 applies to the next utterance, and starting another block cancels.
  await page.getByTestId("speech-rate").selectOption("1.5");
  const beforeSecond = await speechState(page);
  await blockRow(page, "Marker text 1").getByTestId("speak-block").click();
  await expect.poll(async () => (await speechState(page)).utterances.length).toBe(2);
  const second = await speechState(page);
  expect(second.utterances[1]).toEqual({ text: "Marker text 1", rate: 1.5, lang: "en-US" });
  expect(second.cancels).toBeGreaterThan(beforeSecond.cancels);

  // S4: pause and continue drive the browser API and the status text.
  await page.getByTestId("speech-toggle").click();
  expect((await speechState(page)).paused).toBe(true);
  await expect(page.getByTestId("speech-toggle")).toHaveText("继续");
  await expect(page.getByTestId("speech-status")).toHaveText("已暂停");
  await page.getByTestId("speech-toggle").click();
  expect((await speechState(page)).paused).toBe(false);
  await expect(page.getByTestId("speech-toggle")).toHaveText("暂停");
  await expect(page.getByTestId("speech-status")).toHaveText("正在朗读");

  // A natural end returns the panel to idle.
  await page.evaluate(() => {
    (window as unknown as { __speech: { end: () => void } }).__speech.end();
  });
  await expect(page.getByTestId("speech-status")).toHaveText("未在朗读");

  // S5a: changing the PDF page stops playback.
  await blockRow(page, "Marker text 1").getByTestId("speak-block").click();
  const beforePage = (await speechState(page)).cancelTotal;
  await page.getByRole("button", { name: "下一页" }).click();
  await expect(page.getByTestId("page-indicator")).toHaveText("第 2 / 4 页");
  await expect
    .poll(async () => (await speechState(page)).cancelTotal)
    .toBeGreaterThan(beforePage);
});

test("READ-09 S5: switching the PDF version and leaving the route stop playback", async ({ page }) => {
  await installFakeSpeech(page);
  await signUp(page);
  await createProject(page);
  await uploadAndOpen(page, "multipage.pdf");

  // Uploading a new version starts v2; then switching back to v1 invalidates the reading context.
  await page.getByLabel("上传新版本").setInputFiles(fixture("multipage.pdf"));
  await expect(page.getByRole("button", { name: /v2.*当前/ })).toBeDisabled();
  await expect(page.getByTestId("block").first()).toBeVisible();

  await blockRow(page, "Marker text 1").getByTestId("speak-block").click();
  await expect.poll(async () => (await speechState(page)).utterances.length).toBe(1);
  await expect(page.getByTestId("speech-status")).toHaveText("正在朗读");
  const beforeVersion = (await speechState(page)).cancelTotal;
  const v1 = page.getByRole("button", { name: "v1", exact: true });
  await v1.click();
  await expect(v1).toBeDisabled();
  await expect
    .poll(async () => (await speechState(page)).cancelTotal)
    .toBeGreaterThan(beforeVersion);

  // Leaving the reader through the client-side brand link unmounts it and cancels too.
  await blockRow(page, "Marker text 1").getByTestId("speak-block").click();
  await expect.poll(async () => (await speechState(page)).utterances.length).toBe(2);
  await expect(page.getByTestId("speech-status")).toHaveText("正在朗读");
  const beforeRoute = (await speechState(page)).cancelTotal;
  await page.getByRole("link", { name: "ResearchOS" }).click();
  await expect
    .poll(async () => (await speechState(page)).cancelTotal)
    .toBeGreaterThan(beforeRoute);
});

test("READ-09 S6: without speechSynthesis the reader says so and shows no dead buttons", async ({
  page,
}) => {
  await page.addInitScript(() => {
    Object.defineProperty(window, "speechSynthesis", {
      configurable: true,
      get: () => undefined,
    });
  });
  await signUp(page);
  await createProject(page, "No speech project");
  await uploadAndOpen(page, "multipage.pdf");

  await expect(page.getByTestId("speech-unsupported")).toHaveText("当前浏览器不支持语音朗读");
  await expect(page.getByTestId("speech-panel")).toHaveCount(0);
  await expect(page.getByTestId("speak-block")).toHaveCount(0);
});
