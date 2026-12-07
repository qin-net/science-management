"use client";

import { Fragment, type Node as ProseMirrorNode } from "@tiptap/pm/model";
import { NodeSelection } from "@tiptap/pm/state";
import {
  EditorContent,
  Node,
  NodeViewWrapper,
  ReactNodeViewRenderer,
  useEditor,
} from "@tiptap/react";
import type { Attributes, Editor, JSONContent, NodeViewProps } from "@tiptap/react";
import { StarterKit } from "@tiptap/starter-kit";
import { createContext, type ReactNode, useContext, useEffect, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { BlocksPage, Paper, PaperFigures, PapersPage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

type BlockType = "heading" | "paragraph" | "table" | "image" | "formula" | "citation" | "evidence";

type HeadingBlock = { id: string; type: "heading"; level: number; text: string };
type ParagraphBlock = { id: string; type: "paragraph"; text: string };
type TableBlock = { id: string; type: "table"; caption: string; rows: string[][] };
type ImageBlock = {
  id: string; type: "image"; source: "figure" | "artifact"; reference_id: string;
  caption: string; paper_id?: string; version_id?: string; run_id?: string;
};
type FormulaBlock = { id: string; type: "formula"; latex: string; caption: string };
type CitationBlock = { id: string; type: "citation"; key: string };
type EvidenceBlock = {
  id: string; type: "evidence"; paper_id: string; block_id: string; quote: string;
  version_id?: string; page_no?: number; content_hash?: string;
};
type RichBlock = HeadingBlock | ParagraphBlock | TableBlock | ImageBlock | FormulaBlock
  | CitationBlock | EvidenceBlock;
type RichDoc = { schema_version: 1; blocks: RichBlock[] };

type RichDocVersion = { manuscript_id: string; version_no: number; rich_doc: RichDoc | null };
type SavedManuscript = { version_no: number };
type RunSummary = {
  id: string;
  title: string;
  outcome: "pending" | "completed" | "failed";
  created_at: string;
};
type RunPage = { items: RunSummary[]; has_more: boolean };
type Artifact = { id: string; filename: string; size_bytes: number; sha256: string; created_at: string };

export type ManuscriptRichDocProps = {
  projectId: string; base: string; versionNo: number; canWrite: boolean;
  onSaved: () => Promise<void>;
};

const MAX_BLOCKS = 100;
const MAX_TABLE_ROWS = 20;
const MAX_TABLE_COLS = 10;
const BLOCK_LABELS: Record<BlockType, string> = {
  heading: "标题",
  paragraph: "段落",
  table: "表格",
  image: "图片",
  formula: "公式",
  citation: "引用",
  evidence: "证据",
};

/**
 * One Tiptap node per `rich_doc` block type. The node attributes are the block fields
 * (`type` is implied by the node) and the node views render the existing per-block forms.
 */
const NODE_NAMES: Record<BlockType, string> = {
  heading: "richHeading",
  paragraph: "richParagraph",
  table: "richTable",
  image: "richImage",
  formula: "richFormula",
  citation: "richCitation",
  evidence: "richEvidence",
};
const BLOCK_BY_NODE = Object.fromEntries(
  (Object.entries(NODE_NAMES) as [BlockType, string][]).map(([type, name]) => [name, type]),
) as Record<string, BlockType>;

const EMPTY_DOC: RichDoc = { schema_version: 1, blocks: [] };
const EMPTY_CONTENT: JSONContent = { type: "doc", content: [] };

function newId(): string {
  return `b${crypto.randomUUID().replace(/-/g, "").slice(0, 16)}`;
}

function emptyBlock(type: BlockType): RichBlock {
  const id = newId();
  switch (type) {
    case "heading": return { id, type, level: 2, text: "" };
    case "paragraph": return { id, type, text: "" };
    case "table": return { id, type, caption: "", rows: [["", ""], ["", ""]] };
    case "image": return { id, type, source: "artifact", reference_id: "", caption: "" };
    case "formula": return { id, type, latex: "", caption: "" };
    case "citation": return { id, type, key: "" };
    case "evidence": return { id, type, paper_id: "", block_id: "", quote: "" };
    default: return { id, type: "paragraph", text: "" };
  }
}

function complete(block: RichBlock): boolean {
  switch (block.type) {
    case "heading": return block.text.trim().length > 0;
    case "paragraph": return block.text.trim().length > 0;
    case "table": return block.rows.length > 0 && block.rows[0].length > 0;
    case "image": return block.reference_id.length > 0;
    case "formula": return block.latex.trim().length > 0;
    case "citation": return block.key.trim().length > 0;
    case "evidence":
      return block.paper_id.length > 0 && block.block_id.length > 0
        && block.quote.trim().length > 0;
    default: return false;
  }
}

function attrsFromBlock(block: RichBlock): Record<string, unknown> {
  const { type: _type, ...fields } = block;
  const attrs: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(fields)) {
    attrs[key] = value === undefined ? null : value;
  }
  return attrs;
}

function blockToNode(block: RichBlock): JSONContent {
  return { type: NODE_NAMES[block.type], attrs: attrsFromBlock(block) };
}

function nodeToBlock(node: JSONContent): RichBlock | null {
  const attrs = node.attrs ?? {};
  switch (node.type) {
    case "richHeading":
      return {
        id: String(attrs.id ?? ""), type: "heading",
        level: Number(attrs.level) || 2, text: String(attrs.text ?? ""),
      };
    case "richParagraph":
      return { id: String(attrs.id ?? ""), type: "paragraph", text: String(attrs.text ?? "") };
    case "richTable": {
      const rows = Array.isArray(attrs.rows)
        ? (attrs.rows as unknown[]).map((row) => (
          Array.isArray(row) ? row.map((cell) => String(cell ?? "")) : []
        ))
        : [];
      return {
        id: String(attrs.id ?? ""), type: "table",
        caption: String(attrs.caption ?? ""), rows,
      };
    }
    case "richImage": {
      const block: ImageBlock = {
        id: String(attrs.id ?? ""), type: "image",
        source: attrs.source === "figure" ? "figure" : "artifact",
        reference_id: String(attrs.reference_id ?? ""),
        caption: String(attrs.caption ?? ""),
      };
      if (typeof attrs.paper_id === "string" && attrs.paper_id) block.paper_id = attrs.paper_id;
      if (typeof attrs.version_id === "string" && attrs.version_id) block.version_id = attrs.version_id;
      if (typeof attrs.run_id === "string" && attrs.run_id) block.run_id = attrs.run_id;
      return block;
    }
    case "richFormula":
      return {
        id: String(attrs.id ?? ""), type: "formula",
        latex: String(attrs.latex ?? ""), caption: String(attrs.caption ?? ""),
      };
    case "richCitation":
      return { id: String(attrs.id ?? ""), type: "citation", key: String(attrs.key ?? "") };
    case "richEvidence": {
      const block: EvidenceBlock = {
        id: String(attrs.id ?? ""), type: "evidence",
        paper_id: String(attrs.paper_id ?? ""),
        block_id: String(attrs.block_id ?? ""),
        quote: String(attrs.quote ?? ""),
      };
      if (typeof attrs.version_id === "string" && attrs.version_id) block.version_id = attrs.version_id;
      if (typeof attrs.page_no === "number") block.page_no = attrs.page_no;
      if (typeof attrs.content_hash === "string" && attrs.content_hash) {
        block.content_hash = attrs.content_hash;
      }
      return block;
    }
    default:
      return null;
  }
}

function docToContent(doc: RichDoc): JSONContent {
  return { type: "doc", content: doc.blocks.map(blockToNode) };
}

function contentToDoc(content: JSONContent): RichDoc {
  const blocks: RichBlock[] = [];
  for (const node of content.content ?? []) {
    const block = nodeToBlock(node);
    if (block) blocks.push(block);
  }
  return { schema_version: 1, blocks };
}

function richNodeExtension(
  name: string,
  type: BlockType,
  defaults: Record<string, { default: unknown }>,
): Node {
  return Node.create({
    name,
    group: "block",
    atom: true,
    selectable: true,
    draggable: false,
    addAttributes() {
      return { id: { default: null }, ...defaults } as Attributes;
    },
    renderHTML({ node }) {
      return ["div", {
        "data-rich-block": type,
        "data-block-id": String(node.attrs.id ?? ""),
      }];
    },
    addNodeView() {
      return ReactNodeViewRenderer(RichBlockView, {
        // The node view is entirely made of form controls; leave their events to the DOM.
        stopEvent: ({ event }) => event.target instanceof Element
          && event.target.closest("[data-rich-node]") !== null,
      });
    },
  });
}

/** The only document shape the editor accepts: the seven `rich_doc` block nodes. */
const RichDocument = Node.create({
  name: "doc",
  topNode: true,
  content: "(richHeading | richParagraph | richTable | richImage | richFormula"
    + " | richCitation | richEvidence)*",
});

const richHeading = richNodeExtension("richHeading", "heading", {
  level: { default: 2 },
  text: { default: "" },
});
const richParagraph = richNodeExtension("richParagraph", "paragraph", {
  text: { default: "" },
});
const richTable = richNodeExtension("richTable", "table", {
  caption: { default: "" },
  rows: { default: [["", ""], ["", ""]] },
});
const richImage = richNodeExtension("richImage", "image", {
  source: { default: "artifact" },
  reference_id: { default: "" },
  caption: { default: "" },
  paper_id: { default: null },
  version_id: { default: null },
  run_id: { default: null },
});
const richFormula = richNodeExtension("richFormula", "formula", {
  latex: { default: "" },
  caption: { default: "" },
});
const richCitation = richNodeExtension("richCitation", "citation", {
  key: { default: "" },
});
const richEvidence = richNodeExtension("richEvidence", "evidence", {
  paper_id: { default: "" },
  block_id: { default: "" },
  quote: { default: "" },
  version_id: { default: null },
  page_no: { default: null },
  content_hash: { default: null },
});

const RICH_EXTENSIONS = [
  // Replace StarterKit's document with one that permits an empty block list, and stop
  // the trailing-node plugin from trying to append a paragraph outside our schema.
  StarterKit.configure({ document: false, trailingNode: false }),
  RichDocument,
  richHeading,
  richParagraph,
  richTable,
  richImage,
  richFormula,
  richCitation,
  richEvidence,
];

type RichEditorContextValue = {
  projectId: string;
  papers: Paper[];
  runs: RunSummary[];
  busy: boolean;
};

const RichEditorContext = createContext<RichEditorContextValue>({
  projectId: "",
  papers: [],
  runs: [],
  busy: false,
});

function blockIndexAt(doc: ProseMirrorNode, pos: number): number {
  let offset = 0;
  for (let index = 0; index < doc.childCount; index += 1) {
    if (offset === pos) return index;
    offset += doc.child(index).nodeSize;
  }
  return -1;
}

function moveBlock(editor: Editor, pos: number, delta: number) {
  const doc = editor.state.doc;
  const index = blockIndexAt(doc, pos);
  if (index < 0) return;
  const target = index + delta;
  if (target < 0 || target >= doc.childCount) return;
  const nodes = [...doc.content.content];
  const [moving] = nodes.splice(index, 1);
  nodes.splice(target, 0, moving);
  const targetPos = nodes.slice(0, target).reduce((total, node) => total + node.nodeSize, 0);
  const transaction = editor.state.tr.replaceWith(
    0,
    doc.content.size,
    Fragment.fromArray(nodes),
  );
  transaction.setSelection(NodeSelection.create(transaction.doc, targetPos));
  editor.view.dispatch(transaction);
}

function PapersForCitation({ block, papers, onChange, disabled }: {
  block: CitationBlock; papers: Paper[];
  onChange: (next: CitationBlock) => void; disabled: boolean;
}) {
  const keyed = papers.filter((paper) => paper.citation_key);
  return <fieldset className="stack" disabled={disabled}>
    <legend>引用文献</legend>
    {keyed.length === 0
      ? <p className="muted small">项目文献还没有可用的引用键，请先在文献页设置引用键。</p>
      : <>
        <label>引用键<select value={block.key} onChange={(event) => onChange({ ...block, key: event.target.value })}>
          <option value="">选择本项目引用键</option>
          {keyed.map((paper) => <option key={paper.id} value={paper.citation_key ?? ""}>
            {paper.citation_key} · {paper.title ?? "未命名文献"}
          </option>)}
        </select></label>
        <p className="muted small">引用键来自项目文献的导出元数据；服务端会拒绝其他项目的键。</p>
      </>}
  </fieldset>;
}

function FigurePicker({ projectId, block, papers, onChange, disabled }: {
  projectId: string; block: ImageBlock; papers: Paper[];
  onChange: (next: ImageBlock) => void; disabled: boolean;
}) {
  const parsed = papers.filter((paper) => paper.current_version?.current_parse_job_id);
  const figures = useResource(
    () => block.paper_id && block.version_id
      ? api<PaperFigures>(`/projects/${projectId}/papers/${block.paper_id}/versions/${block.version_id}/figures`)
      : Promise.resolve(null),
    `${block.id}:${block.paper_id ?? ""}:${block.version_id ?? ""}`,
  );
  const withImage = figures.data?.items.filter((item) => item.has_image) ?? [];
  return <fieldset className="stack" disabled={disabled}>
    <legend>文献图表</legend>
    {parsed.length === 0 && <p className="muted small">项目还没有已解析文献，无法选择文献图表。</p>}
    <label>文献<select value={block.paper_id ?? ""} onChange={(event) => {
      const paper = parsed.find((item) => item.id === event.target.value);
      onChange({ ...block, paper_id: paper?.id, version_id: paper?.current_version?.id, reference_id: "" });
    }}>
      <option value="">选择已解析文献</option>
      {parsed.map((paper) => <option key={paper.id} value={paper.id}>
        {paper.title ?? "未命名文献"}
      </option>)}
    </select></label>
    {figures.loading && <Loading label="正在加载图表…" />}
    {figures.error && <ErrorNotice error={figures.error} onRetry={figures.reload} />}
    {block.paper_id && figures.data && withImage.length === 0
      && <p className="muted small">该书目当前版本没有抽取到带图片的图表。</p>}
    <label>图表<select value={block.reference_id} disabled={!figures.data || withImage.length === 0}
      onChange={(event) => onChange({ ...block, reference_id: event.target.value })}>
      <option value="">选择图表</option>
      {withImage.map((item) => <option key={item.id} value={item.id}>
        {item.label || `图 ${item.page_no}`} · 第 {item.page_no} 页
      </option>)}
    </select></label>
  </fieldset>;
}

function ArtifactPicker({ projectId, block, runs, onChange, disabled }: {
  projectId: string; block: ImageBlock; runs: RunSummary[];
  onChange: (next: ImageBlock) => void; disabled: boolean;
}) {
  const artifacts = useResource(
    () => block.run_id
      ? api<Artifact[]>(`/projects/${projectId}/experiment-runs/${block.run_id}/artifacts`)
      : Promise.resolve(null),
    `${block.id}:${block.run_id ?? ""}`,
  );
  return <fieldset className="stack" disabled={disabled}>
    <legend>实验附件</legend>
    {runs.length === 0 && <p className="muted small">项目还没有实验运行，无法选择实验附件。</p>}
    <label>实验运行<select value={block.run_id ?? ""} onChange={(event) => {
      onChange({ ...block, run_id: event.target.value, reference_id: "" });
    }}>
      <option value="">选择实验运行</option>
      {runs.map((run) => <option key={run.id} value={run.id}>{run.title}</option>)}
    </select></label>
    {artifacts.loading && <Loading label="正在加载附件…" />}
    {artifacts.error && <ErrorNotice error={artifacts.error} onRetry={artifacts.reload} />}
    {block.run_id && artifacts.data && artifacts.data.length === 0
      && <p className="muted small">该次实验没有附件。</p>}
    <label>实验附件<select value={block.reference_id}
      disabled={!artifacts.data || artifacts.data.length === 0}
      onChange={(event) => onChange({ ...block, reference_id: event.target.value })}>
      <option value="">选择附件</option>
      {(artifacts.data ?? []).map((item) => <option key={item.id} value={item.id}>{item.filename}</option>)}
    </select></label>
  </fieldset>;
}

function EvidenceFields({ projectId, block, papers, onChange, disabled }: {
  projectId: string; block: EvidenceBlock; papers: Paper[];
  onChange: (next: EvidenceBlock) => void; disabled: boolean;
}) {
  const parsed = papers.filter((paper) => paper.current_version?.current_parse_job_id);
  const paper = parsed.find((item) => item.id === block.paper_id);
  const [page, setPage] = useState(block.page_no ?? 1);
  useEffect(() => { setPage(block.page_no ?? 1); }, [block.id, block.page_no]);
  const blocks = useResource(
    () => block.paper_id && paper?.current_version
      ? api<BlocksPage>(`/projects/${projectId}/papers/${block.paper_id}/versions/${paper.current_version.id}/blocks?page=${page}&offset=0&limit=100`)
      : Promise.resolve(null),
    `${block.id}:${block.paper_id ?? ""}:${paper?.current_version?.id ?? ""}:${page}`,
  );
  const selected = blocks.data?.items.find((item) => item.id === block.block_id);
  return <fieldset className="stack" disabled={disabled}>
    <legend>原文证据</legend>
    {parsed.length === 0 && <p className="muted small">项目还没有已解析文献，无法选择原文证据。</p>}
    <label>证据文献<select value={block.paper_id} onChange={(event) => {
      setPage(1);
      onChange({
        ...block, paper_id: event.target.value, block_id: "", quote: "",
        version_id: undefined, page_no: undefined, content_hash: undefined,
      });
    }}>
      <option value="">选择已解析文献</option>
      {parsed.map((paper) => <option key={paper.id} value={paper.id}>
        {paper.title ?? "未命名文献"}
      </option>)}
    </select></label>
    {block.paper_id && paper && <label>证据页码<input type="number" min={1}
      max={paper.current_version?.page_count ?? undefined} value={page || ""}
      onChange={(event) => {
        const value = event.target.valueAsNumber;
        setPage(Number.isFinite(value) && value >= 1 ? value : 1);
      }} /></label>}
    {blocks.loading && <Loading label="正在加载原文片段…" />}
    {blocks.error && <ErrorNotice error={blocks.error} onRetry={blocks.reload} />}
    <label>证据原文片段<select value={block.block_id} disabled={!blocks.data}
      onChange={(event) => {
        const picked = blocks.data?.items.find((item) => item.id === event.target.value);
        onChange({
          ...block, block_id: event.target.value,
          quote: picked ? picked.text.slice(0, 1000) : "",
          page_no: page, version_id: paper?.current_version?.id,
        });
      }}>
      <option value="">选择原文片段</option>
      {(blocks.data?.items ?? []).map((item) => <option key={item.id} value={item.id}>
        {item.text.slice(0, 120)}
      </option>)}
    </select></label>
    <label>证据原文<textarea value={block.quote} maxLength={1000}
      onChange={(event) => onChange({ ...block, quote: event.target.value, page_no: page })} />
    </label>
    {selected && block.quote && !selected.text.includes(block.quote)
      && <p className="notice error" role="status">
        引文还不是所选片段中的逐字连续文本；服务端会拒绝。
      </p>}
    <p className="muted small">证据引文必须是所选原文片段中的逐字连续子串。</p>
  </fieldset>;
}

function Preview({ doc, projectId }: { doc: RichDoc; projectId: string }) {
  if (doc.blocks.length === 0) {
    return <p className="muted" data-testid="rich-preview-empty">预览为空，请添加块。</p>;
  }
  return <div className="stack" data-testid="rich-preview">
    {doc.blocks.map((block, index) => {
      let content: ReactNode = null;
      switch (block.type) {
        case "heading": {
          const Tag = block.level <= 1 ? "h3" : block.level === 2 ? "h4" : "h5";
          content = <Tag>{block.text}</Tag>;
          break;
        }
        case "paragraph":
          content = <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{block.text}</p>;
          break;
        case "table":
          content = <div>
            {block.caption && <p className="muted small">{block.caption}</p>}
            <table><tbody>{block.rows.map((row, rowIndex) => <tr key={rowIndex}>
              {row.map((cell, cellIndex) => <td key={cellIndex}>{cell}</td>)}
            </tr>)}</tbody></table>
          </div>;
          break;
        case "image":
          content = <figure>
            {block.source === "figure" && block.paper_id && block.version_id
              ? <img style={{ maxWidth: "100%" }} alt={block.caption || "稿件文献图表"}
                src={`/api/v1/projects/${projectId}/papers/${block.paper_id}/versions/${block.version_id}/figures/${block.reference_id}/image`} />
              : <div className="notice" role="note">实验附件 · {block.reference_id.slice(0, 8)}</div>}
            <figcaption>{block.caption || "未填写图注"}</figcaption>
          </figure>;
          break;
        case "formula":
          content = <div>
            {block.caption && <p className="muted small">{block.caption}</p>}
            <code>{block.latex}</code>
            <p className="muted small">公式仅以 LaTeX 文本预览，不执行、不渲染。</p>
          </div>;
          break;
        case "citation":
          content = <p>引用：<code>[{block.key}]</code></p>;
          break;
        case "evidence":
          content = <blockquote>
            <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{block.quote}</p>
            <footer className="muted small">
              第 {block.page_no ?? "?"} 页 · 原文块 {block.block_id.slice(0, 8)}
            </footer>
          </blockquote>;
          break;
      }
      return <section key={block.id} data-testid="rich-preview-block"
        data-block-type={block.type} aria-label={`预览第 ${index + 1} 个块：${BLOCK_LABELS[block.type]}`}>
        {content}
      </section>;
    })}
  </div>;
}

function RichBlockView({ editor, node, getPos, updateAttributes, deleteNode }: NodeViewProps) {
  const type = BLOCK_BY_NODE[node.type.name];
  const { projectId, papers, runs, busy } = useContext(RichEditorContext);
  if (!type) return null;
  const block = nodeToBlock({ type: node.type.name, attrs: node.attrs });
  if (!block) return null;

  const pos = getPos();
  const total = editor.state.doc.childCount;
  const index = typeof pos === "number" ? blockIndexAt(editor.state.doc, pos) + 1 : 0;
  const update = (next: RichBlock) => updateAttributes(attrsFromBlock(next));

  return <NodeViewWrapper as="article" className="stack" contentEditable={false}
    data-rich-node={type} data-testid="rich-block" data-block-type={type}
    aria-label={`第 ${index} 个块：${BLOCK_LABELS[type]}`}>
    <header className="row">
      <strong>{index}. {BLOCK_LABELS[type]}</strong>
      <button type="button" aria-label={`上移第 ${index} 个块`}
        disabled={busy || typeof pos !== "number" || index <= 1}
        onClick={() => { if (typeof pos === "number") moveBlock(editor, pos, -1); }}>上移</button>
      <button type="button" aria-label={`下移第 ${index} 个块`}
        disabled={busy || typeof pos !== "number" || index >= total}
        onClick={() => { if (typeof pos === "number") moveBlock(editor, pos, 1); }}>下移</button>
      <button type="button" aria-label={`移除第 ${index} 个块`} disabled={busy}
        onClick={() => deleteNode()}>移除</button>
    </header>

    {block.type === "heading" && <fieldset className="stack" disabled={busy}>
      <legend>标题</legend>
      <label>标题级别<select value={block.level}
        onChange={(event) => update({ ...block, level: Number(event.target.value) })}>
        {[1, 2, 3, 4, 5, 6].map((level) => <option key={level} value={level}>{level} 级</option>)}
      </select></label>
      <label>标题文字<input maxLength={300} value={block.text}
        onChange={(event) => update({ ...block, text: event.target.value })} /></label>
    </fieldset>}

    {block.type === "paragraph" && <fieldset className="stack" disabled={busy}>
      <legend>段落</legend>
      <label>段落文字<textarea maxLength={4000} value={block.text}
        onChange={(event) => update({ ...block, text: event.target.value })} /></label>
      <p className="muted small">{block.text.length} / 4000</p>
    </fieldset>}

    {block.type === "table" && <fieldset className="stack" disabled={busy}>
      <legend>表格</legend>
      <label>表格说明<input maxLength={500} value={block.caption}
        onChange={(event) => update({ ...block, caption: event.target.value })} /></label>
      <div className="row" role="group" aria-label="表格行列">
        <button type="button" disabled={busy || block.rows.length >= MAX_TABLE_ROWS}
          onClick={() => update({
            ...block, rows: [...block.rows, block.rows[0].map(() => "")],
          })}>增加行</button>
        <button type="button" disabled={busy || block.rows.length <= 1}
          onClick={() => update({ ...block, rows: block.rows.slice(0, -1) })}>
          删除行
        </button>
        <button type="button" disabled={busy || block.rows[0].length >= MAX_TABLE_COLS}
          onClick={() => update({
            ...block, rows: block.rows.map((row) => [...row, ""]),
          })}>增加列</button>
        <button type="button" disabled={busy || block.rows[0].length <= 1}
          onClick={() => update({
            ...block, rows: block.rows.map((row) => row.slice(0, -1)),
          })}>删除列</button>
      </div>
      <table>
        <tbody>{block.rows.map((row, rowIndex) => <tr key={rowIndex}>
          {row.map((cell, cellIndex) => <td key={cellIndex}>
            <input aria-label={`表格第 ${rowIndex + 1} 行第 ${cellIndex + 1} 列`}
              maxLength={300} value={cell}
              onChange={(event) => {
                const rows = block.rows.map((current, r) => r === rowIndex
                  ? current.map((value, c) => (c === cellIndex ? event.target.value : value))
                  : current);
                update({ ...block, rows });
              }} />
          </td>)}
        </tr>)}</tbody>
      </table>
      <p className="muted small">单元格是纯文本，不执行公式；最多 {MAX_TABLE_ROWS} 行 × {MAX_TABLE_COLS} 列。</p>
    </fieldset>}

    {block.type === "image" && <fieldset className="stack" disabled={busy}>
      <legend>图片</legend>
      <label>图片来源<select value={block.source} onChange={(event) => {
        const source = event.target.value as "figure" | "artifact";
        update({
          ...block, source, reference_id: "", paper_id: undefined, version_id: undefined,
          run_id: undefined,
        });
      }}>
        <option value="figure">文献图表</option>
        <option value="artifact">实验附件</option>
      </select></label>
      {block.source === "figure"
        ? <FigurePicker projectId={projectId} block={block} papers={papers}
          onChange={update} disabled={busy} />
        : <ArtifactPicker projectId={projectId} block={block} runs={runs}
          onChange={update} disabled={busy} />}
      <label>图片说明<input maxLength={500} value={block.caption}
        onChange={(event) => update({ ...block, caption: event.target.value })} /></label>
    </fieldset>}

    {block.type === "formula" && <fieldset className="stack" disabled={busy}>
      <legend>公式</legend>
      <label>公式 LaTeX<textarea maxLength={2000} value={block.latex}
        onChange={(event) => update({ ...block, latex: event.target.value })} />
      </label>
      <label>公式说明<input maxLength={500} value={block.caption}
        onChange={(event) => update({ ...block, caption: event.target.value })} /></label>
      <div><strong>文本预览</strong><pre style={{ whiteSpace: "pre-wrap" }}>{block.latex || "（空）"}</pre></div>
      <p className="muted small">公式只保存 LaTeX 文本，不编译、不渲染。</p>
    </fieldset>}

    {block.type === "citation" && <PapersForCitation block={block}
      papers={papers} disabled={busy} onChange={update} />}

    {block.type === "evidence" && <EvidenceFields projectId={projectId} block={block}
      papers={papers} disabled={busy} onChange={update} />}
  </NodeViewWrapper>;
}

export function ManuscriptRichDocEditor({ projectId, base, versionNo, canWrite, onSaved }: ManuscriptRichDocProps) {
  const [doc, setDoc] = useState<RichDoc>(EMPTY_DOC);
  const [loaded, setLoaded] = useState(false);
  const [preview, setPreview] = useState(false);
  const [addType, setAddType] = useState<BlockType>("paragraph");
  const [baseVersion, setBaseVersion] = useState(versionNo);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const resource = useResource(
    () => api<RichDocVersion>(`${base}/versions/${versionNo}/rich-doc`),
    `${base}:${versionNo}:rich-doc`,
  );
  const papers = useResource(
    () => api<PapersPage>(`/projects/${projectId}/papers?limit=200`),
    `${projectId}:rich-papers`,
  );
  const runs = useResource(
    () => api<RunPage>(`/projects/${projectId}/experiment-runs?limit=50`),
    `${projectId}:rich-runs`,
  );

  const editor = useEditor({
    extensions: RICH_EXTENSIONS,
    content: EMPTY_CONTENT,
    editable: canWrite,
    // The component is loaded with `ssr: false`, but keeping this explicit makes the
    // editor lifecycle deterministic during the first client render.
    immediatelyRender: false,
    onUpdate: ({ editor: current }) => {
      setDoc(contentToDoc(current.getJSON()));
      setNotice(null);
    },
  }, []);

  useEffect(() => { setBaseVersion(versionNo); }, [versionNo]);

  useEffect(() => {
    if (!editor) return;
    editor.setEditable(canWrite && !busy);
  }, [editor, canWrite, busy]);

  useEffect(() => {
    if (!editor || !resource.data) return;
    const next = resource.data.rich_doc ?? EMPTY_DOC;
    editor.commands.setContent(docToContent(next), { emitUpdate: false });
    setDoc(next);
    setLoaded(true);
  }, [editor, resource.data]);

  async function save() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const currentDoc = editor ? contentToDoc(editor.getJSON()) : doc;
      const saved = await sendJson<SavedManuscript>(`${base}/versions/${baseVersion}/rich-doc`, "PUT", {
        expected_version: baseVersion,
        rich_doc: currentDoc,
      });
      setBaseVersion(saved.version_no);
      setNotice(`富文本已保存为第 ${saved.version_no} 版。`);
      await onSaved();
    } catch (failure) {
      setError(failure instanceof ApiFailure ? failure : new ApiFailure(0, "unknown", "保存失败"));
    } finally {
      setBusy(false);
    }
  }

  function addBlock() {
    if (!editor || doc.blocks.length >= MAX_BLOCKS) return;
    const block = emptyBlock(addType);
    editor.chain()
      .insertContentAt(editor.state.doc.content.size, blockToNode(block))
      .run();
  }

  const paperItems = papers.data?.items ?? [];
  const runItems = runs.data?.items ?? [];
  const completeDoc = doc.blocks.every(complete);
  const showingPreview = preview || !canWrite;

  return <section className="stack" aria-label="富文本稿件" data-testid="rich-doc-panel">
    <div className="row">
      <h4>富文本稿件</h4>
      {canWrite && <div className="row" role="group" aria-label="富文本视图模式">
        <button type="button" aria-pressed={!preview} onClick={() => setPreview(false)}>编辑模式</button>
        <button type="button" aria-pressed={preview} onClick={() => setPreview(true)}>预览模式</button>
      </div>}
      {!canWrite && <span className="muted small">只读预览</span>}
    </div>
    <p className="muted small">
      当前版本：第 {versionNo} 版。富文本由 Tiptap 编辑并保存为结构化块；保存会创建新的不可变稿件版本，
      不会出现在 DOCX/PDF/TEX 导出中，也不承诺 Word 精确排版。
    </p>
    {resource.loading && <Loading label="正在加载富文本…" />}
    {resource.error && <ErrorNotice error={resource.error} onRetry={resource.reload} />}
    {loaded && showingPreview && <Preview doc={doc} projectId={projectId} />}
    {loaded && !showingPreview && <div className="stack">
      {doc.blocks.length === 0 && <p className="muted" data-testid="rich-doc-empty">
        还没有富文本内容。选择块类型后点击“添加块”。
      </p>}
      <fieldset className="stack" disabled={busy || doc.blocks.length >= MAX_BLOCKS}>
        <legend>添加块</legend>
        <div className="row">
          <label>块类型<select value={addType} onChange={(event) => setAddType(event.target.value as BlockType)}>
            {(Object.keys(BLOCK_LABELS) as BlockType[]).map((type) => <option key={type} value={type}>
              {BLOCK_LABELS[type]}
            </option>)}
          </select></label>
          <button type="button" disabled={busy || !editor || doc.blocks.length >= MAX_BLOCKS}
            onClick={addBlock}>添加块</button>
        </div>
        {doc.blocks.length >= MAX_BLOCKS && <p className="muted small">已达 {MAX_BLOCKS} 个块上限。</p>}
      </fieldset>

      {editor
        ? <RichEditorContext.Provider value={{ projectId, papers: paperItems, runs: runItems, busy }}>
          <EditorContent editor={editor} className="rich-doc-editor" data-testid="rich-doc-editor" />
        </RichEditorContext.Provider>
        : <Loading label="正在加载富文本编辑器…" />}

      {papers.error && <ErrorNotice error={papers.error} onRetry={papers.reload} />}
      {runs.error && <ErrorNotice error={runs.error} onRetry={runs.reload} />}
      {error && <ErrorNotice error={error} />}
      {notice && <p className="muted" role="status" data-testid="rich-doc-saved">{notice}</p>}
      <div className="row">
        <button type="button" disabled={busy || !completeDoc} onClick={() => void save()}
          data-testid="rich-doc-save">
          {busy ? "正在保存…" : "保存富文本新版本"}
        </button>
        {!completeDoc && <span className="muted small">请补全每个块的必填内容后再保存。</span>}
        <button type="button" disabled={busy} onClick={() => void resource.reload()}>重新加载</button>
      </div>
    </div>}
  </section>;
}
