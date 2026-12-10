import { randomUUID } from "node:crypto";

import { expect, test } from "@playwright/test";

test("G2: acceptance creates a historical milestone that the home link can open", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "没有账号？去注册" }).click();
  await page.getByLabel("显示名称").fill("Milestone tester");
  await page.getByLabel("邮箱").fill(`milestone-${randomUUID()}@example.com`);
  await page.getByLabel(/密码/).fill("correct horse battery");
  await page.getByRole("button", { name: "注册", exact: true }).click();
  await page.getByLabel("项目名称").fill("Pilot study");
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name: "Pilot study", exact: true }).first().click();

  const form = page.getByTestId("milestone-form");
  await form.getByLabel("里程碑标题").fill("Check the pilot");
  await form.getByLabel("验收条件").fill("Two runs match the registered result.");
  await form.getByLabel("目标日期").fill("2027-02-10");
  await form.getByRole("button", { name: "新建里程碑" }).click();
  const card = page.getByTestId("milestone-card");
  await expect(card.getByTestId("milestone-state")).toHaveText("待验收");
  await card.getByRole("button", { name: "验收里程碑" }).click();
  await card.getByLabel("核验记录").fill("Signed comparisons for both runs.");
  await card.getByRole("button", { name: "确认验收" }).click();
  await expect(card.getByTestId("milestone-state")).toHaveText("已验收");
  await card.getByRole("button", { name: "重新打开" }).click();
  await expect(card.getByTestId("milestone-state")).toHaveText("待验收");
  await expect(card.getByTestId("milestone-verification")).toHaveCount(0);

  await page.goto("/");
  const progress = page.getByTestId("project-milestone-progress");
  await expect(progress).toContainText("已验收 0 / 1");
  const meter = progress.getByRole("progressbar", { name: "Pilot study的里程碑验收进度" });
  await expect(meter).toHaveAttribute("value", "0");
  await expect(meter).toHaveAttribute("max", "1");
  await expect(progress.getByRole("link", { name: "查看里程碑" })).toHaveAttribute(
    "href", /\/projects\/[^/]+\/planning#milestones$/,
  );
  const link = page.getByRole("link", { name: "验收里程碑", exact: true });
  await expect(link).toHaveAttribute("href", /milestone_version=2#milestones$/);
  await link.click();
  const history = page.getByTestId("milestone-history");
  await expect(history).toContainText("历史版本 v2 · 当前 v3");
  await expect(history.getByTestId("milestone-state")).toHaveText("已验收");
  await expect(history.getByTestId("milestone-verification")).toHaveText("Signed comparisons for both runs.");
  await expect(card.getByTestId("milestone-state")).toHaveText("待验收");
});
