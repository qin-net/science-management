// Experiment memory over existing project memory rows (specs/brain-experiment-memory.md, E1-E4).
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

async function createProject(
  page: Page,
  name: string,
): Promise<{ url: string; id: string }> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  const url = page.url();
  return { url, id: url.split("/projects/")[1].split(/[?#]/)[0] };
}

async function registerRun(page: Page, projectId: string, title: string): Promise<string> {
  const response = await page.request.post(
    `/api/v1/projects/${projectId}/experiment-runs`,
    {
      data: {
        title,
        commit: "a".repeat(40),
        dataset_version: "corpus v1",
        environment: "python 3.11",
        seed: 7,
        parameters: "lr=0.1",
        result: "accuracy 0.9",
        outcome: "completed",
        metrics: [],
      },
    },
  );
  expect(response.status()).toBe(201);
  return (await response.json()).id;
}

async function addMemory(
  page: Page,
  runId: string,
  category: string,
  title: string,
  body: string,
) {
  const form = page.getByTestId("experiment-memory-form");
  await form.getByTestId("experiment-memory-run").selectOption(runId);
  await form.getByTestId("experiment-memory-category").selectOption(category);
  await form.getByTestId("experiment-memory-title").fill(title);
  await form.getByTestId("experiment-memory-body").fill(body);
  await form.getByTestId("experiment-memory-add").click();
  await expect(form.getByTestId("experiment-memory-title")).toHaveValue("");
}

function assertNoPlaceholders(text: string) {
  expect(text).not.toMatch(/NaN|undefined|null/);
}

test("E1: a project without runs shows honest experiment memory empty states", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page, "Empty experiments");
  await expect(page.getByTestId("experiment-memory-empty")).toBeVisible();
  await expect(page.getByTestId("experiment-memory-reminders-empty")).toHaveText(
    "没有到期的实验复查提醒。",
  );
  await expect(page.getByTestId("experiment-memory-no-runs")).toBeVisible();
  assertNoPlaceholders(await page.getByTestId("experiment-memory").innerText());
});

test("E2: a memory is tied to a real run and shows its evidence", async ({ page }) => {
  await signUp(page);
  const { id } = await createProject(page, "Runs and memory");
  const runId = await registerRun(page, id, "Baseline run");
  await page.reload();
  await expect(page.getByTestId("experiment-memory-no-runs")).toHaveCount(0);

  await addMemory(
    page,
    runId,
    "outcome",
    "Smaller batch was stable",
    "Batch 16 reached the same accuracy without the loss spike.",
  );
  const item = page.getByTestId("experiment-memory-item");
  await expect(item).toHaveCount(1);
  await expect(item.getByTestId("experiment-memory-category-label")).toHaveText("结果");
  await expect(item.getByTestId("experiment-memory-item-title")).toHaveText(
    "Smaller batch was stable",
  );
  await expect(item.getByTestId("experiment-memory-item-body")).toContainText(
    "Batch 16",
  );
  await expect(item.getByTestId("experiment-memory-run-link")).toContainText(
    "Baseline run",
  );
  assertNoPlaceholders(await page.getByTestId("experiment-memory").innerText());

  await page.reload();
  await expect(page.getByTestId("experiment-memory-item-title")).toHaveText(
    "Smaller batch was stable",
  );
});

test("E3: edit, confirm and delete keep the record explicit", async ({ page }) => {
  await signUp(page);
  const { id } = await createProject(page, "Edits");
  const runId = await registerRun(page, id, "Candidate run");
  await page.reload();
  await addMemory(page, runId, "lesson", "Old lesson", "First wording.");

  await page.getByTestId("experiment-memory-edit").click();
  await page.getByTestId("experiment-memory-edit-title").fill("Renamed lesson");
  await page.getByTestId("experiment-memory-save").click();
  await expect(page.getByTestId("experiment-memory-item-title")).toHaveText(
    "Renamed lesson",
  );

  await page.getByTestId("experiment-memory-review").click();
  await expect(page.getByTestId("experiment-memory-item-title")).toHaveText(
    "Renamed lesson",
  );
  assertNoPlaceholders(await page.getByTestId("experiment-memory").innerText());

  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByTestId("experiment-memory-delete").click();
  await expect(page.getByTestId("experiment-memory-empty")).toBeVisible();
});

test("E4: an archived project keeps the memory readable but hides writes", async ({
  page,
}) => {
  await signUp(page);
  const { id } = await createProject(page, "Frozen experiments");
  const runId = await registerRun(page, id, "Frozen run");
  await page.reload();
  await addMemory(page, runId, "decision", "Keep this result", "It still applies.");

  await page.getByRole("button", { name: "归档项目" }).click();
  await expect(page.getByText("已归档，只读")).toBeVisible();
  await expect(page.getByTestId("experiment-memory-form")).toHaveCount(0);
  await expect(page.getByTestId("experiment-memory-edit")).toHaveCount(0);
  await expect(page.getByTestId("experiment-memory-review")).toHaveCount(0);
  await expect(page.getByTestId("experiment-memory-item-title")).toHaveText(
    "Keep this result",
  );
  assertNoPlaceholders(await page.getByTestId("experiment-memory").innerText());
});
