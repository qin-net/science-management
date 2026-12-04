"use client";

import { useState } from "react";

import { EvidenceList } from "@/components/AskPanel";
import { ErrorNotice, Loading } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type { Evidence, PaperCode } from "@/lib/types";

function download(code: string, filename: string) {
  const blob = new Blob([code], { type: "text/x-python;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename || "method.py";
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/** Paper-to-Code (specs/extra-paper-code.md, EXTRA-06). The server verifies every quote and the
 * code is a non-executed sketch: the label and the disclaimer are never optional. */
export function PaperCodePanel({
  projectId,
  paperId,
  versionId,
  canAsk,
  selectedBlockIds,
  onLocate,
}: {
  projectId: string;
  paperId: string;
  versionId: string;
  canAsk: boolean;
  selectedBlockIds: string[];
  onLocate?: (evidence: Evidence) => boolean;
}) {
  const [notesLanguage, setNotesLanguage] = useState<"zh" | "en">("zh");
  const [useSelection, setUseSelection] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [copyNote, setCopyNote] = useState<string | null>(null);
  const [result, setResult] = useState<PaperCode | null>(null);

  const scope = useSelection && selectedBlockIds.length > 0 ? selectedBlockIds : undefined;

  async function generate(refresh = false) {
    setBusy(true);
    setError(null);
    setCopyNote(null);
    if (!refresh) {
      setResult(null);
    }
    try {
      let hit = false;
      let generatedAt: string | null = null;
      const generated = await sendJson<PaperCode>(
        `/projects/${projectId}/papers/${paperId}/code`,
        "POST",
        { code_language: "python", notes_language: notesLanguage, block_ids: scope, refresh },
        (headers) => {
          hit = headers.get("X-Paper-Code-Cache") === "hit";
          generatedAt = headers.get("X-Paper-Code-Generated-At");
        },
      );
      setResult({
        ...generated,
        cached: generated.cached || hit,
        generated_at: generated.generated_at || generatedAt || "",
      });
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function copy(code: string) {
    try {
      await navigator.clipboard.writeText(code);
      setCopyNote("已复制代码");
    } catch {
      setCopyNote("复制失败，请手动选择代码");
    }
  }

  if (!canAsk) {
    return null;
  }

  // A result belongs to the version it was generated from. Never render it under another one.
  const visible = result && result.version_id === versionId ? result : null;
  const stale = result !== null && result.version_id !== versionId;

  return (
    <div className="stack" data-testid="paper-code-panel">
      <h2>论文转代码</h2>
      <p className="muted small" data-testid="paper-code-disclaimer">
        <strong data-testid="paper-code-ai-label">AI 生成代码，需人工核验</strong>
        。生成时，这篇文献的解析文本会发送给 Anthropic 的模型服务并使用额度。代码只是可运行的
        <strong>草稿</strong>，服务器不会执行它，也不代表已经复现论文结果；每条实现依据都附带可在
        原文中逐字定位的引文，补全假设单独列出。
      </p>
      {selectedBlockIds.length > 0 && (
        <label className="muted small" data-testid="paper-code-scope">
          <input
            type="checkbox"
            checked={useSelection}
            onChange={(event) => setUseSelection(event.target.checked)}
          />{" "}
          仅使用选中的 {selectedBlockIds.length} 个文本块
        </label>
      )}
      <div className="row">
        <select
          aria-label="代码说明语言"
          value={notesLanguage}
          onChange={(event) => setNotesLanguage(event.target.value as "zh" | "en")}
          style={{ width: "auto" }}
        >
          <option value="zh">中文说明</option>
          <option value="en">English notes</option>
        </select>
        <button data-testid="paper-code-generate" disabled={busy} onClick={() => void generate()}>
          {busy ? "生成中…" : "生成代码草稿"}
        </button>
        {result && (
          <button
            data-testid="paper-code-refresh"
            disabled={busy}
            onClick={() => void generate(true)}
          >
            重新生成
          </button>
        )}
      </div>
      {busy && (
        <div data-testid="paper-code-loading">
          <Loading />
        </div>
      )}
      {error && (
        <div data-testid="paper-code-error">
          <ErrorNotice error={error} onRetry={() => void generate()} />
        </div>
      )}
      {stale && (
        <div className="notice warn" data-testid="paper-code-stale">
          这份代码草稿属于另一个 PDF 版本，已隐藏。请为当前版本重新生成。
        </div>
      )}
      {visible && (
        <div className="stack" data-testid="paper-code-result">
          <p className="muted small" data-testid="paper-code-coverage">
            {visible.coverage}
            {visible.cached ? " · 已读取缓存" : ""}
          </p>
          <p className="muted small" data-testid="paper-code-meta">
            版本 v{visible.version_no} · 解析指纹 {visible.parse_fingerprint.slice(0, 12)}… · 提示 v
            {visible.prompt_version} · 模型 {visible.model_settings}
            {visible.generated_at && ` · 生成于 ${new Date(visible.generated_at).toLocaleString()}`}
          </p>
          {visible.not_found || !visible.code ? (
            <div className="empty" data-testid="paper-code-not-found">
              未找到：模型没有给出可运行的代码草稿。可以重试，或只选中描述方法的文本块再生成。
            </div>
          ) : (
            <>
              <span className="badge queued" data-testid="paper-code-label">
                AI 生成代码，需人工核验
              </span>
              {visible.summary && (
                <p style={{ margin: 0, whiteSpace: "pre-wrap" }} data-testid="paper-code-summary">
                  {visible.summary}
                </p>
              )}
              <div className="row-between">
                <strong data-testid="paper-code-filename">{visible.filename}</strong>
                <div className="row">
                  <button
                    type="button"
                    data-testid="paper-code-copy"
                    onClick={() => void copy(visible.code ?? "")}
                  >
                    复制代码
                  </button>
                  <button
                    type="button"
                    data-testid="paper-code-download"
                    onClick={() => download(visible.code ?? "", visible.filename)}
                  >
                    下载 .py
                  </button>
                </div>
              </div>
              {copyNote && (
                <span className="muted small" data-testid="paper-code-copy-note">
                  {copyNote}
                </span>
              )}
              <pre data-testid="paper-code-source">
                <code data-testid="paper-code-block">{visible.code}</code>
              </pre>
              {visible.truncated && (
                <span className="notice warn small" data-testid="paper-code-truncated">
                  代码草稿超过长度上限，已截断；请缩小选中文本块后重试。
                </span>
              )}
              <div className="stack" data-testid="paper-code-grounding">
                <h3>原文依据（逐字核验）</h3>
                {visible.grounded_details.map((item, index) => (
                  <div className="list-item" key={`detail-${index}`} data-testid="paper-code-detail">
                    <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{item.detail}</p>
                    <EvidenceList
                      evidence={item.evidence}
                      projectId={projectId}
                      onLocate={onLocate}
                    />
                  </div>
                ))}
              </div>
              {visible.dependencies.length > 0 && (
                <div className="stack" data-testid="paper-code-dependencies">
                  <h3>依赖声明（需人工确认）</h3>
                  <ul className="list">
                    {visible.dependencies.map((dependency) => (
                      <li className="list-item" key={dependency} data-testid="paper-code-dependency">
                        <code>{dependency}</code>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {visible.assumptions.length > 0 && (
                <div className="stack" data-testid="paper-code-assumptions">
                  <h3>补全假设（不是原文）</h3>
                  <ul className="list">
                    {visible.assumptions.map((assumption) => (
                      <li
                        className="list-item"
                        key={assumption}
                        data-testid="paper-code-assumption"
                      >
                        <span className="badge queued">假设</span> {assumption}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <div className="stack" data-testid="paper-code-results">
                <h3>论文中可核验的结果</h3>
                {visible.reported_results.length === 0 ? (
                  <div className="empty" data-testid="paper-code-results-empty">
                    未找到可核验的实验结果；这份代码草稿不包含已复现的指标。
                  </div>
                ) : (
                  visible.reported_results.map((item, index) => (
                    <div className="list-item" key={`result-${index}`} data-testid="paper-code-result-item">
                      <strong>
                        {item.name}: {item.value}
                      </strong>
                      <EvidenceList
                        evidence={item.evidence}
                        projectId={projectId}
                        onLocate={onLocate}
                      />
                    </div>
                  ))
                )}
              </div>
              {(visible.dropped_details > 0 ||
                visible.dropped_citations > 0 ||
                visible.dropped_results > 0) && (
                <span className="muted small" data-testid="paper-code-dropped">
                  已舍弃 {visible.dropped_details} 条无法逐字核对的说明、
                  {visible.dropped_citations} 个无效块号和 {visible.dropped_results} 条无法核验的结果。
                </span>
              )}
              {visible.warnings.length > 0 && (
                <div className="stack" data-testid="paper-code-warnings">
                  {visible.warnings.map((warning) => (
                    <span className="notice warn small" key={warning}>
                      {warning}
                    </span>
                  ))}
                </div>
              )}
              <span className="muted small">
                {visible.usage.input_tokens !== null &&
                  `输入 ${visible.usage.input_tokens} token`}
                {visible.usage.output_tokens !== null &&
                  ` · 输出 ${visible.usage.output_tokens} token`}
              </span>
            </>
          )}
        </div>
      )}
    </div>
  );
}
