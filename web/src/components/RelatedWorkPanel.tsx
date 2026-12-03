"use client";

import Link from "next/link";
import { useMemo, useState } from "react";

import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { useResource } from "@/lib/useResource";

type EvidenceStatus = "current" | "superseded_version" | "superseded_parse" | "missing";
type Source = { block_id: string; version_id: string; page_no: number; status: EvidenceStatus };
type Cell = { dimension: string; text: string; version: number; source: Source | null };
type Row = {
  paper_id: string;
  title: string | null;
  version_id: string | null;
  page_count: number | null;
  cells: Cell[];
};
type CustomDimension = { id: string; name: string; position: number };
type MatrixData = { rows: Row[]; has_more: boolean; dimensions: CustomDimension[] };
type ClaimCell = {
  cell_id: string;
  paper_id: string;
  paper_title: string | null;
  dimension: string;
  dimension_label: string;
  text: string;
  version: number;
  source: Source | null;
};
type Paragraph = { text: string; citation_keys: string[]; cells: ClaimCell[] };
type Section = { heading: string; paragraphs: Paragraph[] };
type Reference = {
  key: string;
  key_source: "citation_key" | "doi" | "arxiv_id";
  paper_id: string;
  paper_title: string | null;
  authors: string[];
  year: number | null;
  doi: string | null;
  arxiv_id: string | null;
};
type Draft = { title: string; sections: Section[]; references: Reference[] };
type Result = {
  status: "completed" | "partial" | "empty";
  empty_reason: "no_cells" | "empty_cells" | "no_citation_key" | null;
  missing_cells: number;
  unavailable: { paper_id: string; paper_title: string | null; reason: "no_cells" | "no_citation_key" }[];
  draft: Draft | null;
  mode: "template" | "model";
  fallback_reason: "model_not_configured" | "model_error" | "invalid_output" | null;
  dropped_citations: number;
  dropped_claims: number;
  truncated: boolean;
  model: string | null;
  usage: { input_tokens: number | null; output_tokens: number | null } | null;
  generated_at: string | null;
};
type Citation = { key: string; block_id: string; status: EvidenceStatus };
type Manuscript = {
  version_no: number;
  title: string;
  outline: string;
  draft: string;
  plan_version: number | null;
  citations: Citation[];
};
type ManuscriptListing = { latest: Manuscript | null };
type Question = { id: string; question: string };
type QuestionPage = { items: Question[] };

const FIXED = [
  ["question", "研究问题"],
  ["method", "方法"],
  ["dataset", "数据集"],
  ["innovation", "创新"],
  ["limitations", "局限"],
] as const;
const DEFAULT_DIMENSIONS = FIXED.map(([key]) => key as string);
const MAX_PAPERS = 8;
const MAX_DIMENSIONS = 8;
const MIN_PAPERS = 2;
const MANUSCRIPT_DRAFT_LIMIT = 16000;
const MAX_CITATIONS = 10;
const CITE = /\[\[cite:([a-zA-Z0-9_-]{1,32})\]\]/g;

const STALE: Record<EvidenceStatus, string> = {
  current: "当前",
  superseded_version: "来源 PDF 已换版",
  superseded_parse: "来源 PDF 已重新解析",
  missing: "来源已不可用",
};
const EMPTY_REASON: Record<string, string> = {
  no_cells: "所选文献在这些维度上还没有矩阵单元格。",
  empty_cells: "所选矩阵单元格都没有内容。",
  no_citation_key: "所选文献缺少引用键，无法生成可核对的引用。",
};
const UNAVAILABLE_REASON: Record<string, string> = {
  no_cells: "所选维度没有已填写的单元格",
  no_citation_key: "缺少引用键（也没有 DOI 或 arXiv ID）",
};
const FALLBACK: Record<string, string> = {
  model_not_configured: "未配置模型，使用确定性模板",
  model_error: "模型不可用，已回退到确定性模板",
  invalid_output: "模型输出不可用，已回退到确定性模板",
};
const KEY_SOURCE: Record<Reference["key_source"], string> = {
  citation_key: "",
  doi: "引用键由 DOI 生成",
  arxiv_id: "引用键由 arXiv ID 生成",
};

function referenceLine(reference: Reference): string {
  const authors = reference.authors.length ? `${reference.authors.join("，")}. ` : "";
  const year = reference.year === null ? "" : ` (${reference.year}).`;
  const identifier = reference.doi
    ? ` https://doi.org/${reference.doi}`
    : reference.arxiv_id
      ? ` arXiv:${reference.arxiv_id}`
      : "";
  return `${authors}${reference.paper_title ?? "（标题未知）"}${year}${identifier}`;
}

function draftText(draft: Draft): string {
  const lines = [draft.title, ""];
  for (const section of draft.sections) {
    lines.push(section.heading);
    for (const paragraph of section.paragraphs) lines.push(paragraph.text, "");
  }
  if (draft.references.length) {
    lines.push("参考文献");
    for (const reference of draft.references) {
      lines.push(`[${reference.key}] ${referenceLine(reference)}`);
    }
  }
  return lines.join("\n").trim();
}

function SectionView({ section, projectId }: { section: Section; projectId: string }) {
  return (
    <section className="list-item stack" data-testid="related-work-section" aria-label={section.heading}>
      <h3>{section.heading}</h3>
      {section.paragraphs.map((paragraph, index) => (
        <article key={`${index}-${paragraph.text.slice(0, 24)}`} data-testid="related-work-paragraph">
          <p style={{ margin: 0, whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
            {paragraph.text}
          </p>
          <div className="row" aria-label="本段引用键">
            {paragraph.citation_keys.map((key) => (
              <code key={key} data-testid="related-work-citation">{`[[cite:${key}]]`}</code>
            ))}
          </div>
          <ul className="list">
            {paragraph.cells.map((cell) => (
              <li key={cell.cell_id} className="list-item" data-testid="related-work-evidence">
                <span className="muted small">
                  矩阵单元格 · {cell.dimension_label} · {cell.paper_title ?? "（标题未知）"}
                </span>
                {cell.source?.status === "current" ? (
                  <Link
                    data-testid="related-work-evidence-link"
                    href={`/projects/${projectId}/papers/${cell.paper_id}?block=${cell.source.block_id}&version=${cell.source.version_id}`}
                  >
                    在阅读器中定位第 {cell.source.page_no} 页
                  </Link>
                ) : cell.source ? (
                  <span className="muted small">{STALE[cell.source.status]}</span>
                ) : (
                  <span className="muted small">未附原文证据</span>
                )}
              </li>
            ))}
          </ul>
        </article>
      ))}
    </section>
  );
}

export function RelatedWorkPanel({
  projectId,
  canWrite,
}: {
  projectId: string;
  canWrite: boolean;
}) {
  const matrix = useResource(
    () => api<MatrixData>(`/projects/${projectId}/literature-matrix?offset=0&limit=50`),
    projectId,
  );
  const questions = useResource<QuestionPage | null>(
    () =>
      canWrite
        ? api<QuestionPage>(`/projects/${projectId}/research-questions?limit=20`)
        : Promise.resolve(null),
    `${projectId}:${canWrite}`,
  );
  const rows = useMemo(() => matrix.data?.rows ?? [], [matrix.data]);
  const dimensions = useMemo(
    () => [
      ...FIXED.map(([key, label]) => ({ key: key as string, label })),
      ...(matrix.data?.dimensions ?? []).map((item) => ({
        key: `custom:${item.id}`,
        label: item.name,
      })),
    ],
    [matrix.data],
  );
  const [selectedPapers, setSelectedPapers] = useState<string[]>([]);
  const [selectedDimensions, setSelectedDimensions] = useState<string[]>(DEFAULT_DIMENSIONS);
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [copyError, setCopyError] = useState<string | null>(null);
  const [target, setTarget] = useState("");
  const [appendBusy, setAppendBusy] = useState(false);
  const [appendError, setAppendError] = useState<ApiFailure | null>(null);
  const available = rows.filter((row) => row.version_id);
  const noSelection = selectedPapers.length < MIN_PAPERS;

  function resetResult() {
    setResult(null);
    setError(null);
    setNotice(null);
    setAppendError(null);
  }

  function togglePaper(paperId: string) {
    resetResult();
    setSelectedPapers((current) =>
      current.includes(paperId)
        ? current.filter((item) => item !== paperId)
        : current.length >= MAX_PAPERS
          ? current
          : [...current, paperId],
    );
  }

  function toggleDimension(key: string) {
    resetResult();
    setSelectedDimensions((current) =>
      current.includes(key)
        ? current.filter((item) => item !== key)
        : current.length >= MAX_DIMENSIONS
          ? current
          : [...current, key],
    );
  }

  async function generate() {
    if (noSelection || !selectedDimensions.length) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    setAppendError(null);
    try {
      setResult(
        await sendJson<Result>(
          `/projects/${projectId}/literature-matrix/related-work`,
          "POST",
          {
            paper_ids: selectedPapers,
            dimensions: selectedDimensions,
            language: "zh",
          },
        ),
      );
    } catch (failure) {
      setResult(null);
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function copyDraft() {
    if (!result?.draft) return;
    setCopyError(null);
    try {
      await navigator.clipboard.writeText(draftText(result.draft));
      setNotice("初稿已复制到剪贴板。");
    } catch {
      setCopyError("复制失败，请在结果中手动选择文本。");
    }
  }

  async function appendDraft() {
    if (!canWrite || !result?.draft || !target) return;
    const base = `/projects/${projectId}/research-questions/${target}/manuscript`;
    setAppendBusy(true);
    setAppendError(null);
    setNotice(null);
    try {
      const listing = await api<ManuscriptListing>(`${base}?limit=1`);
      const latest = listing.latest;
      const stale = latest?.citations.filter((citation) => citation.status !== "current") ?? [];
      if (latest && stale.length) {
        setAppendError(
          new ApiFailure(
            409,
            "manuscript_stale_citation",
            "现有稿件存在失效引用，请先在写作工作区处理后再追加。",
          ),
        );
        return;
      }
      const generated = draftText(result.draft);
      const merged = latest?.draft ? `${latest.draft}\n\n${generated}` : generated;
      if (merged.length > MANUSCRIPT_DRAFT_LIMIT) {
        setAppendError(
          new ApiFailure(
            422,
            "manuscript_draft_too_long",
            `追加后草稿将超过 ${MANUSCRIPT_DRAFT_LIMIT} 字，请先精简现有稿件。`,
          ),
        );
        return;
      }
      const firstSource = new Map<string, string>();
      for (const reference of result.draft.references) {
        for (const section of result.draft.sections) {
          for (const paragraph of section.paragraphs) {
            for (const cell of paragraph.cells) {
              if (
                cell.paper_id === reference.paper_id &&
                cell.source?.status === "current" &&
                !firstSource.has(reference.key)
              ) {
                firstSource.set(reference.key, cell.source.block_id);
              }
            }
          }
        }
      }
      const citations = (latest?.citations ?? [])
        .filter((citation) => citation.status === "current")
        .map((citation) => ({ key: citation.key, block_id: citation.block_id }));
      for (const [key, blockId] of firstSource) {
        if (!citations.some((citation) => citation.key === key)) {
          citations.push({ key, block_id: blockId });
        }
      }
      if (citations.length > MAX_CITATIONS) {
        setAppendError(
          new ApiFailure(
            422,
            "manuscript_citation_limit",
            `追加后会超过 ${MAX_CITATIONS} 个引用键上限，请先在写作工作区精简。`,
          ),
        );
        return;
      }
      const markers = new Set(Array.from(merged.matchAll(CITE), (match) => match[1]));
      if (
        Array.from(markers).some((key) => !citations.some((item) => item.key === key)) ||
        citations.some((item) => !markers.has(item.key))
      ) {
        setAppendError(
          new ApiFailure(
            422,
            "manuscript_citation_unbound",
            "初稿里有引用标记无法绑定到当前原文，未追加。",
          ),
        );
        return;
      }
      const chosen = questions.data?.items.find((item) => item.id === target);
      if (
        !window.confirm(
          `将把这份初稿追加到「${chosen?.question ?? "所选研究问题"}」的稿件并保存为新版本，是否继续？`,
        )
      ) {
        return;
      }
      const saved = await sendJson<{ version_no: number }>(base, "PUT", {
        title: latest?.title ?? result.draft.title,
        outline: latest?.outline ?? "",
        draft: merged,
        plan_version: latest?.plan_version ?? null,
        citations,
        expected_version: latest?.version_no ?? 0,
      });
      setNotice(`已追加到稿件第 ${saved.version_no} 版。`);
    } catch (failure) {
      setAppendError(failure as ApiFailure);
    } finally {
      setAppendBusy(false);
    }
  }

  return (
    <section
      className="panel stack"
      aria-labelledby="related-work-heading"
      data-testid="related-work-panel"
    >
      <h2 id="related-work-heading">相关工作初稿</h2>
      <p className="muted small">
        只使用所选文献、所选维度的矩阵单元格生成初稿。每段都绑定到单元格和原文页码；引用键来自项目里保存的引用键，
        没有时由 DOI 或 arXiv ID 生成。服务端会丢弃无法对应所选单元格或引用键的内容。生成只读，不会写入矩阵；
        追加会通过写作工作区保存为新的稿件版本。
      </p>
      {matrix.loading && <Loading />}
      {matrix.error && <ErrorNotice error={matrix.error} onRetry={matrix.reload} />}
      {matrix.data && available.length < MIN_PAPERS && (
        <div className="empty" data-testid="related-work-empty">
          项目里至少需要两篇有 PDF 版本的文献才能生成相关工作初稿。
        </div>
      )}
      {matrix.data && available.length >= MIN_PAPERS && (
        <div className="stack">
          <fieldset className="stack" style={{ border: "none", padding: 0, margin: 0 }}>
            <legend className="muted small">
              选择文献（已选 {selectedPapers.length} / {MIN_PAPERS}–{MAX_PAPERS} 篇）
            </legend>
            {available.map((row) => (
              <label key={row.paper_id} className="row" style={{ width: "auto" }}>
                <input
                  type="checkbox"
                  data-testid="related-work-paper"
                  style={{ width: "auto" }}
                  checked={selectedPapers.includes(row.paper_id)}
                  disabled={
                    busy || (!selectedPapers.includes(row.paper_id) && selectedPapers.length >= MAX_PAPERS)
                  }
                  onChange={() => togglePaper(row.paper_id)}
                />
                <span>{row.title ?? "（标题未知）"}</span>
              </label>
            ))}
          </fieldset>
          <fieldset className="stack" style={{ border: "none", padding: 0, margin: 0 }}>
            <legend className="muted small">
              选择维度（已选 {selectedDimensions.length} / 最多 {MAX_DIMENSIONS} 个）
            </legend>
            {dimensions.map((dimension) => (
              <label key={dimension.key} className="row" style={{ width: "auto" }}>
                <input
                  type="checkbox"
                  data-testid="related-work-dimension"
                  style={{ width: "auto" }}
                  checked={selectedDimensions.includes(dimension.key)}
                  disabled={
                    busy ||
                    (!selectedDimensions.includes(dimension.key) &&
                      selectedDimensions.length >= MAX_DIMENSIONS)
                  }
                  onChange={() => toggleDimension(dimension.key)}
                />
                <span>{dimension.label}</span>
              </label>
            ))}
          </fieldset>
          <div className="row">
            <button
              className="primary"
              type="button"
              data-testid="related-work-generate"
              disabled={busy || noSelection || selectedDimensions.length === 0}
              onClick={() => void generate()}
            >
              {busy ? "正在生成相关工作…" : "生成相关工作初稿"}
            </button>
            <button type="button" disabled={busy} onClick={() => void matrix.reload()}>
              刷新矩阵
            </button>
          </div>
          {noSelection && (
            <div className="empty" data-testid="related-work-empty">
              请选择至少 {MIN_PAPERS} 篇文献。
            </div>
          )}
        </div>
      )}
      {error && <ErrorNotice error={error} onRetry={noSelection ? undefined : () => void generate()} />}
      {busy && <p className="muted" data-testid="related-work-loading">正在生成相关工作初稿，请稍候…</p>}
      {result?.status === "empty" && (
        <div className="empty" data-testid="related-work-empty">
          {EMPTY_REASON[result.empty_reason ?? ""] ?? "所选矩阵暂时不能生成初稿。"}
        </div>
      )}
      {result?.draft && (
        <>
          <div className="row-between small muted">
            <span data-testid="related-work-mode">
              {result.mode === "model"
                ? `模型合成 · ${result.model ?? "未知模型"}`
                : (result.fallback_reason && FALLBACK[result.fallback_reason]) || "确定性模板组装"}
            </span>
            <span>{result.generated_at ? `生成于 ${formatTime(result.generated_at)}` : ""}</span>
          </div>
          {result.status === "partial" && (
            <p className="muted small" data-testid="related-work-partial">
              部分生成：缺少 {result.missing_cells} 个所选单元格
              {result.unavailable.length > 0 &&
                `；未使用：${result.unavailable
                  .map(
                    (item) =>
                      `${item.paper_title ?? "（标题未知）"}（${
                        UNAVAILABLE_REASON[item.reason] ?? item.reason
                      }）`,
                  )
                  .join("，")}`}
            </p>
          )}
          <div className="stack" data-testid="related-work-result">
            <h3 data-testid="related-work-title">{result.draft.title}</h3>
            {result.draft.sections.map((section, index) => (
              <SectionView
                key={`${index}-${section.heading}`}
                section={section}
                projectId={projectId}
              />
            ))}
            <section data-testid="related-work-references">
              <h3>参考文献</h3>
              <ol className="list">
                {result.draft.references.map((reference) => (
                  <li key={reference.key} className="list-item" data-testid="related-work-reference">
                    <Link
                      href={`/projects/${projectId}/papers/${reference.paper_id}`}
                    >
                      {reference.paper_title ?? "（标题未知）"}
                    </Link>
                    <code>{reference.key}</code>
                    <span className="muted small">
                      {reference.authors.join("，")}
                      {reference.year !== null && ` · ${reference.year}`}
                      {reference.doi && ` · DOI ${reference.doi}`}
                      {reference.arxiv_id && ` · arXiv ${reference.arxiv_id}`}
                    </span>
                    {KEY_SOURCE[reference.key_source] && (
                      <span className="muted small">{KEY_SOURCE[reference.key_source]}</span>
                    )}
                  </li>
                ))}
              </ol>
            </section>
          </div>
          {result.dropped_citations > 0 && (
            <span className="muted small" data-testid="related-work-dropped-citations">
              已移除 {result.dropped_citations} 个无法对应所选文献的引用键。
            </span>
          )}
          {result.dropped_claims > 0 && (
            <span className="muted small" data-testid="related-work-dropped-claims">
              已丢弃 {result.dropped_claims} 段没有所选单元格支持的论断。
            </span>
          )}
          {result.truncated && (
            <span className="muted small" data-testid="related-work-truncated">
              初稿超过长度上限，后半部分已截断。
            </span>
          )}
          {result.usage && (
            <span className="muted small">
              {result.usage.input_tokens !== null && `输入 ${result.usage.input_tokens} token`}
              {result.usage.output_tokens !== null &&
                ` · 输出 ${result.usage.output_tokens} token`}
            </span>
          )}
          <div className="row">
            <button type="button" data-testid="related-work-copy" onClick={() => void copyDraft()}>
              复制初稿
            </button>
            {canWrite && (
              <button
                type="button"
                data-testid="related-work-append"
                disabled={appendBusy || !target}
                onClick={() => void appendDraft()}
              >
                {appendBusy ? "正在追加…" : "追加到稿件"}
              </button>
            )}
          </div>
          {copyError && <p className="muted small" role="alert">{copyError}</p>}
          {canWrite && (
            <div className="stack">
              <label>
                追加到研究问题
                <select
                  data-testid="related-work-append-target"
                  value={target}
                  disabled={appendBusy}
                  onChange={(event) => {
                    setTarget(event.target.value);
                    setAppendError(null);
                    setNotice(null);
                  }}
                >
                  <option value="">选择研究问题</option>
                  {questions.data?.items.map((question) => (
                    <option key={question.id} value={question.id}>
                      {question.question}
                    </option>
                  ))}
                </select>
              </label>
              {questions.error && (
                <ErrorNotice error={questions.error} onRetry={questions.reload} />
              )}
              {questions.data && questions.data.items.length === 0 && (
                <p className="muted small">
                  还没有研究问题。请先在项目页创建研究问题，再回到这里追加。
                </p>
              )}
              <p className="muted small">
                追加前会二次确认；追加会保存为新的稿件版本，不会修改矩阵单元格。
              </p>
            </div>
          )}
          {appendError && (
            <div data-testid="related-work-append-error">
              <ErrorNotice error={appendError} />
            </div>
          )}
          {notice && <p className="muted" role="status" data-testid="related-work-notice">{notice}</p>}
        </>
      )}
    </section>
  );
}
