"use client";

import { useParams, useSearchParams } from "next/navigation";
import { type ChangeEvent, type FormEvent, useEffect, useMemo, useState } from "react";

import { AskPanel } from "@/components/AskPanel";
import { BilingualView } from "@/components/BilingualView";
import { CitationNetworkPanel } from "@/components/CitationNetworkPanel";
import { FiguresPanel } from "@/components/FiguresPanel";
import { LimitationsPanel } from "@/components/LimitationsPanel";
import { MindmapPanel } from "@/components/MindmapPanel";
import { Notes } from "@/components/Notes";
import { PaperCodePanel } from "@/components/PaperCodePanel";
import { PaperReadingMark } from "@/components/PaperReadingMark";
import { PaperStructurePanel } from "@/components/PaperStructurePanel";
import { PdfOutline, type ReaderOutline } from "@/components/PdfOutline";
import { rangeBounds } from "@/components/PdfSelection";
import { PdfView } from "@/components/PdfView";
import { ReferencePanel } from "@/components/ReferencePanel";
import { MethodAnimationPanel } from "@/components/MethodAnimationPanel";
import { MotivationPanel } from "@/components/MotivationPanel";
import { ExperimentDataPanel } from "@/components/ExperimentDataPanel";
import { ExperimentDesignPanel } from "@/components/ExperimentDesignPanel";
import { FormulaPanel } from "@/components/FormulaPanel";
import { RelatedResearchPanel } from "@/components/RelatedResearchPanel";
import { ReproducibilityPanel } from "@/components/ReproducibilityPanel";
import { SpeechControls } from "@/components/SpeechControls";
import { SummaryPanel } from "@/components/SummaryPanel";
import { type TranslationLanguage, TranslationPanel } from "@/components/TranslationPanel";
import {
  ErrorNotice,
  formatBytes,
  formatTime,
  Header,
  isActive,
  JobBadge,
  JobError,
  Loading,
} from "@/components/ui";
import { codePointRange, markedText } from "@/lib/annotationRange";
import { api, ApiFailure, sendJson, uploadPdf } from "@/lib/api";
import type {
  Block,
  BlocksPage,
  Note,
  NotesPage,
  Paper,
  Project,
  SelectionGeometry,
  Translation,
  TranslationsResult,
  Version,
  Workspace,
} from "@/lib/types";
import { type Resource, useResource } from "@/lib/useResource";
import { useSpeech } from "@/lib/useSpeech";

const BLOCK_PAGE_SIZE = 2000;
const OPENALEX_WORK_URL = /^https?:\/\/openalex\.org\/(W[1-9][0-9]*)\/?$/;

/** The related-research endpoint needs a public DOI or OpenAlex ID in the paper metadata. */
function hasPublicRelatedId(paper: Paper): boolean {
  const links = paper.source_links;
  return Boolean(
    paper.doi
    || links?.openalex_id
    || OPENALEX_WORK_URL.test(links?.landing_url ?? ""),
  );
}

async function loadAllBlocks(base: string): Promise<BlocksPage> {
  const first = await api<BlocksPage>(`${base}/blocks?limit=${BLOCK_PAGE_SIZE}`);
  const items = [...first.items];
  while (items.length < first.total) {
    const next = await api<BlocksPage>(
      `${base}/blocks?limit=${BLOCK_PAGE_SIZE}&offset=${items.length}`,
    );
    if (next.items.length === 0) {
      break;
    }
    items.push(...next.items);
  }
  return { ...first, items };
}

export type BlockSelection = { block: Block; start: number; end: number };

/** Where a DOM selection boundary sits in the text, including between marked spans. */
function offsetOf(element: Element, node: Node, offset: number): number | null {
  if (!element.contains(node)) return null;
  const prefix = document.createRange();
  prefix.selectNodeContents(element);
  prefix.setEnd(node, offset);
  return prefix.toString().length;
}

function selectionBetween(
  blocks: Block[], firstId: string, start: number, lastId: string, end: number,
): BlockSelection[] | null {
  const first = blocks.findIndex((block) => block.id === firstId);
  const last = blocks.findIndex((block) => block.id === lastId);
  if (first < 0 || last < first || last - first >= 16) return null;
  const parts: BlockSelection[] = [];
  let total = 0;
  for (let index = first; index <= last; index++) {
    const block = blocks[index];
    const chars = Array.from(block.text);
    const from = index === first ? start : 0;
    const to = index === last ? end : chars.length;
    if (from < 0 || from >= to || to > chars.length) return null;
    if (first !== last) {
      total += chars.length;
      if (total > 20_000 || block.seq !== blocks[first].seq + index - first
        || !chars.slice(from, to).join("").trim()) return null;
    }
    parts.push({ block, start: from, end: to });
  }
  return parts;
}

function textSelection(container: Element, blocks: Block[]): BlockSelection[] | null {
  const selection = window.getSelection();
  if (!selection || selection.rangeCount !== 1 || selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  function blockElement(node: Node) {
    return (node instanceof Element ? node : node.parentElement)?.closest<HTMLElement>("[data-block-id]");
  }
  const startElement = blockElement(range.startContainer);
  const endElement = blockElement(range.endContainer);
  if (!startElement || !endElement || !container.contains(startElement)
    || !container.contains(endElement)) return null;
  const first = blocks.find((block) => block.id === startElement.dataset.blockId);
  const last = blocks.find((block) => block.id === endElement.dataset.blockId);
  if (!first || !last) return null;
  const a = offsetOf(startElement, range.startContainer, range.startOffset);
  const b = offsetOf(endElement, range.endContainer, range.endOffset);
  if (a === null || b === null) return null;
  if (first.id === last.id) {
    const span = codePointRange(first.text, a, b);
    return span ? [{ block: first, start: span[0], end: span[1] }] : null;
  }
  const head = codePointRange(first.text, a, first.text.length);
  const tail = codePointRange(last.text, 0, b);
  return head && tail ? selectionBetween(blocks, first.id, head[0], last.id, tail[1]) : null;
}

function BlockList({
  blocks,
  selected,
  annotations,
  translations,
  versionId,
  page,
  onSelect,
  onRange,
}: {
  blocks: Block[];
  selected: Block | null;
  annotations: { blockId: string; start: number; end: number }[];
  translations: Map<string, Translation>;
  versionId: string;
  page: number;
  onSelect: (block: Block) => void;
  onRange: (selection: BlockSelection[] | null) => void;
}) {
  // A new version or PDF page is a new reading context: useSpeech cancels on the key change,
  // and unmounting the reader cancels through its effect cleanup.
  const speech = useSpeech(`${versionId}:${page}`);
  const pages = useMemo(() => {
    const grouped = new Map<number, Block[]>();
    for (const block of blocks) {
      grouped.set(block.page_no, [...(grouped.get(block.page_no) ?? []), block]);
    }
    return [...grouped.entries()];
  }, [blocks]);

  return (
    <div onMouseUp={(event) => onRange(textSelection(event.currentTarget, blocks))}>
      {blocks.length > 0 && <SpeechControls speech={speech} />}
      {pages.map(([page, items]) => (
        <div key={page}>
          <div className="block-page-label">第 {page} 页</div>
          {items.map((block) =>
            block.text ? (
              <div
                className="block-entry"
                data-testid="block-row"
                data-block-id={block.id}
                key={block.id}
              >
                <div
                  role="button"
                  tabIndex={0}
                  data-testid="block"
                  data-page={block.page_no}
                  data-located={block.bbox !== null}
                  data-block-id={block.id}
                  className={`block ${selected?.id === block.id ? "selected" : ""}`}
                  onClick={() => onSelect(block)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      onSelect(block);
                    }
                  }}
                >
                  {markedText(
                    block.text,
                    annotations.filter((item) => item.blockId === block.id),
                  ).map((part, index) =>
                    part.marked ? (
                      <mark key={index} data-testid="block-mark">
                        {part.text}
                      </mark>
                    ) : (
                      <span key={index}>{part.text}</span>
                    ),
                  )}
                </div>
                {speech.supported && (
                  <div className="block-tools">
                    <button
                      type="button"
                      className="block-speak"
                      data-testid="speak-block"
                      data-speaking={speech.blockId === block.id && speech.status !== "idle"}
                      aria-label={`朗读第 ${block.page_no} 页的文本块`}
                      onClick={() => speech.speak(block.id, block.text)}
                    >
                      {speech.blockId === block.id && speech.status === "speaking"
                        ? "朗读中"
                        : "朗读"}
                    </button>
                  </div>
                )}
                {/* Beside the block, never inside it: the block's text must stay exactly the
                    source text, so selection offsets match what the server checks. */}
                {translations.has(block.id) && (
                  <div className="block-translation" data-testid="block-translation">
                    <span className="block-translation-label">机器翻译</span>
                    {translations.get(block.id)?.text}
                    {translations.get(block.id)?.stale && (
                      <span className="muted small" data-testid="translation-stale">
                        {" "}
                        · 术语表已变，可重新翻译
                      </span>
                    )}
                  </div>
                )}
              </div>
            ) : (
              <p className="muted small" key={block.id} data-testid="block-empty-page">
                这一页没有可提取的文本（可能是扫描页）。
              </p>
            ),
          )}
        </div>
      ))}
    </div>
  );
}

function Blocks({
  blocks,
  translations,
  paper,
  version,
  page,
  selected,
  focusId,
  focusRange,
  notes,
  onSelect,
  onRange,
}: {
  blocks: Resource<BlocksPage>;
  translations: Map<string, Translation>;
  paper: Paper;
  version: Version;
  page: number;
  selected: Block | null;
  focusId: string | null;
  focusRange: [number, number] | null;
  notes: Note[];
  onSelect: (block: Block) => void;
  onRange: (selection: BlockSelection[] | null) => void;
}) {
  const job = version.id === paper.current_version?.id ? paper.parse_job : null;
  // Only located, ranged anchors of the version on screen can be drawn; everything else would
  // be a guess about where the text went.
  const annotations = notes.flatMap((note) => {
    const anchor = note.anchor;
    if (!anchor || anchor.status !== "located" || anchor.version_id !== version.id
      || anchor.parse_job_id !== version.current_parse_job_id) return [];
    return (anchor.segments ?? [anchor]).flatMap((part) =>
      part.block_id && part.range
        ? [{ blockId: part.block_id, start: part.range[0], end: part.range[1] }]
        : [],
    );
  });

  // A link from an answer (?block=) opens the reader with that block already picked. Waits for a
  // parsed list: the first render can still hold the empty one from before the version loaded.
  const [focused, setFocused] = useState<string | null>(null);
  useEffect(() => {
    if (!focusId || focused === focusId || !blocks.data?.parsed) {
      return;
    }
    const target = blocks.data.items.find((item) => item.id === focusId);
    setFocused(focusId);
    if (target) {
      onSelect(target);
      if (focusRange && focusRange[1] <= Array.from(target.text).length) {
        onRange([{ block: target, start: focusRange[0], end: focusRange[1] }]);
      }
    }
  }, [focusId, focusRange, focused, blocks.data, onSelect, onRange]);

  return (
    <>
      <h2>解析出的文本块{blocks.data?.parsed ? `（${blocks.data.total}）` : ""}</h2>
      {blocks.loading && <Loading />}
      {blocks.error && <ErrorNotice error={blocks.error} onRetry={blocks.reload} />}
      {blocks.data && !blocks.data.parsed && (
        <div className="empty" data-testid="blocks-unavailable">
          {isActive(job)
            ? "解析完成后，文本块会显示在这里。PDF 现在就可以阅读。"
            : "这个版本没有可用的文本块。"}
        </div>
      )}
      {blocks.data?.parsed && job?.result.warnings?.map((warning) => (
        <div className="notice warn small" key={warning}>
          {warning}
        </div>
      ))}
      {focusId && blocks.data?.parsed && !blocks.data.items.some((item) => item.id === focusId) && (
        <div className="notice warn" role="alert">这个版本的解析结果中找不到引用的原文块。</div>
      )}
      {selected && selected.bbox === null && (
        <div className="notice info small" data-testid="page-level-note">
          这个文本块只有页级定位，无法在页面上标出准确位置。
        </div>
      )}
      <BlockList
        blocks={blocks.data?.items ?? []}
        selected={selected}
        annotations={annotations}
        translations={translations}
        versionId={version.id}
        page={page}
        onSelect={onSelect}
        onRange={onRange}
      />
    </>
  );
}

function MetadataForm({
  paper,
  base,
  disabled,
  onSaved,
}: {
  paper: Paper;
  base: string;
  disabled: boolean;
  onSaved: () => Promise<void>;
}) {
  const [error, setError] = useState<ApiFailure | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const year = String(form.get("year") ?? "").trim();
    const key = String(form.get("citation_key") ?? "").trim();
    setError(null);
    try {
      await sendJson(base, "PATCH", {
        title: form.get("title"),
        authors: String(form.get("authors") ?? "").split(/[,，;；]/),
        year: year ? Number(year) : null,
        doi: form.get("doi"),
        arxiv_id: form.get("arxiv_id"),
        ...(key !== (paper.citation_key ?? "") ? {
          citation_key: key,
          expected_citation_key: paper.citation_key,
        } : {}),
      });
      await onSaved();
    } catch (failure) {
      setError(failure as ApiFailure);
    }
  }

  const source = (field: string) =>
    ({
      user: "手动填写",
      pdf_metadata: "来自 PDF 内嵌信息",
      arxiv: "来自 arXiv",
      openalex: "来自 OpenAlex",
      crossref: "来自 Crossref",
    })[paper.metadata_provenance[field]] ?? "未知";

  return (
    <form className="meta-table" onSubmit={submit} key={JSON.stringify(paper.metadata_provenance)}>
      <label>
        标题（{source("title")}）
        <input name="title" defaultValue={paper.title ?? ""} disabled={disabled} />
      </label>
      <label>
        作者，逗号分隔（{source("authors")}）
        <input name="authors" defaultValue={paper.authors.join(", ")} disabled={disabled} />
      </label>
      <label>
        年份
        <input name="year" type="number" defaultValue={paper.year ?? ""} disabled={disabled} />
      </label>
      <label>
        BibTeX 引用键
        <input name="citation_key" key={paper.citation_key ?? ""} defaultValue={paper.citation_key ?? ""}
          maxLength={96} pattern={"[a-zA-Z0-9][a-zA-Z0-9_\\-]{0,95}"} required={!!paper.citation_key}
          disabled={disabled} />
      </label>
      <label>
        DOI
        <input name="doi" defaultValue={paper.doi ?? ""} disabled={disabled} />
      </label>
      <label>
        arXiv ID
        <input name="arxiv_id" defaultValue={paper.arxiv_id ?? ""} disabled={disabled} />
      </label>
      {error && <ErrorNotice error={error} />}
      {!disabled && (
        <div>
          <button>保存信息</button>
        </div>
      )}
    </form>
  );
}

function Versions({
  base,
  paper,
  selected,
  disabled,
  onSelect,
  onUploaded,
  uploadLabel = "上传新版本",
}: {
  base: string;
  paper: Paper;
  selected: Version | null;
  disabled: boolean;
  onSelect: (version: Version) => void;
  onUploaded: () => Promise<void>;
  uploadLabel?: string;
}) {
  const versions = useResource(
    () => api<Version[]>(`${base}/versions`),
    paper.current_version?.id ?? "none",
  );
  const [error, setError] = useState<ApiFailure | null>(null);

  async function choose(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) {
      return;
    }
    setError(null);
    try {
      await uploadPdf(`${base}/versions`, file);
      await onUploaded();
    } catch (failure) {
      setError(failure as ApiFailure);
    }
  }

  return (
    <div className="stack">
      <h2>版本</h2>
      {versions.error && <ErrorNotice error={versions.error} onRetry={versions.reload} />}
      <ul className="list">
        {versions.data?.map((version) => (
          <li className="list-item small" key={version.id}>
            <button disabled={version.id === selected?.id} onClick={() => onSelect(version)}>
              v{version.version_no}
              {version.id === paper.current_version?.id ? "（当前）" : ""}
            </button>
            <span className="muted">
              {version.original_filename} · {formatBytes(version.size_bytes)}
            </span>
            <span className="muted">{formatTime(version.created_at)}</span>
            <span className="mono muted" title={version.sha256}>
              {version.sha256.slice(0, 16)}…
            </span>
          </li>
        ))}
      </ul>
      {error && <ErrorNotice error={error} />}
      {!disabled && (
        <label>
          {uploadLabel}
          <input type="file" accept="application/pdf" onChange={choose} />
        </label>
      )}
    </div>
  );
}

function externalLink(value: string | undefined): string | null {
  if (!value) {
    return null;
  }
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}

function NoPdfView({
  paper,
  base,
  projectId,
  projectName,
  readOnly,
  showRelated,
  onChanged,
}: {
  paper: Paper;
  base: string;
  projectId: string;
  projectName: string;
  readOnly: boolean;
  showRelated: boolean;
  onChanged: () => Promise<void>;
}) {
  const links = [
    ["开放获取链接", externalLink(paper.source_links?.open_access_url)],
    ["来源页面", externalLink(paper.source_links?.landing_url)],
  ] as const;
  return (
    <>
      <Header>
        <a href={`/projects/${projectId}`}>{projectName}</a>
      </Header>
      <main className="page" data-testid="no-pdf-page">
        <h1>{paper.title ?? "（标题未知）"}</h1>
        <div className="notice info">
          <strong>这篇文献还没有 PDF</strong>
          <span className="muted small">
            只导入了元数据，没有阅读器和文本块。上传 PDF 后会成为 v1 并开始解析。
          </span>
        </div>
        <div className="grid-2">
          <section className="panel">
            <h2>摘要</h2>
            {paper.abstract ? (
              <p data-testid="paper-abstract">{paper.abstract}</p>
            ) : (
              <p className="muted">摘要未知</p>
            )}
            <p className="muted small" data-testid="paper-venue">
              {paper.venue ?? "期刊/会议未知"}
            </p>
            <div className="row">
              {links.map(
                ([label, href]) =>
                  href && (
                    <a key={label} href={href} target="_blank" rel="noopener noreferrer">
                      {label}
                    </a>
                  ),
              )}
            </div>
          </section>
          <section className="panel">
            <h2>文献信息</h2>
            <MetadataForm paper={paper} base={base} disabled={readOnly} onSaved={onChanged} />
            <Versions
              base={base}
              paper={paper}
              selected={null}
              disabled={readOnly}
              onSelect={() => undefined}
              onUploaded={onChanged}
              uploadLabel="上传 PDF"
            />
          </section>
        </div>
        {!readOnly && <CitationNetworkPanel key={paper.doi ?? paper.arxiv_id ?? paper.id}
          base={base} hasPublicId={Boolean(paper.doi || paper.arxiv_id)} />}
        {showRelated && <RelatedResearchPanel
          key={`related-${paper.doi ?? paper.source_links?.openalex_id ?? paper.id}`}
          base={base} hasPublicId={hasPublicRelatedId(paper)} />}
        <section className="panel">
          <Notes projectId={projectId} paperId={paper.id} canWrite={!readOnly} />
        </section>
      </main>
    </>
  );
}

export default function ReaderPage() {
  const { id: projectId, paperId } = useParams<{ id: string; paperId: string }>();
  const query = useSearchParams();
  const focusId = query.get("block");
  const linkedVersionId = query.get("version");
  const start = Number(query.get("start"));
  const end = Number(query.get("end"));
  const focusRange: [number, number] | null =
    query.has("start") && Number.isSafeInteger(start) && Number.isSafeInteger(end)
    && start >= 0 && end > start ? [start, end] : null;
  return (
    <Reader key={JSON.stringify([projectId, paperId, linkedVersionId, focusId, focusRange])}
      projectId={projectId} paperId={paperId} linkedVersionId={linkedVersionId}
      focusId={focusId} focusRange={focusRange} />
  );
}

function Reader({ projectId, paperId, linkedVersionId, focusId, focusRange }: {
  projectId: string;
  paperId: string;
  linkedVersionId: string | null;
  focusId: string | null;
  focusRange: [number, number] | null;
}) {
  const base = `/projects/${projectId}/papers/${paperId}`;
  const paper = useResource(() => api<Paper>(base), base, (data) => isActive(data.parse_job));
  const project = useResource(() => api<Project>(`/projects/${projectId}`), projectId);
  const workspaces = useResource(() => api<Workspace[]>("/workspaces"), "workspaces");
  const [chosenVersion, setChosenVersion] = useState<Version | null>(null);
  const [page, setPage] = useState(1);
  const [bilingual, setBilingual] = useState(false);
  const [outline, setOutline] = useState<ReaderOutline | null>(null);
  const [selected, setSelected] = useState<Block | null>(null);
  const [range, setRange] = useState<BlockSelection[] | null>(null);
  const [geometry, setGeometry] = useState<SelectionGeometry | null>(null);
  const [actionError, setActionError] = useState<ApiFailure | null>(null);
  const [notesRefresh, setNotesRefresh] = useState(0);
  const versions = useResource(
    () => api<Version[]>(`${base}/versions`),
    `${base}:${paper.data?.current_version?.id ?? "none"}`,
  );
  const role = workspaces.data?.find((item) => item.id === project.data?.workspace_id)?.role;
  const readOnly = !role || role === "viewer" || project.data?.status !== "active";
  // The current version carries live job state; an older pick is only a read-only view.
  const current = paper.data?.current_version ?? null;
  const requestedId = chosenVersion?.id ?? linkedVersionId;
  const version = !requestedId || requestedId === current?.id
    ? current
    : chosenVersion ?? versions.data?.find((item) => item.id === requestedId);
  const job = paper.data?.parse_job ?? null;
  const pdfUrl = version ? `/api/v1${base}/versions/${version.id}/file` : "";
  const parseKey = `${version?.id}:${version?.current_parse_job_id}`;
  const notes = useResource(
    () => api<NotesPage>(`/projects/${projectId}/notes?paper_id=${paperId}&limit=200`),
    `${projectId}:${paperId}:${parseKey}:${notesRefresh}`,
  );
  const geometryUrl = (!readOnly || Boolean(focusRange)) && version?.current_parse_job_id
    ? `${base}/versions/${version.id}/selection-geometry?page=${page}` : null;
  useEffect(() => {
    if (!geometryUrl) return;
    let current = true;
    api<SelectionGeometry>(geometryUrl).then(
      (data) => { if (current) setGeometry(data); },
      () => { if (current) setGeometry(null); },
    );
    return () => { current = false; };
  }, [geometryUrl, parseKey]);

  const pageGeometry = geometryUrl && geometry && geometry.version_id === version?.id
    && geometry.parse_job_id === version.current_parse_job_id && geometry.page_no === page
    ? geometry.items : [];
  const annotationBoxes = (notes.data?.items ?? []).flatMap(({ id, anchor }) => {
    if (!anchor || anchor.status !== "located" || anchor.version_id !== version?.id
      || anchor.parse_job_id !== version?.current_parse_job_id) return [];
    return (anchor.segments ?? [anchor]).flatMap((part, index) =>
      part.page_no === page && part.range_bbox ? [{ id: `${id}:${index}`, box: part.range_bbox }] : [],
    );
  });
  const blocks = useResource(
    () =>
      version
        ? loadAllBlocks(`${base}/versions/${version.id}`)
        : Promise.resolve({ items: [], total: 0, offset: 0, limit: 0, parsed: false }),
    parseKey,
  );
  const pageHasText = (blocks.data?.items ?? []).some(
    (block) => block.page_no === page && block.text.trim() !== "",
  );
  const activeRange = range?.every(({ block }) => blocks.data?.items.some(({ id }) => id === block.id))
    ? range : null;
  const firstRange = activeRange?.[0];
  const lastRange = activeRange?.at(-1);
  const singleRange = activeRange?.length === 1 ? firstRange : undefined;
  const pendingBoxes = (activeRange ?? []).flatMap(({ block, start, end }) => {
    const line = pageGeometry.find(({ block_id }) => block_id === block.id);
    const box = line ? rangeBounds(line.boxes, start, end) : null;
    return box ? [{ id: block.id, box }] : [];
  });
  const [language, setLanguage] = useState<TranslationLanguage>("zh");
  const translations = useResource(
    () =>
      version
        ? api<TranslationsResult>(
            `${base}/versions/${version.id}/translations?language=${language}`,
          )
        : Promise.resolve(null),
    `${parseKey}:${language}`,
  );
  const translated = useMemo(
    () => new Map((translations.data?.items ?? []).map((item) => [item.block_id, item])),
    [translations.data],
  );

  function pick(block: Block) {
    setSelected(block);
    setPage(block.page_no);
  }

  function selectPdfRange(blockId: string, start: number, end: number, endBlockId: string) {
    const parts = selectionBetween(blocks.data?.items ?? [], blockId, start, endBlockId, end);
    if (!parts || parts.some(({ block }) => block.page_no !== page)) return;
    window.getSelection()?.removeAllRanges();
    setSelected(parts[0].block);
    setRange(parts);
  }

  function jumpTo(note: Note, versions: Version[] | null) {
    const anchor = note.anchor;
    if (!anchor) return;
    const target = version?.id === anchor.version_id
      ? version : versions?.find((item) => item.id === anchor.version_id);
    if (!target) return;
    if (target.id !== version?.id) switchVersion(target);
    const located = anchor.status === "located" && anchor.parse_job_id === target.current_parse_job_id;
    setRange(null);
    setPage(anchor.page_no);
    setSelected(located && anchor.block_id ? {
      id: anchor.block_id,
      seq: 0,
      page_no: anchor.page_no,
      kind: "text_line",
      text: anchor.text,
      bbox: anchor.range_bbox ?? (anchor.segments ? null : anchor.bbox),
      granularity: anchor.granularity,
      content_hash: "",
    } : null);
  }

  function switchVersion(next: Version) {
    setChosenVersion(next);
    setOutline(null);
    setRange(null);
    setSelected(null);
    setPage(1);
  }

  async function run(action: () => Promise<unknown>) {
    setActionError(null);
    try {
      await action();
      await paper.reload();
    } catch (failure) {
      setActionError(failure as ApiFailure);
    }
  }

  if (paper.error) {
    return (
      <>
        <Header />
        <main className="page">
          {paper.error.status === 404 ? (
            <div className="empty" data-testid="not-found">
              文献不存在，或你无权访问。
            </div>
          ) : (
            <ErrorNotice error={paper.error} onRetry={paper.reload} />
          )}
        </main>
      </>
    );
  }

  if (paper.data && linkedVersionId && !version && (versions.data || versions.error)) {
    return (
      <>
        <Header><a href={base}>返回文献</a></Header>
        <main className="page">
          {versions.error
            ? <ErrorNotice error={versions.error} onRetry={versions.reload} />
            : <div className="empty" role="alert">找不到出处记录中的 PDF 版本。</div>}
        </main>
      </>
    );
  }

  if (paper.data && !paper.data.current_version && !linkedVersionId && !paper.loading) {
    return (
      <NoPdfView
        paper={paper.data}
        base={base}
        projectId={projectId}
        projectName={project.data?.name ?? "返回项目"}
        readOnly={readOnly}
        showRelated={Boolean(role)}
        onChanged={async () => {
          setChosenVersion(null);
          await paper.reload();
        }}
      />
    );
  }

  return (
    <>
      <Header>
        <a href={`/projects/${projectId}`}>{project.data?.name ?? "返回项目"}</a>
      </Header>
      {paper.loading || !paper.data || !version ? (
        <main className="page">
          <Loading />
        </main>
      ) : (
        <div className="reader">
          <aside className="reader-pane left">
            <div className="row" data-testid="reader-mode">
              <button
                type="button"
                aria-pressed={!bilingual}
                onClick={() => setBilingual(false)}
              >
                PDF 阅读
              </button>
              <button
                type="button"
                data-testid="bilingual-toggle"
                aria-pressed={bilingual}
                onClick={() => setBilingual(true)}
              >
                全文双语
              </button>
            </div>
            <PaperReadingMark
              key={version.id}
              base={`${base}/versions/${version.id}`}
              canMark={Boolean(role) && project.data?.status === "active" && version.id === current?.id}
            />
            {outline && outline.url === pdfUrl && (
              <PdfOutline key={pdfUrl} outline={outline} onPage={(target) => {
                setSelected(null);
                setRange(null);
                setPage(target);
              }} />
            )}
            <PaperStructurePanel
              key={parseKey}
              base={`${base}/versions/${version.id}`}
              version={version}
              onLocate={(item) => {
                setRange(null);
                pick(blocks.data?.items.find((block) => block.id === item.id) ?? {
                  id: item.id,
                  seq: item.seq,
                  page_no: item.page_no,
                  kind: item.kind,
                  text: item.title ?? "",
                  bbox: item.bbox,
                  granularity: item.bbox ? "block" : "page",
                  content_hash: "",
                });
              }}
              onParse={!readOnly && version.id === current?.id && !isActive(job)
                ? (parser) => void run(() =>
                    sendJson(`${base}/versions/${version.id}/parse?parser=${parser}`, "POST"),
                  )
                : undefined}
              offerPdfium={job?.parser === "docling" && job.status === "failed"}
            />
            <Blocks
              blocks={blocks}
              translations={translated}
              paper={paper.data}
              version={version}
              page={page}
              selected={selected}
              focusId={chosenVersion ? null : focusId}
              focusRange={focusRange}
              notes={notes.data?.items ?? []}
              onSelect={pick}
              onRange={setRange}
            />
          </aside>
          <main className="reader-pane center">
            {bilingual ? (
              <BilingualView
                key={`bilingual-${version.id}:${version.current_parse_job_id}:${language}`}
                base={`${base}/versions/${version.id}`}
                language={language}
                canTranslate={role === "member" || role === "admin" || role === "owner"}
                onLanguage={setLanguage}
              />
            ) : (
              <PdfView
                key={version.id}
                url={pdfUrl}
                onOutline={setOutline}
                page={page}
                highlight={selected}
                annotationBoxes={annotationBoxes}
                pendingBoxes={pendingBoxes}
                geometry={blocks.data?.parsed ? pageGeometry : []}
                projectId={projectId}
                paperId={paperId}
                pageHasText={pageHasText}
                onSelectRange={selectPdfRange}
                onSelectionStart={() => {
                  setRange(null);
                  setSelected(null);
                }}
                onPageChange={(next) => {
                  setRange(null);
                  setPage(next);
                }}
              />
            )}
          </main>
          <aside className="reader-pane right">
            <div className="row-between">
              <h2>解析状态</h2>
              <JobBadge job={job} />
            </div>
            <JobError job={job} />
            {job?.result.parser_version && (
              <span className="muted small">{job.result.parser_version}</span>
            )}
            {actionError && <ErrorNotice error={actionError} />}
            {!readOnly && job && isActive(job) && !job.cancel_requested && (
              <button
                onClick={() =>
                  void run(() => sendJson(`/projects/${projectId}/jobs/${job.id}/cancel`, "POST"))
                }
              >
                取消解析
              </button>
            )}
            {!readOnly && paper.data.current_version && !isActive(job) && (
              <button
                onClick={() =>
                  void run(() =>
                    sendJson(
                      `${base}/versions/${paper.data!.current_version!.id}/parse`,
                      "POST",
                    ),
                  )
                }
              >
                重新解析
              </button>
            )}
            <FiguresPanel
              key={`figures-${parseKey}`}
              base={`${base}/versions/${version.id}`}
              onPage={(next) => {
                setSelected(null);
                setPage(next);
              }}
            />
            <MindmapPanel
              key={`mindmap-${parseKey}`}
              base={`${base}/versions/${version.id}`}
              version={version}
              paperTitle={paper.data.title}
              filename={version.original_filename}
              blocks={blocks.data?.items ?? []}
              blocksLoading={blocks.loading}
              onJump={(ref) => {
                setRange(null);
                if (ref.blockId) {
                  const target = blocks.data?.items.find((block) => block.id === ref.blockId);
                  if (target) {
                    pick(target);
                    return;
                  }
                }
                if (ref.pageNo) {
                  setSelected(null);
                  setPage(ref.pageNo);
                }
              }}
            />
            <h2>文献信息</h2>
            <MetadataForm
              paper={paper.data}
              base={base}
              disabled={readOnly}
              onSaved={paper.reload}
            />
            {!readOnly && <CitationNetworkPanel
              key={paper.data.doi ?? paper.data.arxiv_id ?? paperId} base={base}
              hasPublicId={Boolean(paper.data.doi || paper.data.arxiv_id)}
            />}
            {Boolean(role) && (
              <RelatedResearchPanel
                key={`related-${paper.data.doi ?? paper.data.source_links?.openalex_id
                  ?? paper.data.id}`}
                base={base}
                hasPublicId={hasPublicRelatedId(paper.data)}
              />
            )}
            {blocks.data?.parsed && (
              <TranslationPanel
                base={`${base}/versions/${version.id}`}
                page={page}
                blocks={blocks.data.items}
                translated={
                  new Set(
                    [...translated.values()]
                      .filter((item) => !item.stale)
                      .map((item) => item.block_id),
                  )
                }
                language={language}
                canTranslate={role === "member" || role === "admin" || role === "owner"}
                onLanguage={setLanguage}
                onTranslated={translations.reload}
              />
            )}
            {role && role !== "viewer" && (
              <AskPanel key={`ask-${parseKey}`} projectId={projectId} reader={{
                paperId,
                versionId: version.id,
                versionNo: version.version_no,
                unavailable: blocks.loading ? "正在读取此版本的解析文本。"
                  : blocks.data?.items.length ? null : "此版本暂无可用于问答的解析文本。",
                selection: singleRange
                  ? {
                      blockId: singleRange.block.id,
                      start: singleRange.start,
                      end: singleRange.end,
                      pageNo: singleRange.block.page_no,
                      text: Array.from(singleRange.block.text).slice(singleRange.start, singleRange.end).join(""),
                    }
                  : undefined,
                onLocate: (evidence) => {
                  if (evidence.paper_id !== paperId || evidence.version_id !== version.id) return false;
                  const target = blocks.data?.items.find((block) => block.id === evidence.block_id);
                  if (!target) return false;
                  setRange(null);
                  pick(evidence.range_bbox ? { ...target, bbox: evidence.range_bbox } : target);
                  return true;
                },
              }} />
            )}
            <SummaryPanel
              projectId={projectId}
              paperId={paperId}
              canAsk={role === "member" || role === "admin" || role === "owner"}
              canWrite={!readOnly}
              onSaved={() => setNotesRefresh((count) => count + 1)}
            />
            <MotivationPanel
              projectId={projectId}
              paperId={paperId}
              canAsk={role === "member" || role === "admin" || role === "owner"}
              canWrite={!readOnly}
              onSaved={() => setNotesRefresh((count) => count + 1)}
            />
            {version && (
              <ExperimentDesignPanel
                key={`experiment-design-${version.id}:${version.current_parse_job_id}`}
                projectId={projectId}
                paperId={paperId}
                versionId={version.id}
                versionNo={version.version_no}
                canAnalyse={role === "member" || role === "admin" || role === "owner"}
                available={blocks.loading ? null : Boolean(blocks.data?.items.length)}
              />
            )}
            {version && (
              <>
                <FormulaPanel
                  key={`formula-${version.id}:${version.current_parse_job_id}`}
                  projectId={projectId}
                  paperId={paperId}
                  versionId={version.id}
                  versionNo={version.version_no}
                  canAnalyse={role === "member" || role === "admin" || role === "owner"}
                  available={blocks.loading ? null : Boolean(blocks.data?.items.length)}
                  selection={singleRange ? {
                    blockId: singleRange.block.id,
                    pageNo: singleRange.block.page_no,
                    text: Array.from(singleRange.block.text).slice(
                      singleRange.start,
                      singleRange.end,
                    ).join(""),
                  } : null}
                  onLocate={(evidence) => {
                    if (evidence.paper_id !== paperId || evidence.version_id !== version.id) return false;
                    const target = blocks.data?.items.find((block) => block.id === evidence.block_id);
                    if (!target) return false;
                    setRange(null);
                    pick(evidence.range_bbox ? { ...target, bbox: evidence.range_bbox } : target);
                    return true;
                  }}
                />
                <ExperimentDataPanel
                  key={`experiment-data-${version.id}:${version.current_parse_job_id}`}
                  projectId={projectId}
                  paperId={paperId}
                  versionId={version.id}
                  versionNo={version.version_no}
                  canExtract={role === "member" || role === "admin" || role === "owner"}
                  available={blocks.loading ? null : Boolean(blocks.data?.items.length)}
                  onLocate={(evidence) => {
                    if (evidence.paper_id !== paperId || evidence.version_id !== version.id) {
                      return false;
                    }
                    const target = blocks.data?.items.find((block) => block.id === evidence.block_id);
                    if (!target) {
                      return false;
                    }
                    setRange(null);
                    pick(evidence.range_bbox ? { ...target, bbox: evidence.range_bbox } : target);
                    return true;
                  }}
                />
              </>
            )}
            <LimitationsPanel
              projectId={projectId}
              paperId={paperId}
              canAsk={role === "member" || role === "admin" || role === "owner"}
              onLocate={(evidence) => {
                if (evidence.paper_id !== paperId || evidence.version_id !== version.id) {
                  return false;
                }
                const target = blocks.data?.items.find((block) => block.id === evidence.block_id);
                if (!target) {
                  return false;
                }
                setRange(null);
                pick(evidence.range_bbox ? { ...target, bbox: evidence.range_bbox } : target);
                return true;
              }}
            />
            <PaperCodePanel
              key={`paper-code-${parseKey}`}
              projectId={projectId}
              paperId={paperId}
              versionId={version.id}
              canAsk={role === "member" || role === "admin" || role === "owner"}
              selectedBlockIds={activeRange ? [...new Set(activeRange.map(({ block }) => block.id))] : []}
              onLocate={(evidence) => {
                if (evidence.paper_id !== paperId || evidence.version_id !== version.id) {
                  return false;
                }
                const target = blocks.data?.items.find((block) => block.id === evidence.block_id);
                if (!target) {
                  return false;
                }
                setRange(null);
                pick(evidence.range_bbox ? { ...target, bbox: evidence.range_bbox } : target);
                return true;
              }}
            />
            <ReproducibilityPanel
              projectId={projectId}
              paperId={paperId}
              versionId={version.id}
              canAsk={role === "member" || role === "admin" || role === "owner"}
              parsed={blocks.data ? Boolean(blocks.data.parsed) : null}
            />
            <ReferencePanel
              projectId={projectId}
              paperId={paperId}
              versionId={version.id}
              onLocate={(evidence) => {
                if (evidence.paper_id !== paperId || evidence.version_id !== version.id) {
                  return false;
                }
                const target = blocks.data?.items.find((block) => block.id === evidence.block_id);
                if (!target) {
                  return false;
                }
                setRange(null);
                pick(evidence.range_bbox ? { ...target, bbox: evidence.range_bbox } : target);
                return true;
              }}
            />
            <MethodAnimationPanel
              key={`method-animation-${version.id}:${version.current_parse_job_id}`}
              projectId={projectId}
              paperId={paperId}
              versionId={version.id}
              canGenerate={
                !readOnly && (role === "member" || role === "admin" || role === "owner")
              }
              parsed={blocks.data ? Boolean(blocks.data.parsed) : null}
              onLocate={(evidence) => {
                if (evidence.paper_id !== paperId || evidence.version_id !== version.id) {
                  return false;
                }
                const target = blocks.data?.items.find((block) => block.id === evidence.block_id);
                if (!target) {
                  return false;
                }
                setRange(null);
                pick(evidence.range_bbox ? { ...target, bbox: evidence.range_bbox } : target);
                return true;
              }}
            />
            <Notes
              refresh={notesRefresh}
              projectId={projectId}
              paperId={paperId}
              canWrite={!readOnly}
              target={
                selected
                  ? { versionId: version.id, blockId: selected.id, pageNo: selected.page_no }
                  : null
              }
              selection={
                firstRange && lastRange
                  ? {
                      versionId: version.id,
                      blockId: firstRange.block.id,
                      pageNo: firstRange.block.page_no,
                      start: firstRange.start,
                      end: lastRange.end,
                      through: lastRange !== firstRange
                        ? { blockId: lastRange.block.id, pageNo: lastRange.block.page_no } : undefined,
                    }
                  : null
              }
              onAnnotated={() => {
                if (range) setSelected(null);
                setRange(null);
              }}
              onNotesChanged={() => setNotesRefresh((count) => count + 1)}
              currentVersionNo={version.version_no}
              onJump={(note) => jumpTo(note, versions.data)}
            />
            <Versions
              base={base}
              paper={paper.data}
              selected={version}
              disabled={readOnly}
              onSelect={switchVersion}
              onUploaded={async () => {
                if (linkedVersionId || focusId) window.history.replaceState(null, "", window.location.pathname);
                setChosenVersion(null);
                setSelected(null);
                setRange(null);
                setPage(1);
                await paper.reload();
              }}
            />
          </aside>
        </div>
      )}
    </>
  );
}
