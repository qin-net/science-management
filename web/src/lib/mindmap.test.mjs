// Pure contract for the deterministic mind map builder (specs/reading-mindmap.md S1-S8).
// Run with: node --test src/lib/mindmap.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { MINDMAP_LIMITS, buildMindmap } from "./mindmap.ts";

function block(id, seq, page, text, kind = "text_line") {
  return { id, seq, page_no: page, kind, text, bbox: null };
}

function heading(id, seq, page, title) {
  return { id, seq, page_no: page, title, bbox: null };
}

const node = (map, id) => map.nodes.find((item) => item.id === id);
const childrenOf = (map, id) => map.nodes.filter((item) => item.parentId === id);

test("S1 nests real headings over the blocks in their sequence range", () => {
  const map = buildMindmap({
    title: "Paper title",
    headings: [
      heading("h2", 10, 3, "Methods"),
      heading("h1", 0, 1, "Introduction"),
    ],
    blocks: [
      block("cover", -2, 1, "Text before the first heading"),
      block("b2", 2, 1, "Second paragraph."),
      block("b1", 1, 1, "First paragraph."),
      block("hblock", 0, 1, "Introduction", "section_header"),
      block("table", 3, 2, "| a | b |", "table"),
      block("b3", 11, 3, "Method detail."),
    ],
  });

  assert.equal(map.source, "structure");
  assert.equal(map.rootId, "root");
  assert.equal(map.truncated, false);
  assert.equal(node(map, "root").label, "Paper title");

  const sections = childrenOf(map, "root");
  assert.deepEqual(sections.map((item) => item.id), ["section:h1", "section:h2"]);
  assert.deepEqual(sections.map((item) => item.depth), [2, 2]);
  assert.equal(node(map, "section:h1").ref.blockId, "h1");
  assert.equal(node(map, "section:h1").ref.pageNo, 1);

  // Only real body blocks in the heading range; before-heading, heading and table are skipped.
  assert.deepEqual(
    childrenOf(map, "section:h1").map((item) => item.id),
    ["block:b1", "block:b2"],
  );
  assert.deepEqual(
    childrenOf(map, "section:h2").map((item) => item.id),
    ["block:b3"],
  );
  assert.equal(node(map, "block:b1").ref.blockId, "b1");
  assert.equal(node(map, "block:b1").ref.pageNo, 1);
  assert.equal(node(map, "block:b1").depth, 3);
  assert.ok(map.nodes.every((item) => item.depth <= MINDMAP_LIMITS.maxDepth));
});

test("S2 falls back to page groups when no section headings exist", () => {
  const map = buildMindmap({
    filename: "paper.pdf",
    headings: [],
    blocks: [
      block("p2", 5, 2, "Second page text"),
      block("p1", 1, 1, "First page text"),
      block("blank", 2, 1, "   "),
      block("p3", 9, 3, "Third page text"),
    ],
  });

  assert.equal(map.source, "pages");
  assert.equal(node(map, "root").label, "paper.pdf");
  assert.deepEqual(
    childrenOf(map, "root").map((item) => item.id),
    ["page:1", "page:2", "page:3"],
  );
  assert.deepEqual(
    childrenOf(map, "root").map((item) => item.label),
    ["第 1 页", "第 2 页", "第 3 页"],
  );
  assert.equal(node(map, "page:1").ref.blockId, null);
  assert.equal(node(map, "page:1").ref.pageNo, 1);
  assert.deepEqual(
    childrenOf(map, "page:1").map((item) => item.id),
    ["block:p1"],
  );
  assert.deepEqual(
    childrenOf(map, "page:2").map((item) => item.id),
    ["block:p2"],
  );
});

test("S4 caps top-level groups, total nodes and depth, and reports omitted content", () => {
  const headings = Array.from({ length: 12 }, (_, index) =>
    heading(`h${index}`, index * 10, index + 1, `Section ${index + 1}`),
  );
  const blocks = headings.flatMap((item, index) =>
    Array.from({ length: 5 }, (_, offset) =>
      block(`b${index}-${offset}`, item.seq + offset + 1, item.page_no, `Body ${index}-${offset}`),
    ),
  );

  const first = buildMindmap({ title: "Long paper", headings, blocks });
  const second = buildMindmap({
    title: "Long paper",
    headings: [...headings].reverse(),
    blocks: [...blocks].reverse(),
  });

  assert.equal(first.nodes.length, MINDMAP_LIMITS.maxNodes);
  assert.equal(first.nodes.filter((item) => item.depth === 2).length, MINDMAP_LIMITS.maxTopLevel);
  assert.ok(first.nodes.every((item) => item.depth <= MINDMAP_LIMITS.maxDepth));
  assert.equal(first.truncated, true);
  assert.equal(first.truncatedSections, 4);
  assert.ok(first.truncatedChildren > 0);
  assert.deepEqual(
    first.nodes.map((item) => item.id),
    second.nodes.map((item) => item.id),
  );
  assert.deepEqual(
    first.nodes.map((item) => item.label),
    second.nodes.map((item) => item.label),
  );
  // The first eight sections survive; Section 9 and later do not.
  assert.ok(first.nodes.some((item) => item.label === "Section 8"));
  assert.ok(!first.nodes.some((item) => item.label === "Section 9"));
});

test("S2/S4 also caps the page fallback at eight top-level pages", () => {
  const blocks = Array.from({ length: 12 }, (_, index) =>
    block(`p${index}`, index, index + 1, `Page ${index + 1} text`),
  );
  const map = buildMindmap({ filename: "long.pdf", blocks });

  assert.equal(map.source, "pages");
  assert.equal(map.nodes.filter((item) => item.kind === "page").length, 8);
  assert.equal(map.truncated, true);
  assert.equal(map.truncatedSections, 4);
  assert.ok(map.nodes.some((item) => item.label === "第 8 页"));
  assert.ok(!map.nodes.some((item) => item.label === "第 9 页"));
});

test("S3 labels are truncated for display but keep the full text and block reference", () => {
  const long = "A".repeat(200);
  const map = buildMindmap({ title: "T", blocks: [block("long", 1, 1, long)] });
  const leaf = node(map, "block:long");

  assert.equal(leaf.truncatedLabel, true);
  assert.ok(leaf.label.endsWith("…"));
  assert.equal(Array.from(leaf.label).length, MINDMAP_LIMITS.labelChars + 1);
  assert.equal(leaf.fullText, long);
  assert.equal(leaf.ref.blockId, "long");
  assert.equal(leaf.ref.pageNo, 1);
});

test("S5 empty structure and whitespace-only blocks produce no invented root-only tree", () => {
  const blank = buildMindmap({
    title: "Only a title",
    headings: [],
    blocks: [block("blank", 1, 1, " \n\t ")],
  });
  assert.deepEqual(blank, {
    nodes: [],
    rootId: null,
    source: "empty",
    truncated: false,
    truncatedSections: 0,
    truncatedChildren: 0,
  });

  const noInput = buildMindmap({});
  assert.deepEqual(noInput.nodes, []);
  assert.equal(noInput.source, "empty");
});

test("S7 ordering is page then block sequence regardless of input order", () => {
  const map = buildMindmap({
    title: "Order",
    headings: [heading("h2", 20, 2, "Later"), heading("h1", 10, 1, "Earlier")],
    blocks: [
      block("c", 12, 1, "C"),
      block("a", 10.5, 1, "A"),
      block("b", 21, 2, "B"),
    ],
  });
  assert.deepEqual(
    childrenOf(map, "section:h1").map((item) => item.id),
    ["block:a", "block:c"],
  );
  assert.deepEqual(
    childrenOf(map, "section:h2").map((item) => item.id),
    ["block:b"],
  );
});

test("root uses the filename when the paper title is blank", () => {
  const map = buildMindmap({
    title: "   ",
    filename: "fallback.pdf",
    blocks: [block("one", 1, 1, "Body")],
  });
  assert.equal(node(map, "root").label, "fallback.pdf");
  assert.equal(node(map, "root").ref.pageNo, null);
});
