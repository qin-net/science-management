"use client";

import { type FormEvent, useEffect, useRef, useState } from "react";

import { ExperimentConsistencyPanel } from "@/components/ExperimentConsistencyPanel";
import { ManuscriptLatex } from "@/components/ManuscriptLatex";
import { ManuscriptRichDoc } from "@/components/ManuscriptRichDoc";
import { MockReview } from "@/components/MockReview";
import { QualityReport } from "@/components/QualityReport";
import { SubmissionWorkflow } from "@/components/SubmissionWorkflow";
import { WriteCollab } from "@/components/WriteCollab";
import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, fetchFile, sendJson } from "@/lib/api";
import type { BlocksPage, PapersPage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

type Anchor = { key: string; block_id: string };
type Citation = Anchor & {
  paper_id: string; paper_title: string | null; version_id: string; page_no: number;
  status: "current" | "superseded_version" | "superseded_parse" | "missing";
};
type Chapter = { title: string; status: "planned" | "confirmed" };
type ChapterDraft = Chapter & { id: number };
// WRITE-06: derived on every read from the saved outline/draft; never stored.
type Section = {
  source: "outline" | "draft"; level: number; title: string; line: number; offset: number;
};
type Version = {
  manuscript_id: string; version_no: number; title: string; outline: string; draft: string;
  plan_version: number | null; citations: Citation[]; chapters?: Chapter[] | null;
  structure?: Section[] | null;
};
type Listing = { latest: Version | null; versions: { version_no: number }[]; has_more: boolean };
type Diff = { lines: string[]; truncated: boolean };
type FormatFinding = {
  rule: string; severity: "info" | "warning"; path: string[]; paragraph_index: number;
  excerpt: string; message: string;
};
type FormatCoverage = {
  rule: string; label: string; status: "ran" | "not_checkable"; findings: number;
  note: string | null;
};
type FormatResult = {
  manuscript_id: string; question_id: string; version_no: number | null; available: boolean;
  reason: string | null; findings: FormatFinding[]; total_findings: number; truncated: boolean;
  coverage: FormatCoverage[];
};
type ClaimEvidence = { term: string; start: number; end: number };
type ClaimSupport = {
  section: string; section_title: string; sentence_index: number; key: string;
  sentence: string; start: number; end: number;
  status: "supported" | "weak" | "unsupported";
  matched_terms: string[]; claim_term_count: number; coverage: number;
  evidence: ClaimEvidence[]; reason: string | null; truncated: boolean;
  paper_id: string | null; paper_title: string | null;
};
type ClaimCheck = {
  manuscript_id: string; question_id: string; version_no: number; available: boolean;
  reason: string | null; claims: ClaimSupport[]; total_claims: number; truncated: boolean;
  note: string;
};
const CLAIM_STATUS_LABEL: Record<ClaimSupport["status"], string> = {
  supported: "有词项支持", weak: "支持较弱", unsupported: "未找到支持",
};
const LIMIT = 10;
const BLOCK_LIMIT = 100;
const MAX_CHAPTERS = 40;
const MAX_SUGGESTION_CHARS = 4000;
type TextField = "outline" | "draft";
type Selection = { field: TextField; start: number; end: number; text: string };
type Suggestion = {
  original: string;
  suggestion: string;
  operation: "polish" | "translate";
  target_language: "zh" | "en" | null;
  notes: string[];
  manuscript_id: string;
  version_no: number;
  citations_preserved: boolean;
  glossary: { source: string; target: string }[];
  model: string;
  usage: { input_tokens: number | null; output_tokens: number | null } | null;
};
const LABEL = { superseded_version: "PDF 已换版", superseded_parse: "PDF 已重新解析", missing: "来源已不可用" };

const EXPORT_FORMATS = ["docx", "pdf", "tex"] as const;
type ExportFormat = typeof EXPORT_FORMATS[number];

function ExportControls({ base, version }: { base: string; version: Version }) {
  const [busy, setBusy] = useState<ExportFormat | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function download(format: ExportFormat) {
    setBusy(format);
    setError(null);
    try {
      const { blob } = await fetchFile(`${base}/versions/${version.version_no}/export?format=${format}`);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `manuscript-${version.manuscript_id.slice(0, 8)}-v${version.version_no}.${format}`;
      document.body.append(link);
      try {
        link.click();
      } finally {
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
    } catch (failure) {
      setError(failure instanceof ApiFailure ? failure : new ApiFailure(0, "manuscript_export_failed", ""));
    } finally {
      setBusy(null);
    }
  }

  return <div className="stack">
    <div className="row" role="group" aria-label="导出稿件版本">
      {EXPORT_FORMATS.map((format) => <button key={format} type="button" disabled={busy !== null}
        onClick={() => void download(format)}>
        {busy === format ? "正在导出" : "导出"} {format.toUpperCase()}
      </button>)}
    </div>
    {error && <ErrorNotice error={error} />}
  </div>;
}

function Content({ version, projectId, base }: { version: Version; projectId: string; base: string }) {
  return <article className="stack">
    <h4>{version.title} · 第 {version.version_no} 版</h4>
    {version.plan_version && <p>研究方案版本：{version.plan_version}</p>}
    <div><strong>大纲</strong><p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{version.outline || "未填写"}</p></div>
    <div><strong>草稿</strong><p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{version.draft || "未填写"}</p></div>
    <div>
      <strong>章节结构</strong>
      {version.structure?.length ? <ul>{version.structure.map((section) => (
        <li key={`${section.source}:${section.offset}`} style={{ marginLeft: `${(section.level - 1) * 12}px` }}>
          <span className="muted small">{section.source === "draft" ? "草稿" : "大纲"} · 第 {section.line} 行</span>{" "}
          <span>{section.title}</span>
        </li>
      ))}</ul> : <p className="muted small">未从大纲或草稿中识别到 ATX 标题。</p>}
    </div>
    <div>
      <strong>章节确认</strong>
      {version.chapters?.length ? <ul>{version.chapters.map((chapter) => (
        <li key={chapter.title}>{chapter.title} · {chapter.status === "confirmed" ? "已确认" : "待确认"}</li>
      ))}</ul> : <p className="muted small">未记录章节范围。</p>}
    </div>
    <div><strong>原文引用</strong>
      {version.citations.length ? <ul>{version.citations.map((item) => (
        <li key={item.key}><code>{item.key}</code> · {item.paper_title ?? "未命名文献"} · 第 {item.page_no} 页 · {item.status === "current" ? (
          <a target="_blank" rel="noreferrer" href={`/api/v1/projects/${projectId}/papers/${item.paper_id}/versions/${item.version_id}/file#page=${item.page_no}`}>打开原 PDF</a>
        ) : LABEL[item.status]}</li>
      ))}</ul> : <p>未附证据。</p>}
    </div>
    <ExportControls key={version.version_no} version={version} base={base} />
  </article>;
}

function AddSource({ projectId, add }: { projectId: string; add: (cite: Anchor) => void }) {
  const papers = useResource(() => api<PapersPage>(`/projects/${projectId}/papers?limit=200`), projectId);
  const [paperId, setPaperId] = useState("");
  const [page, setPage] = useState(1);
  const [offset, setOffset] = useState(0);
  const [blockId, setBlockId] = useState("");
  const [key, setKey] = useState("");
  const paper = papers.data?.items.find((item) => item.id === paperId);
  const version = paper?.current_version;
  const blocks = useResource(
    () => version && page > 0 ? api<BlocksPage>(`/projects/${projectId}/papers/${paperId}/versions/${version.id}/blocks?page=${page}&offset=${offset}&limit=${BLOCK_LIMIT}`) : Promise.resolve(null),
    `${paperId}:${version?.id}:${page}:${offset}`,
  );
  return <fieldset className="stack">
    <legend>添加原文引用</legend>
    <label>引用文献<select value={paperId} onChange={(e) => { setPaperId(e.target.value); setPage(1); setOffset(0); setBlockId(""); }}>
      <option value="">选择已解析文献</option>
      {papers.data?.items.filter((paper) => paper.current_version?.current_parse_job_id).map((paper) => <option value={paper.id} key={paper.id}>{paper.title ?? "未命名文献"}</option>)}
    </select></label>
    {papers.error && <ErrorNotice error={papers.error} onRetry={papers.reload} />}
    {paper && <>
      <label>引用页码<input type="number" min={1} max={version?.page_count ?? undefined} value={page || ""} onChange={(e) => { setPage(e.target.valueAsNumber || 0); setOffset(0); setBlockId(""); }} /></label>
      <label>引用原文<select value={blockId} onChange={(e) => setBlockId(e.target.value)}>
        <option value="">选择片段</option>
        {blocks.data?.items.map((block) => <option key={block.id} value={block.id}>{block.text.slice(0, 160)}</option>)}
      </select></label>
      {blocks.error && <ErrorNotice error={blocks.error} onRetry={blocks.reload} />}
      {offset > 0 && <button type="button" onClick={() => { setOffset(offset - BLOCK_LIMIT); setBlockId(""); }}>上一批原文片段</button>}
      {(blocks.data?.total ?? 0) > offset + BLOCK_LIMIT && <button type="button" onClick={() => { setOffset(offset + BLOCK_LIMIT); setBlockId(""); }}>下一批原文片段</button>}
    </>}
    <label>引用键<input value={key} onChange={(e) => setKey(e.target.value)} maxLength={32} /></label>
    <button type="button" disabled={!blocks.data?.items.some(({ id }) => id === blockId) || !/^[a-zA-Z0-9_-]{1,32}$/.test(key)}
      onClick={() => { add({ key, block_id: blockId }); setKey(""); }}>绑定引用键</button>
  </fieldset>;
}

function SuggestionBox({ base, version, selection, outline, draft, apply }: {
  base: string; version: Version | null; selection: Selection | null;
  outline: string; draft: string;
  apply: (field: TextField, start: number, end: number, replacement: string) => void;
}) {
  const [target, setTarget] = useState<"zh" | "en">("en");
  const [pending, setPending] = useState<"polish" | "translate" | null>(null);
  const [result, setResult] = useState<{ data: Suggestion; selection: Selection } | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    setResult(null);
    setError(null);
  }, [selection?.field, selection?.start, selection?.end]);

  async function request(operation: "polish" | "translate") {
    if (!version || !selection) return;
    if (selection.text.length > MAX_SUGGESTION_CHARS) {
      setError(new ApiFailure(422, "selection_too_long", ""));
      return;
    }
    setPending(operation);
    setError(null);
    setNotice(null);
    setResult(null);
    try {
      const data = await sendJson<Suggestion>(`${base}/suggestions`, "POST", {
        operation,
        text: selection.text,
        ...(operation === "translate" ? { target_language: target } : {}),
        version_no: version.version_no,
      });
      setResult({ data, selection });
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setPending(null);
    }
  }

  function applySuggestion() {
    if (!result) return;
    const current = result.selection.field === "outline" ? outline : draft;
    if (current.slice(result.selection.start, result.selection.end) !== result.selection.text) {
      setError(new ApiFailure(409, "selection_changed", ""));
      setResult(null);
      return;
    }
    apply(
      result.selection.field,
      result.selection.start,
      result.selection.end,
      result.data.suggestion,
    );
    setResult(null);
    setNotice("建议已应用到本地编辑内容；保存新版本后才会成为正式稿。");
  }

  const operationLabel = result?.data.operation === "translate"
    ? `翻译为${result.data.target_language === "zh" ? "中文" : "英文"}`
    : "同一语言的学术润色";

  return <fieldset className="stack" data-testid="suggestion-panel">
    <legend>润色与翻译</legend>
    {!version ? <p className="muted small">请先保存稿件，再对所选文本使用润色或翻译。</p> : <>
      <p className="muted small" data-testid="suggestion-selection">
        {selection
          ? `已选 ${selection.text.length} 字（${selection.field === "draft" ? "草稿" : "大纲"}）`
          : "请在大纲或草稿中拖选一段文本。"}
      </p>
      <div className="row" role="group" aria-label="润色或翻译所选文本">
        <button type="button" disabled={pending !== null || !selection}
          onClick={() => void request("polish")}>
          {pending === "polish" ? "正在生成润色建议…" : "润色所选文本"}
        </button>
        <label>翻译目标语言<select value={target} disabled={pending !== null}
          onChange={(event) => setTarget(event.target.value as "zh" | "en")}>
          <option value="en">英文</option><option value="zh">中文</option>
        </select></label>
        <button type="button" disabled={pending !== null || !selection}
          onClick={() => void request("translate")}>
          {pending === "translate" ? "正在生成翻译建议…" : "翻译所选文本"}
        </button>
      </div>
      {error && <ErrorNotice error={error} />}
      {notice && <p className="muted" role="status">{notice}</p>}
      {result && <section className="stack" data-testid="suggestion-result"
        aria-label="润色或翻译建议">
        <div>
          <strong>原文</strong>
          <p data-testid="suggestion-original"
            style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{result.data.original}</p>
        </div>
        <div>
          <strong>建议</strong>
          <p data-testid="suggestion-text"
            style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{result.data.suggestion}</p>
        </div>
        <p className="muted small">
          {operationLabel}{result.data.citations_preserved ? " · 引用标记已保留" : ""}
        </p>
        {result.data.glossary.length > 0 && <p className="muted small">
          术语：{result.data.glossary.map((term) => `${term.source} → ${term.target}`).join("、")}
        </p>}
        {result.data.notes.length > 0 && <ul data-testid="suggestion-notes">
          {result.data.notes.map((note, index) => <li key={index}>{note}</li>)}
        </ul>}
        <div className="row">
          <button type="button" onClick={applySuggestion}>应用建议</button>
          <button type="button" onClick={() => setResult(null)}>放弃建议</button>
        </div>
      </section>}
    </>}
  </fieldset>;
}

function Editor({ base, projectId, version, close, saved }: {
  base: string; projectId: string; version: Version | null; close: () => void; saved: () => Promise<void>;
}) {
  const [title, setTitle] = useState(version?.title ?? "");
  const [outline, setOutline] = useState(version?.outline ?? "");
  const [draft, setDraft] = useState(version?.draft ?? "");
  const [plan, setPlan] = useState(version?.plan_version ?? null);
  const [citations, setCitations] = useState<Anchor[]>(version?.citations.filter((item) => item.status === "current").map(({ key, block_id }) => ({ key, block_id })) ?? []);
  const [chapters, setChapters] = useState<ChapterDraft[]>(
    () => (version?.chapters ?? []).map((chapter, id) => ({ ...chapter, id })),
  );
  const nextChapterId = useRef(chapters.length);
  const outlineRef = useRef<HTMLTextAreaElement | null>(null);
  const draftRef = useRef<HTMLTextAreaElement | null>(null);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  function resetConfirmations() {
    setChapters((current) => current.map((chapter) => ({ ...chapter, status: "planned" })));
  }

  function trackSelection(field: TextField) {
    const element = field === "outline" ? outlineRef.current : draftRef.current;
    if (!element || element.selectionStart === element.selectionEnd) {
      setSelection(null);
      return;
    }
    const value = field === "outline" ? outline : draft;
    setSelection({
      field,
      start: element.selectionStart,
      end: element.selectionEnd,
      text: value.slice(element.selectionStart, element.selectionEnd),
    });
  }

  function applySuggestion(
    field: TextField, start: number, end: number, replacement: string,
  ) {
    const replace = (current: string) => current.slice(0, start) + replacement + current.slice(end);
    if (field === "outline") {
      setOutline((current) => replace(current));
    } else {
      setDraft((current) => replace(current));
    }
    setSelection(null);
    resetConfirmations();
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(base, "PUT", {
        title,
        outline,
        draft,
        plan_version: plan,
        citations,
        chapters: chapters.map(({ title, status }) => ({ title, status })),
        expected_version: version?.version_no ?? 0,
      });
      await saved();
    } catch (err) {
      setError(err as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return <form className="stack" aria-label="编辑稿件" onSubmit={submit}>
    <label>稿件标题<input required maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} /></label>
    <label>关联研究方案版本（可选）<input type="number" min={1} value={plan ?? ""} onChange={(e) => setPlan(e.target.valueAsNumber || null)} /></label>
    <label>大纲<textarea ref={outlineRef} maxLength={8000} value={outline}
      onSelect={() => trackSelection("outline")}
      onClick={() => trackSelection("outline")}
      onKeyUp={() => trackSelection("outline")}
      onChange={(e) => {
        setOutline(e.target.value);
        setSelection(null);
        resetConfirmations();
      }} /></label>
    <label>草稿<textarea ref={draftRef} maxLength={16000} value={draft}
      onSelect={() => trackSelection("draft")}
      onClick={() => trackSelection("draft")}
      onKeyUp={() => trackSelection("draft")}
      onChange={(e) => {
        setDraft(e.target.value);
        setSelection(null);
        resetConfirmations();
      }} /></label>
    <SuggestionBox base={base} version={version} selection={selection}
      outline={outline} draft={draft} apply={applySuggestion} />
    <p>在大纲或草稿中用 <code>[[cite:引用键]]</code> 标记出处。旧出处失效时，重新绑定或删除标记后才能保存。</p>
    <AddSource projectId={projectId} add={(item) => {
      if (citations.some((old) => old.key === item.key && old.block_id === item.block_id)) return;
      setCitations((old) => [...old.filter((c) => c.key !== item.key), item]);
      resetConfirmations();
    }} />
    <ul>{citations.map((item) => <li key={item.key}>
      <code>{`[[cite:${item.key}]]`}</code>
      <button type="button" onClick={() => {
        setCitations((old) => old.filter((c) => c.key !== item.key));
        resetConfirmations();
      }}>移除绑定</button>
    </li>)}</ul>
    <fieldset className="stack" disabled={busy}>
      <legend>章节确认</legend>
      <p className="muted small">有草稿后可确认章节。修改大纲、草稿或引用后，请重新核对章节。</p>
      {chapters.map((chapter, index) => (
        <div className="row" key={chapter.id}>
          <label>
            第 {index + 1} 章标题
            <input
              required
              maxLength={120}
              value={chapter.title}
              onChange={(event) => {
                const title = event.target.value;
                setChapters((current) => current.map((candidate) => candidate.id === chapter.id
                  ? { ...candidate, title, status: "planned" } : candidate));
              }}
            />
          </label>
          <label className="row">
            <input
              type="checkbox"
              aria-label={`确认第 ${index + 1} 章`}
              checked={chapter.status === "confirmed"}
              disabled={!draft.trim() || !chapter.title.trim()}
              onChange={(event) => {
                const status = event.target.checked ? "confirmed" : "planned";
                setChapters((current) => current.map((candidate) => candidate.id === chapter.id
                  ? { ...candidate, status } : candidate));
              }}
            />
            已确认
          </label>
          <button
            type="button"
            aria-label={`移除第 ${index + 1} 章`}
            onClick={() => setChapters((current) =>
              current.filter((candidate) => candidate.id !== chapter.id))}
          >
            移除
          </button>
        </div>
      ))}
      <div className="row">
        <button type="button" disabled={chapters.length >= MAX_CHAPTERS} onClick={() => {
          const id = nextChapterId.current++;
          setChapters((current) => [...current, { id, title: "", status: "planned" }]);
        }}>添加章节</button>
      </div>
    </fieldset>
    {error && <ErrorNotice error={error} />}
    {error?.status === 422 && <p>请检查引用标记与绑定是否一一对应，并确认有大纲或草稿内容。</p>}
    <div className="row">
      <button type="submit" disabled={busy || !title.trim() || (!outline.trim() && !draft.trim())
        || citations.length > 10 || chapters.some((chapter) => !chapter.title.trim())}>
        保存稿件新版本
      </button>
      <button type="button" disabled={busy} onClick={close}>取消稿件编辑</button>
    </div>
  </form>;
}

function History({ base, number, projectId, canWrite }: {
  base: string; number: number; projectId: string; canWrite: boolean;
}) {
  const item = useResource(() => api<Version>(`${base}/versions/${number}`), `${base}:${number}`);
  return <>{item.loading && <Loading />}{item.error && <ErrorNotice error={item.error} onRetry={item.reload} />}{item.data && <>
    <Content version={item.data} projectId={projectId} base={base} />
    <WriteCollab key={`write-collab-${item.data.manuscript_id}-${item.data.version_no}`}
      projectId={projectId} manuscriptId={item.data.manuscript_id}
      versionNo={item.data.version_no} title={item.data.title}
      outline={item.data.outline} draft={item.data.draft} canWrite={canWrite} />
  </>}</>;
}

function Compare({ base, before, after }: { base: string; before: number; after: number }) {
  const diff = useResource(() => api<Diff>(`${base}/compare?before=${before}&after=${after}`), `${base}:${before}:${after}`);
  return <section aria-label="稿件修改差异">
    {diff.loading && <Loading />}
    {diff.error && <ErrorNotice error={diff.error} onRetry={diff.reload} />}
    {diff.data && (diff.data.lines.length ? <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{diff.data.lines.join("\n")}</pre> : <p>大纲与草稿没有变化。</p>)}
    {diff.data?.truncated && <p>只显示前 500 行差异。</p>}
  </section>;
}

function ClaimCheckPanel({ projectId, version }: { projectId: string; version: Version }) {
  const [result, setResult] = useState<ClaimCheck | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      setResult(await sendJson<ClaimCheck>(
        `/projects/${projectId}/manuscripts/${version.manuscript_id}/versions/${version.version_no}/claim-check`,
        "POST",
        {},
      ));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return <section aria-label="引用论断检查" className="stack" data-testid="claim-check-panel">
    <div className="row">
      <strong>引用论断检查</strong>
      <button type="button" data-testid="claim-check-run" disabled={busy} onClick={() => void run()}>
        {busy ? "正在检查" : "检查引用句"}
      </button>
      <span className="muted small">第 {version.version_no} 版；确定性词项检查，不调用模型。</span>
    </div>
    {error && <ErrorNotice error={error} onRetry={() => void run()} />}
    {result && !result.available && (
      <p data-testid="claim-check-unavailable">{result.reason}</p>
    )}
    {result?.available && <>
      <p className="muted small" data-testid="claim-check-note">{result.note}</p>
      {result.claims.length === 0
        ? <p data-testid="claim-check-empty">没有带 [[cite:键]] 的引用句。</p>
        : <ul className="stack">
          {result.claims.map((claim, index) => (
            <li className="stack" key={`${claim.section}:${claim.sentence_index}:${claim.key}:${index}`}
              data-testid="claim-check-item" data-status={claim.status}
              data-key={claim.key}>
              <div className="row-between">
                <span className="badge" data-testid="claim-check-status" data-status={claim.status}>
                  {CLAIM_STATUS_LABEL[claim.status]}
                </span>
                <span className="muted small">
                  {claim.section_title} · 第 {claim.sentence_index + 1} 句 · [[cite:{claim.key}]]
                  {claim.paper_title ? ` · ${claim.paper_title}` : ""}
                </span>
              </div>
              <p>{claim.sentence}</p>
              <span className="muted small">
                词项覆盖 {(claim.coverage * 100).toFixed(0)}%（{claim.matched_terms.length}/
                {claim.claim_term_count}）
                {claim.truncated ? " · 句子过长，只检查了前 1000 字符" : ""}
                {claim.reason ? ` · ${claim.reason}` : ""}
              </span>
              {claim.evidence.length > 0 && (
                <div className="muted small" data-testid="claim-check-evidence">
                  证据词：
                  {claim.evidence.map((item) => (
                    <span key={`${item.term}:${item.start}`}>
                      「{item.term}」@{item.start}–{item.end}{" "}
                    </span>
                  ))}
                </div>
              )}
            </li>
          ))}
        </ul>}
      {result.truncated && (
        <p data-testid="claim-check-truncated">
          仅显示前 {result.claims.length} 条，共 {result.total_claims} 条。
        </p>
      )}
    </>}
  </section>;
}

function FormatCheck({ projectId, version }: { projectId: string; version: Version }) {
  const [result, setResult] = useState<FormatResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      setResult(await api<FormatResult>(
        `/projects/${projectId}/manuscripts/${version.manuscript_id}/format-check`,
      ));
    } catch (err) {
      setError(err as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const groups = (result?.findings ?? []).reduce<Record<string, FormatFinding[]>>(
    (all, finding) => {
      (all[finding.rule] ??= []).push(finding);
      return all;
    },
    {},
  );

  return <section aria-label="格式检查" className="stack">
    <div className="row">
      <strong>格式检查</strong>
      <button type="button" data-testid="format-check-run" disabled={busy} onClick={() => void run()}>
        {busy ? "正在检查" : "运行格式检查"}
      </button>
      <span className="muted small">只检查当前版本（第 {version.version_no} 版），不写入数据。</span>
    </div>
    {error && <ErrorNotice error={error} onRetry={() => void run()} />}
    {result && !result.available && <p data-testid="format-check-unavailable">{result.reason}</p>}
    {result?.available && <>
      {result.findings.length === 0
        ? <p data-testid="format-check-empty">未发现格式问题</p>
        : Object.entries(groups).map(([rule, findings]) => {
          const label = result.coverage.find((item) => item.rule === rule)?.label ?? rule;
          return <div key={rule}>
            <h5>{label}（{findings.length} 条）</h5>
            <ul>{findings.map((finding, index) => <li
              key={`${finding.rule}:${finding.paragraph_index}:${index}`}
              data-testid="format-finding"
              data-rule={finding.rule}
              data-severity={finding.severity}
            >
              <span>{finding.severity === "warning" ? "警告" : "提示"}</span>
              {" · "}{finding.path.join(" / ")} · 第 {finding.paragraph_index + 1} 段
              <div>{finding.message}</div>
              {finding.excerpt && <code>{finding.excerpt}</code>}
            </li>)}</ul>
          </div>;
        })}
      {result.truncated && <p>仅显示前 {result.findings.length} 条，共 {result.total_findings} 条。</p>}
      <div data-testid="format-coverage">
        <strong>规则覆盖</strong>
        <ul>{result.coverage.map((item) => <li key={item.rule}>
          {item.label}：{item.status === "ran" ? "已检查" : "无法检查"}
          {item.note ? `（${item.note}）` : ""}
        </li>)}</ul>
      </div>
    </>}
  </section>;
}

export function Manuscript({ projectId, questionId, canWrite, onSaved }: {
  projectId: string; questionId: string; canWrite: boolean; onSaved?: () => Promise<void>;
}) {
  const base = `/projects/${projectId}/research-questions/${questionId}/manuscript`;
  const [offset, setOffset] = useState(0);
  const items = useResource(() => api<Listing>(`${base}?offset=${offset}`), `${base}:${offset}`);
  const [editing, setEditing] = useState<{ version: Version | null } | null>(null);
  const [number, setNumber] = useState<number | null>(null);
  const [compareWith, setCompareWith] = useState<number | null>(null);
  const latest = items.data?.latest;
  const current = number ?? latest?.version_no;
  return <section aria-label="写作工作区" className="stack">
    <h4>写作工作区</h4>
    {items.loading && <Loading />}
    {items.error && <ErrorNotice error={items.error} onRetry={items.reload} />}
    {editing ? <Editor base={base} projectId={projectId} version={editing.version} close={() => setEditing(null)} saved={async () => {
      setEditing(null); setNumber(null); setCompareWith(null);
      if (offset) setOffset(0); else await items.reload();
      await onSaved?.();
    }} /> : items.data && <>
      {!latest && <p>还没有稿件。</p>}
      {latest && <>
        <label>打开稿件版本<select value={number ?? "latest"} onChange={(e) => { setNumber(e.target.value === "latest" ? null : Number(e.target.value)); setCompareWith(null); }}>
          <option value="latest">当前（第 {latest.version_no} 版）</option>
          {items.data.versions.filter((item) => item.version_no !== latest.version_no).map(({ version_no }) => <option key={version_no} value={version_no}>第 {version_no} 版</option>)}
          {number && !items.data.versions.some((item) => item.version_no === number) && <option value={number}>第 {number} 版</option>}
        </select></label>
        {number ? <History key={number} base={base} number={number} projectId={projectId} canWrite={canWrite} /> : <>
          <Content version={latest} projectId={projectId} base={base} />
          <WriteCollab key={`write-collab-${latest.manuscript_id}-${latest.version_no}`}
            projectId={projectId} manuscriptId={latest.manuscript_id}
            versionNo={latest.version_no} title={latest.title}
            outline={latest.outline} draft={latest.draft} canWrite={canWrite} />
        </>}
        {latest.version_no > 1 && <label>与另一版本比较<select value={compareWith ?? ""} onChange={(e) => setCompareWith(Number(e.target.value) || null)}>
          <option value="">选择版本</option>
          {[...new Set([latest.version_no, ...items.data.versions.map((item) => item.version_no), ...(compareWith ? [compareWith] : [])])].filter((v) => v !== current).map((v) => <option value={v} key={v}>第 {v} 版</option>)}
        </select></label>}
        {compareWith && current && compareWith !== current && <Compare key={`${compareWith}:${current}`} base={base} before={compareWith} after={current} />}
        <FormatCheck key={latest.version_no} projectId={projectId} version={latest} />
        <ClaimCheckPanel key={`claim-check-${latest.version_no}`} projectId={projectId} version={latest} />
        <ManuscriptRichDoc
          key={`rich-doc-${latest.version_no}`}
          projectId={projectId}
          base={base}
          versionNo={latest.version_no}
          canWrite={canWrite}
          onSaved={async () => {
            if (offset) setOffset(0); else await items.reload();
            await onSaved?.();
          }}
        />
        <SubmissionWorkflow
          key={`submission:${latest.manuscript_id}`}
          projectId={projectId}
          manuscriptId={latest.manuscript_id}
          latestVersion={latest.version_no}
          versions={[...new Set([latest.version_no, ...items.data.versions.map((item) => item.version_no)])]}
          canWrite={canWrite}
        />
        <ExperimentConsistencyPanel
          key={`consistency-${latest.version_no}`}
          projectId={projectId}
          manuscriptId={latest.manuscript_id}
          version={latest.version_no}
        />
      </>}
      <ManuscriptLatex projectId={projectId} questionId={questionId}
        canWrite={canWrite} hasDraft={Boolean(latest)} onSaved={items.reload} />
      <QualityReport
        key={`quality-${latest?.version_no ?? "none"}`}
        projectId={projectId}
        manuscriptId={latest?.manuscript_id ?? ""}
        version={latest?.version_no ?? null}
      />
      <MockReview key={`mock-review-${current ?? "none"}`} base={base} version={current ?? null} />
      <div className="row">
        {canWrite && <button type="button" onClick={() => setEditing({ version: latest ?? null })}>{latest ? "修订当前稿件" : "新建稿件"}</button>}
        <button type="button" onClick={() => void items.reload()}>刷新稿件</button>
        {offset > 0 && <button type="button" onClick={() => setOffset(offset - LIMIT)}>上一批稿件版本</button>}
        {items.data.has_more && <button type="button" onClick={() => setOffset(offset + LIMIT)}>下一批稿件版本</button>}
      </div>
    </>}
  </section>;
}
