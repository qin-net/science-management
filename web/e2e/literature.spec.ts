// Literature search and metadata import (specs/002, J1-J6 and G5), driven through the real UI.
// The three sources are a local stand-in that replays recorded responses; scripts/e2e.py runs it
// and exposes a small control URL so each test can make one source slow, limited or broken.
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type Browser, type Page, test } from "@playwright/test";

const FIXTURES = process.env.E2E_FIXTURES ?? "";
const CONTROL = process.env.E2E_CONTROL ?? "";
const fixture = (name: string) => path.join(FIXTURES, name);

async function control(page: Page, route: string): Promise<{ count?: number }> {
  const response = await page.request.get(`${CONTROL}${route}`);
  expect(response.ok(), `control ${route}`).toBeTruthy();
  return response.json();
}

const setMode = (page: Page, source: string, mode: string) =>
  control(page, `/set?source=${source}&mode=${mode}`);

test.beforeEach(async ({ page }) => {
  await control(page, "/reset");
});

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

async function createProject(page: Page, name = "Literature project"): Promise<string> {
  await page.getByLabel("项目名称").fill(name);
  await page.getByRole("button", { name: "创建项目" }).click();
  await page.getByRole("link", { name }).first().click();
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  return page.url();
}

async function search(page: Page, query = "attention is all you need") {
  const panel = page.getByTestId("literature-search");
  await panel.getByLabel("关键词").fill(query);
  await panel.getByRole("button", { name: "检索", exact: true }).click();
}

const status = (page: Page, source: string) =>
  page.locator(`[data-testid="source-status"][data-source="${source}"]`);

const transformer = (page: Page) =>
  page.getByTestId("search-result").filter({ hasText: "arXiv 1706.03762" });

test("J1: all three sources are listed with status and time, results are merged and labeled", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page);
  await search(page);

  await expect(page.getByTestId("search-response")).toHaveAttribute("data-outcome", "results");
  for (const source of ["arxiv", "openalex", "crossref"]) {
    await expect(status(page, source)).toHaveAttribute("data-status", "ok");
    await expect(status(page, source).getByTestId("source-duration")).toContainText("ms");
  }
  if (process.env.SEARCH_EMBEDDING_MODEL_DIR) {
    await expect(page.getByTestId("ranking-note")).toContainText("按语义相关性排序");
    await expect(transformer(page).getByTestId("result-relevance")).toContainText("语义相关性");
  } else {
    await expect(page.getByTestId("ranking-note")).toHaveText("语义模型未配置，已按各来源名次融合。");
  }
  expect(await page.getByTestId("search-result").count()).toBeGreaterThan(3);

  // The arXiv record has no DOI and no venue: both are shown as unknown, not blank.
  await expect(transformer(page).getByTestId("missing")).toContainText("期刊/会议");
  await expect(transformer(page).getByTestId("missing")).toContainText("DOI");
  await expect(transformer(page)).toContainText("期刊/会议未知");
  const text = await page.getByTestId("search-response").innerText();
  expect(text).not.toContain("undefined");
  expect(text).not.toContain("null");
  expect(text).not.toContain("NaN");

  const before = await page.getByTestId("search-result").count();
  const openalexRequests = (await control(page, "/seen?source=openalex")).count;
  const filters = page.getByRole("group", { name: "筛选本次结果" });
  await filters.getByLabel("有 DOI").check();
  await filters.getByLabel("被引计数来源").selectOption("openalex");
  await expect(transformer(page)).toHaveCount(0);
  await filters.getByLabel("最低被引次数").fill("999999999");
  await expect(page.getByText("本次结果中没有同时符合这些条件的文献。")).toBeVisible();
  await filters.getByRole("button", { name: "清除筛选" }).click();
  await expect(page.getByTestId("search-result")).toHaveCount(before);
  expect((await control(page, "/seen?source=openalex")).count).toBe(openalexRequests);
});

test("PubMed is independently selectable and returns a link to the original record", async ({ page }) => {
  await signUp(page);
  await createProject(page);
  const sourcePicker = page.getByTestId("literature-search").getByRole("group", { name: "检索来源" });
  const pubmed = sourcePicker.getByRole("checkbox", { name: "PubMed" });
  await expect(pubmed).not.toBeChecked();
  await expect(sourcePicker.getByRole("checkbox", { name: "Crossref" })).toBeChecked();
  await pubmed.check();
  for (const source of ["arXiv", "OpenAlex", "Crossref"]) {
    await sourcePicker.getByRole("checkbox", { name: source }).uncheck();
  }
  await expect(sourcePicker.getByRole("link", { name: "NCBI 使用声明" })).toBeVisible();
  await search(page, "public health outcomes");
  await expect(status(page, "pubmed")).toHaveAttribute("data-status", "ok");
  await expect(status(page, "crossref")).toHaveCount(0);
  const result = page.getByTestId("search-result").filter({ hasText: "Synthetic PubMed lead" });
  await expect(result).toContainText("来源：PubMed");
  await expect(result.locator('a[href="https://pubmed.ncbi.nlm.nih.gov/90000002/"]')).toBeVisible();
  await expect(result.getByRole("link", { name: "PMID 90000002" })).toHaveAttribute(
    "href", "https://pubmed.ncbi.nlm.nih.gov/90000002/",
  );
  await expect(result.getByRole("link", { name: "PMCID PMC90000002" })).toHaveAttribute(
    "href", "https://pmc.ncbi.nlm.nih.gov/articles/PMC90000002/",
  );
  expect((await control(page, "/seen?source=pubmed")).count).toBe(2);
});

test("DBLP can be selected in search and Radar, with incompatible year inputs explained", async ({ page }) => {
  await signUp(page);
  await createProject(page);
  const literature = page.getByTestId("literature-search");
  const picker = literature.getByRole("group", { name: "检索来源" });
  await expect(picker.getByRole("checkbox", { name: "DBLP" })).not.toBeChecked();
  for (const source of ["arXiv", "OpenAlex", "Crossref"]) {
    await picker.getByRole("checkbox", { name: source }).uncheck();
  }
  await picker.getByRole("checkbox", { name: "DBLP" }).check();
  const year = literature.getByLabel("起始年份");
  const submit = literature.getByRole("button", { name: "检索", exact: true });
  await year.fill("2020");
  await expect(literature.getByText(/DBLP、GitHub 和 Zenodo 不支持年份范围/)).toBeVisible();
  await expect(submit).toBeDisabled();
  await year.fill("");
  await search(page, "bibliographic index");
  await expect(status(page, "dblp")).toHaveAttribute("data-status", "ok");
  await expect(status(page, "crossref")).toHaveCount(0);
  const first = literature.getByTestId("search-result").filter({ hasText: "Synthetic DBLP lead." });
  await expect(first).toContainText("来源：DBLP");
  await expect(first.getByRole("link", { name: "来源页面" }))
    .toHaveAttribute("href", "https://dblp.org/rec/conf/fixture/ChenG23");

  const radar = page.getByRole("region", { name: "文献雷达" });
  const radarPicker = radar.getByRole("group", { name: "雷达来源" });
  for (const source of ["arXiv", "OpenAlex", "Crossref"]) {
    await radarPicker.getByRole("checkbox", { name: source }).uncheck();
  }
  await radarPicker.getByRole("checkbox", { name: "DBLP" }).check();
  await radar.getByLabel("雷达关键词").fill("bibliographic index");
  const radarYear = radar.getByLabel("起始年份");
  const capture = radar.getByRole("button", { name: "采集检索快照" });
  await radarYear.fill("2020");
  await expect(radar.getByText(/DBLP、GitHub 和 Zenodo 不支持年份范围/)).toBeVisible();
  await expect(capture).toBeDisabled();
  await expect(radar.getByRole("button", { name: "保存追踪范围" })).toBeDisabled();
  await radarYear.fill("");
  await capture.click();
  await expect(radar.getByText(/DBLP · 成功/)).toBeVisible();
});

test("Semantic Scholar is opt-in for search and Radar and keeps ranking internal", async ({ page }) => {
  await signUp(page);
  await createProject(page);
  const literature = page.getByTestId("literature-search");
  const picker = literature.getByRole("group", { name: "检索来源" });
  const scholar = picker.getByRole("checkbox", { name: "Semantic Scholar" });
  await expect(scholar).not.toBeChecked();
  for (const source of ["arXiv", "OpenAlex", "Crossref"]) {
    await expect(picker.getByRole("checkbox", { name: source })).toBeChecked();
    await picker.getByRole("checkbox", { name: source }).uncheck();
  }
  await scholar.check();
  await expect(picker.getByRole("link", { name: "Semantic Scholar API 条款" })).toBeVisible();
  await expect(literature.getByRole("checkbox", { name: /使用远端 BGE-M3/ })).toBeDisabled();
  await literature.getByLabel("起始年份").fill("2018");
  await literature.getByLabel("截止年份").fill("2020");
  await search(page, "graph publication search");
  await expect(status(page, "semantic_scholar")).toHaveAttribute("data-status", "ok");
  await expect(status(page, "crossref")).toHaveCount(0);
  const title = "Synthetic Semantic Scholar lead";
  const link = "https://www.semanticscholar.org/paper/aabbcc00112233445566778899aabbccddeeff00?utm_source=api";
  const lead = literature.getByTestId("search-result").filter({ hasText: title });
  await expect(lead).toContainText("Semantic Scholar 19");
  await expect(lead.getByRole("link", { name: "来源页面" })).toHaveAttribute("href", link);

  const radar = page.getByRole("region", { name: "文献雷达" });
  const radarPicker = radar.getByRole("group", { name: "雷达来源" });
  const radarScholar = radarPicker.getByRole("checkbox", { name: "Semantic Scholar" });
  await expect(radarScholar).not.toBeChecked();
  for (const source of ["arXiv", "OpenAlex", "Crossref"]) {
    await radarPicker.getByRole("checkbox", { name: source }).uncheck();
  }
  await radarScholar.check();
  await radar.getByLabel("雷达关键词").fill("graph radar capture");
  await radar.getByRole("button", { name: "采集检索快照" }).click();
  await expect(radar.getByText(/Semantic Scholar · 成功/)).toBeVisible();
  await radar.getByText("本次结果（2）", { exact: true }).click();
  await expect(radar.getByRole("link", { name: title })).toHaveAttribute("href", link);
  expect((await control(page, "/seen?source=semantic_scholar")).count).toBe(2);
});

test("IEEE is explicitly unavailable without a key and ACM is an honest 10.1145 view", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page);
  const literature = page.getByTestId("literature-search");
  const picker = literature.getByRole("group", { name: "检索来源" });
  const ieee = picker.getByRole("checkbox", { name: "IEEE Xplore" });
  const acm = picker.getByRole("checkbox", { name: "ACM Digital Library" });
  await expect(ieee).not.toBeChecked();
  await expect(acm).not.toBeChecked();
  for (const source of ["arXiv", "OpenAlex", "Crossref"]) {
    await picker.getByRole("checkbox", { name: source }).uncheck();
  }

  await ieee.check();
  await expect(picker.getByRole("link", { name: "IEEE Xplore API 条款" })).toBeVisible();
  await search(page, "photonics metadata");
  const ieeeStatus = status(page, "ieee");
  await expect(ieeeStatus).toHaveAttribute("data-status", "unavailable");
  await expect(ieeeStatus).toHaveAttribute("data-reason", "ieee_api_key_missing");
  await expect(ieeeStatus.getByTestId("source-message")).toContainText("IEEE Xplore API key");
  // An unavailable source never shows a fabricated count or fake results.
  await expect(ieeeStatus).not.toContainText("返回 0 条");
  await expect(page.getByTestId("search-result")).toHaveCount(0);
  expect((await control(page, "/seen?source=ieee")).count).toBe(0);

  // Retrying is a fresh request, but still no upstream call and no invented answer.
  await literature.getByRole("button", { name: "检索", exact: true }).click();
  await expect(status(page, "ieee")).toHaveAttribute("data-status", "unavailable");
  expect((await control(page, "/seen?source=ieee")).count).toBe(0);

  await ieee.uncheck();
  await acm.check();
  await expect(picker.getByTestId("acm-note")).toBeVisible();
  await search(page, "acm metadata");
  await expect(status(page, "acm")).toHaveAttribute("data-status", "ok");
  await expect(status(page, "crossref")).toHaveCount(0);
  const lead = literature.getByTestId("search-result").filter({ hasText: "Synthetic ACM lead" });
  await expect(lead).toContainText("来源：ACM Digital Library");
  await expect(lead).toContainText("10.1145/3571234.3571235");
  await expect(literature.getByTestId("search-result")).toHaveCount(2);
  await expect(
    literature.getByTestId("search-result").filter({ hasText: "A record outside the ACM prefix" }),
  ).toHaveCount(0);
  expect((await control(page, "/seen?source=acm")).count).toBe(1);

  // A failing ACM view is visible and retryable; the retry fetches afresh, not from cache.
  await setMode(page, "acm", "unavailable");
  await literature.getByLabel("关键词").fill("acm second query");
  await literature.getByRole("button", { name: "检索", exact: true }).click();
  await expect(status(page, "acm")).toHaveAttribute("data-status", "unavailable");
  await expect(status(page, "acm").getByTestId("source-message")).toContainText("暂时无法访问");
  await setMode(page, "acm", "ok");
  await literature.getByRole("button", { name: "检索", exact: true }).click();
  await expect(status(page, "acm")).toHaveAttribute("data-status", "ok");
});

test("J2: failing sources say why while the working source still shows results", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page);
  await setMode(page, "openalex", "rate_limited");
  await setMode(page, "crossref", "slow");
  await search(page);

  await expect(page.getByTestId("search-response")).toHaveAttribute("data-outcome", "partial");
  await expect(status(page, "arxiv")).toHaveAttribute("data-status", "ok");
  await expect(status(page, "openalex")).toHaveAttribute("data-status", "rate_limited");
  await expect(status(page, "openalex").getByTestId("source-message")).toContainText("秒后再试");
  await expect(status(page, "crossref")).toHaveAttribute("data-status", "timeout");
  await expect(status(page, "crossref").getByTestId("source-message")).toContainText("没有响应");
  expect(await page.getByTestId("search-result").count()).toBeGreaterThan(0);

  // Searching again inside the cooldown does not ask OpenAlex again.
  const before = (await control(page, "/seen?source=openalex")).count;
  await setMode(page, "crossref", "ok");
  await search(page, "transformer");
  await expect(status(page, "openalex")).toHaveAttribute("data-status", "cooling_down");
  expect((await control(page, "/seen?source=openalex")).count).toBe(before);
});

test("J2: when every source fails the page lists reasons and never says nothing was found", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page);
  for (const source of ["arxiv", "openalex", "crossref"]) {
    await setMode(page, source, "unavailable");
  }
  await search(page);

  await expect(page.getByTestId("outcome-all-failed")).toContainText("所有来源都没有返回结果");
  await expect(page.getByTestId("source-status")).toHaveCount(3);
  for (const source of ["arxiv", "openalex", "crossref"]) {
    await expect(status(page, source)).toHaveAttribute("data-status", "unavailable");
  }
  await expect(page.getByText("没有找到匹配的文献")).toHaveCount(0);
  await expect(page.getByTestId("search-result")).toHaveCount(0);

  // Sources that really have nothing are a different message.
  await control(page, "/reset");
  for (const source of ["arxiv", "openalex", "crossref"]) {
    await setMode(page, source, "empty");
  }
  await search(page, "zzz no such paper");
  await expect(page.getByTestId("outcome-no-match")).toHaveText("没有找到匹配的文献");
  await expect(page.getByTestId("outcome-all-failed")).toHaveCount(0);
});

test("J3, J5: import adds a paper without a PDF; it opens as metadata and takes a PDF upload", async ({
  page,
}) => {
  await signUp(page);
  const projectUrl = await createProject(page);
  await search(page);

  const result = transformer(page);
  await expect(result).toHaveCount(1);
  await result.getByRole("button", { name: "导入" }).click();
  await expect(result.getByTestId("in-project")).toHaveText("已在项目中");
  await expect(result.getByRole("button", { name: "导入" })).toHaveCount(0);

  const row = page.getByTestId("paper-row");
  await expect(row).toHaveCount(1);
  await expect(row.getByTestId("no-pdf")).toHaveText("无 PDF");
  await expect(row.getByTestId("job-status")).toHaveCount(0);

  // Still there after a reload, and a fresh search recognises it.
  await page.goto(projectUrl);
  await expect(page.getByTestId("paper-row").getByTestId("no-pdf")).toBeVisible();
  await search(page);
  await expect(transformer(page).getByTestId("in-project")).toBeVisible();
  await expect(transformer(page).getByRole("button", { name: "导入" })).toHaveCount(0);

  // The paper page shows the metadata and links, with no reader.
  await page.getByTestId("paper-row").getByRole("link").click();
  await expect(page.getByTestId("no-pdf-page")).toBeVisible();
  await expect(page.getByTestId("paper-abstract")).toContainText("dominant sequence transduction");
  await expect(page.getByTestId("page-indicator")).toHaveCount(0);
  const external = page.getByTestId("no-pdf-page").locator("a[target='_blank']");
  expect(await external.count()).toBeGreaterThan(0);
  for (const link of await external.all()) {
    await expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(await link.getAttribute("href")).toMatch(/^https?:\/\//);
  }
  await expect(page.locator("label", { hasText: "标题（来自 arXiv）" })).toBeVisible();

  // Uploading a PDF turns it into the normal reader flow. The metadata from the source stays.
  await page.getByLabel("上传 PDF").setInputFiles(fixture("rotate-0.pdf"));
  await expect(page.getByTestId("page-indicator")).toBeVisible();
  await expect(page.getByRole("button", { name: "v1（当前）" })).toBeVisible();
  await expect(page.getByLabel("arXiv ID")).toHaveValue("1706.03762");
  await expect(page.locator("label", { hasText: "标题（来自 arXiv）" })).toBeVisible();
});

test("citation network shares years between the interactive graph and accessible list", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page);
  await search(page);
  const result = transformer(page);
  await result.getByRole("button", { name: "导入" }).click();
  await expect(result.getByTestId("in-project")).toBeVisible();
  const originalRequests = (await control(page, "/seen?source=openalex")).count ?? 0;
  await page.getByTestId("paper-row").getByRole("link").click();
  const network = page.getByRole("region", { name: "引文网络" });
  await expect(network).toBeVisible();
  expect((await control(page, "/seen?source=openalex")).count).toBe(originalRequests);

  await network.getByRole("button", { name: "查询引文网络" }).click();
  await expect(network.getByRole("link", { name: "查看中心文献" }))
    .toHaveAttribute("href", "https://openalex.org/W1001");
  const references = network.getByRole("region", { name: "本文引用 →" });
  const citations = network.getByRole("region", { name: "← 引用本文" });
  const graph = network.getByRole("region", { name: "引文关系图" });
  await expect(graph.getByText("实线 · OpenAlex 已核对的引用关系")).toBeVisible();
  await expect(graph.locator(".react-flow__edge-path[marker-end]")).toHaveCount(3);
  const viewport = graph.getByTestId("citation-graph-viewport").locator(".react-flow__viewport");
  const transform = () => viewport.evaluate((item) => getComputedStyle(item).transform);
  const beforeZoom = await transform();
  await graph.getByRole("button", { name: "放大引文图" }).click();
  await expect.poll(transform).not.toBe(beforeZoom);
  await graph.getByRole("button", { name: "适配引文图" }).click();

  const outgoingNode = graph.getByRole("group", { name: /本文引用，Synthetic cited study/ });
  await outgoingNode.click();
  await expect(graph.getByTestId("citation-graph-selection").getByRole("link"))
    .toHaveAttribute("href", "https://openalex.org/W1002");
  const incomingNode = graph.getByRole("group", { name: /引用本文，Synthetic citing study/ });
  await incomingNode.press("Enter");
  await expect(graph.getByTestId("citation-graph-selection").getByRole("link"))
    .toHaveAttribute("href", "https://openalex.org/W1004");
  await references.getByText("2016 年（1）", { exact: true }).click();
  await expect(references.getByRole("link", { name: "Synthetic cited study" }))
    .toHaveAttribute("href", "https://openalex.org/W1002");
  await citations.getByText("2024 年（1）", { exact: true }).click();
  await expect(citations.getByRole("link", { name: "Synthetic citing study" }))
    .toHaveAttribute("href", "https://openalex.org/W1004");
  await expect(references.getByText("年份未知（1）", { exact: true })).toBeVisible();

  const year = network.getByLabel("发表年份", { exact: true });
  await year.selectOption("2024");
  await expect(outgoingNode).toHaveCount(0);
  await expect(incomingNode).toBeVisible();
  await expect(graph.locator(".react-flow__edge-path[marker-end]")).toHaveCount(1);
  await expect(citations.getByRole("link", { name: "Synthetic citing study" })).toBeVisible();
  await expect(references).toContainText("所选年份 0 条");
  await year.selectOption("unknown");
  await expect(incomingNode).toHaveCount(0);
  await expect(references.getByRole("link", { name: "Synthetic reference without a year" }))
    .toHaveAttribute("href", "https://openalex.org/W1003");
  await year.selectOption("all");
  await expect(graph.locator(".react-flow__edge-path[marker-end]")).toHaveCount(3);
  expect((await control(page, "/seen?source=openalex")).count).toBe(originalRequests + 3);
});

test("related research groups same-author, same-topic and key papers with reasons", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page);
  await search(page);
  const result = transformer(page);
  await result.getByRole("button", { name: "导入" }).click();
  await expect(result.getByTestId("in-project")).toBeVisible();
  await page.getByTestId("paper-row").getByRole("link").click();

  const panel = page.getByTestId("related-research");
  await expect(panel).toBeVisible();
  const before = (await control(page, "/seen?source=openalex")).count ?? 0;
  expect((await control(page, "/seen?source=openalex")).count).toBe(before);
  await expect(panel.getByTestId("related-research-hint")).toBeVisible();

  // The arXiv record has no DOI. Give it the DOI the fixture's OpenAlex root answers for,
  // then the explicit action must be the first thing that reaches OpenAlex.
  await page.getByLabel("DOI", { exact: true }).fill("10.1038/nature14539");
  await page.getByRole("button", { name: "保存信息" }).click();
  await expect(page.getByLabel("DOI", { exact: true })).toHaveValue("10.1038/nature14539");
  await expect((await control(page, "/seen?source=openalex")).count).toBe(before);

  await panel.getByRole("button", { name: "查找相关研究" }).click();
  const authors = panel.getByTestId("related-bucket-same_author");
  const topic = panel.getByTestId("related-bucket-same_topic");
  const key = panel.getByTestId("related-bucket-key_reference");
  await expect(authors).toContainText("Same author study");
  await expect(authors).toContainText("Coauthored survey");
  await expect(authors).not.toContainText("Same name but a different author");
  await expect(authors).toContainText("OpenAlex 25 条");
  await expect(authors).toContainText("本次查看窗口最多 10 条");
  await expect(topic).toContainText("Top topic paper");
  await expect(key).toContainText("Key reference B");

  const sameAuthor = authors
    .getByTestId("related-item")
    .filter({ hasText: "Same author study" });
  await expect(sameAuthor.getByTestId("related-item-link"))
    .toHaveAttribute("href", "https://doi.org/10.1234/example.same-author");
  await expect(sameAuthor.getByTestId("related-reasons")).toContainText("同一作者（Jane Doe）");
  await expect(sameAuthor.getByTestId("related-reasons")).toContainText("被引 50 次");

  // W2003 is both a topic match and a key reference: one merged item, both reasons.
  const merged = topic
    .getByTestId("related-item")
    .filter({ hasText: "Top topic paper" });
  await expect(merged).toHaveAttribute("data-buckets", "same_topic,key_reference");
  await expect(merged.getByTestId("related-reasons")).toContainText("同主题：Deep learning");
  await expect(merged.getByTestId("related-reasons")).toContainText("关键参考文献");
  await expect(key.getByTestId("related-item-link").first())
    .toHaveAttribute("href", "https://doi.org/10.1234/example.ref-b");

  expect((await control(page, "/seen?source=openalex")).count).toBe(before + 4);
});

test("J3: a result that already sits in the project cannot be imported twice", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page);
  await search(page);
  await transformer(page).getByRole("button", { name: "导入" }).click();
  await expect(transformer(page).getByTestId("in-project")).toBeVisible();

  // A second tab that still shows the import button hits the duplicate and is pointed at the paper.
  const second = await page.context().newPage();
  await second.goto(page.url());
  await search(second);
  await expect(transformer(second).getByTestId("in-project")).toBeVisible();
  await expect(page.getByTestId("paper-row")).toHaveCount(1);
});

async function secondUser(browser: Browser) {
  const context = await browser.newContext();
  const page = await context.newPage();
  const email = await signUp(page);
  return { context, page, email };
}

test("J4: a viewer has no search box and a non-member sees not-found", async ({
  browser,
  page,
}) => {
  await signUp(page);
  const projectUrl = await createProject(page);
  await expect(page.getByTestId("literature-search")).toBeVisible();

  const guest = await secondUser(browser);
  await guest.page.goto(projectUrl);
  await expect(guest.page.getByTestId("not-found")).toBeVisible();
  await expect(guest.page.getByTestId("literature-search")).toHaveCount(0);

  await page.getByLabel("添加已注册用户（邮箱）").fill(guest.email);
  await page.locator('select[name="role"]').selectOption("viewer");
  await page.getByRole("button", { name: "添加成员" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: guest.email })).toBeVisible();

  await guest.page.goto(projectUrl);
  await expect(guest.page.getByRole("heading", { name: "文献", exact: false }).first()).toBeVisible();
  await expect(guest.page.getByTestId("literature-search")).toHaveCount(0);
  await guest.context.close();

  // Nothing above reached the sources.
  for (const source of ["arxiv", "openalex", "crossref"]) {
    expect((await control(page, `/seen?source=${source}`)).count).toBe(0);
  }
});

test("J6: while a search runs the button is disabled and no results are shown yet", async ({
  page,
}) => {
  await signUp(page);
  await createProject(page);
  await setMode(page, "arxiv", "delayed");
  await search(page);

  const button = page.getByTestId("literature-search").getByRole("button", { name: "检索中…" });
  await expect(button).toBeDisabled();
  await expect(page.getByTestId("search-progress")).toContainText("正在向");
  await expect(page.getByTestId("search-result")).toHaveCount(0);
  await expect(page.getByTestId("source-status")).toHaveCount(0);

  await expect(page.getByTestId("search-response")).toBeVisible();
  await expect(page.getByTestId("search-progress")).toHaveCount(0);
  await expect(
    page.getByTestId("literature-search").getByRole("button", { name: "检索", exact: true }),
  ).toBeEnabled();
});

test("G5: markup in titles from a source is shown as text and never runs", async ({ page }) => {
  await signUp(page);
  await createProject(page);
  let dialogs = 0;
  page.on("dialog", async (dialog) => {
    dialogs += 1;
    await dialog.dismiss();
  });
  for (const source of ["arxiv", "openalex", "crossref"]) {
    await setMode(page, source, "markup");
  }
  await search(page);

  await expect(page.getByTestId("search-response")).toBeVisible();
  await expect(page.getByText("PWNED-TITLE").first()).toBeVisible();
  await expect(page.getByTestId("search-response").locator("img, script, svg")).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBe(
    undefined,
  );
  expect(dialogs).toBe(0);
});

test("V4: remote reranking applies only to searches explicitly checked", async ({ page }) => {
  await signUp(page);
  await createProject(page);
  const remote = page.getByRole("checkbox", { name: /使用远端 BGE-M3/ });
  const watchSearch = () => page.waitForRequest((request) =>
    request.method() === "POST" && request.url().endsWith("/papers/search"),
  );
  await expect(remote).not.toBeChecked();
  const first = watchSearch();
  await search(page);
  expect((await first).postDataJSON()).not.toHaveProperty("remote_semantic");
  await expect(page.getByTestId("search-result").first()).toBeVisible();

  await remote.check();
  const second = watchSearch();
  await search(page, "remote ranking sample");
  expect((await second).postDataJSON().remote_semantic).toBe(true);
  await expect(page.getByTestId("ranking-note")).toContainText("已按各来源名次融合");
  await expect(page.getByTestId("search-result").first()).toBeVisible();
  await expect(remote).not.toBeChecked();
});
