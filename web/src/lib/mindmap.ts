/**
 * Deterministic mind map builder for one PDF version (specs/reading-mindmap.md).
 *
 * Inputs are the paper title/filename, the Docling section headings and the parsed text blocks of
 * the version on screen. The output only re-groups real headings and block text; nothing here
 * calls the backend or a model. Framework-free so `node --test` can exercise it directly.
 */

export const MINDMAP_LIMITS = {
  /** Root plus top-level groups must fit, and a busy paper still needs a readable canvas. */
  maxTopLevel: 8,
  maxNodes: 40,
  maxDepth: 3,
  labelChars: 60,
} as const;

export type MindmapBlock = {
  id: string;
  seq: number;
  page_no: number;
  kind: string;
  text: string;
  bbox: [number, number, number, number] | null;
};

export type MindmapHeading = {
  id: string;
  seq: number;
  page_no: number;
  title: string | null;
  bbox: [number, number, number, number] | null;
};

export type MindmapRef = {
  blockId: string | null;
  pageNo: number | null;
  bbox: [number, number, number, number] | null;
};

export type MindmapNodeKind = "root" | "section" | "page" | "block";

export type MindmapNode = {
  id: string;
  kind: MindmapNodeKind;
  /** 1 = root, 2 = chapter/page, 3 = text block. Never deeper than maxDepth. */
  depth: number;
  parentId: string | null;
  label: string;
  fullText: string | null;
  ref: MindmapRef;
  truncatedLabel: boolean;
};

export type Mindmap = {
  nodes: MindmapNode[];
  rootId: string | null;
  source: "structure" | "pages" | "empty";
  truncated: boolean;
  truncatedSections: number;
  truncatedChildren: number;
};

export type MindmapInput = {
  title?: string | null;
  filename?: string | null;
  headings?: MindmapHeading[] | null;
  blocks?: MindmapBlock[] | null;
};

const SKIP_KINDS = new Set(["section_header", "table", "page_header", "page_footer"]);
const EMPTY_REF: MindmapRef = { blockId: null, pageNo: null, bbox: null };

/** One line, no control/zero-width characters, trimmed. Same display rule everywhere. */
function flatText(value: string | null | undefined): string {
  const kept = Array.from(value ?? "").filter((char) => {
    const code = char.codePointAt(0) ?? 0;
    return !(
      code <= 0x1f
      || code === 0x7f
      || (code >= 0x200b && code <= 0x200d)
      || code === 0xfeff
    );
  });
  return kept.join("").replace(/\s+/g, " ").trim();
}

/** Display label only; callers keep the full text in `fullText` and the node tooltip. */
function labelOf(text: string): { label: string; truncated: boolean } {
  const chars = Array.from(text);
  if (chars.length <= MINDMAP_LIMITS.labelChars) {
    return { label: text, truncated: false };
  }
  return {
    label: `${chars.slice(0, MINDMAP_LIMITS.labelChars).join("")}…`,
    truncated: true,
  };
}

function byPageThenSeq(
  left: { page_no: number; seq: number },
  right: { page_no: number; seq: number },
): number {
  return left.page_no - right.page_no || left.seq - right.seq;
}

type Group = { children: MindmapBlock[] };

/**
 * Fills the remaining node budget one child at a time, cycling through the kept groups. A long
 * chapter cannot consume the whole budget before later chapters get a node. Returns the number of
 * real children that did not fit.
 */
function appendChildren(
  nodes: MindmapNode[],
  groups: Group[],
  makeNode: (child: MindmapBlock, parentId: string) => MindmapNode,
  parents: string[],
): number {
  const cursor = groups.map(() => 0);
  let remaining = MINDMAP_LIMITS.maxNodes - nodes.length;
  let added = true;
  while (remaining > 0 && added) {
    added = false;
    for (let index = 0; index < groups.length && remaining > 0; index++) {
      const child = groups[index].children[cursor[index]];
      if (!child) continue;
      nodes.push(makeNode(child, parents[index]));
      cursor[index] += 1;
      remaining -= 1;
      added = true;
    }
  }
  return groups.reduce(
    (omitted, group, index) => omitted + group.children.length - cursor[index],
    0,
  );
}

function blockNode(block: MindmapBlock, parentId: string): MindmapNode {
  const fullText = flatText(block.text);
  const { label, truncated } = labelOf(fullText);
  return {
    id: `block:${block.id}`,
    kind: "block",
    depth: 3,
    parentId,
    label,
    fullText,
    ref: { blockId: block.id, pageNo: block.page_no, bbox: block.bbox },
    truncatedLabel: truncated,
  };
}

function sectionNode(heading: MindmapHeading, rootId: string): MindmapNode {
  const fullText = flatText(heading.title);
  const { label, truncated } = labelOf(fullText);
  return {
    id: `section:${heading.id}`,
    kind: "section",
    depth: 2,
    parentId: rootId,
    label,
    fullText,
    ref: { blockId: heading.id, pageNo: heading.page_no, bbox: heading.bbox },
    truncatedLabel: truncated,
  };
}

function pageNode(pageNo: number, rootId: string): MindmapNode {
  return {
    id: `page:${pageNo}`,
    kind: "page",
    depth: 2,
    parentId: rootId,
    label: `第 ${pageNo} 页`,
    fullText: null,
    ref: { blockId: null, pageNo, bbox: null },
    truncatedLabel: false,
  };
}

function rootNode(text: string): MindmapNode {
  return {
    id: "root",
    kind: "root",
    depth: 1,
    parentId: null,
    label: labelOf(text).label,
    fullText: text,
    ref: EMPTY_REF,
    truncatedLabel: labelOf(text).truncated,
  };
}

function emptyMindmap(): Mindmap {
  return {
    nodes: [],
    rootId: null,
    source: "empty",
    truncated: false,
    truncatedSections: 0,
    truncatedChildren: 0,
  };
}

/** Builds the tree from real headings/blocks. The same input in any array order is identical. */
export function buildMindmap(input: MindmapInput): Mindmap {
  const blocks = (input.blocks ?? [])
    .filter((block) => flatText(block.text) !== "")
    .sort(byPageThenSeq);
  const headings = (input.headings ?? [])
    .filter((heading) => flatText(heading.title) !== "")
    .sort(byPageThenSeq);

  if (blocks.length === 0 && headings.length === 0) {
    return emptyMindmap();
  }

  const rootText = flatText(input.title) || flatText(input.filename) || "未命名文献";
  const root = rootNode(rootText);
  const nodes: MindmapNode[] = [root];
  let truncatedSections = 0;
  let truncatedChildren = 0;

  if (headings.length > 0) {
    // Ranges use the full heading list in document order, even when some headings are later cut.
    const bySeq = [...headings].sort(
      (left, right) => left.seq - right.seq || byPageThenSeq(left, right),
    );
    const kept = headings.slice(0, MINDMAP_LIMITS.maxTopLevel);
    truncatedSections = headings.length - kept.length;
    const groups: Group[] = kept.map((heading) => {
      const next = bySeq.find((candidate) => candidate.seq > heading.seq);
      const children = blocks
        .filter(
          (block) =>
            !SKIP_KINDS.has(block.kind)
            && block.seq > heading.seq
            && (next === undefined || block.seq < next.seq),
        )
        .sort(byPageThenSeq);
      return { children };
    });

    for (const heading of kept) {
      nodes.push(sectionNode(heading, root.id));
    }
    truncatedChildren = appendChildren(
      nodes, groups, blockNode, kept.map((heading) => `section:${heading.id}`),
    );

    return {
      nodes,
      rootId: root.id,
      source: "structure",
      truncated: truncatedSections > 0 || truncatedChildren > 0,
      truncatedSections,
      truncatedChildren,
    };
  }

  const byPage = new Map<number, MindmapBlock[]>();
  for (const block of blocks) {
    byPage.set(block.page_no, [...(byPage.get(block.page_no) ?? []), block]);
  }
  const pages = [...byPage.entries()].sort(([left], [right]) => left - right);
  const kept = pages.slice(0, MINDMAP_LIMITS.maxTopLevel);
  truncatedSections = pages.length - kept.length;
  const groups: Group[] = kept.map(([, children]) => ({ children }));

  for (const [pageNo] of kept) {
    nodes.push(pageNode(pageNo, root.id));
  }
  truncatedChildren = appendChildren(
    nodes, groups, blockNode, kept.map(([pageNo]) => `page:${pageNo}`),
  );

  return {
    nodes,
    rootId: root.id,
    source: "pages",
    truncated: truncatedSections > 0 || truncatedChildren > 0,
    truncatedSections,
    truncatedChildren,
  };
}
