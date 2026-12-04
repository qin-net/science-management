"use client";

import Link from "next/link";
import { useState } from "react";

import { EvidenceList } from "@/components/AskPanel";
import { ErrorNotice, Loading } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type { Evidence, LimitationItem, Limitations } from "@/lib/types";

function evidenceHref(projectId: string, item: Evidence): string {
  return `/projects/${projectId}/papers/${item.paper_id}?${new URLSearchParams({
    block: item.block_id,
    version: item.version_id,
    ...(item.range ? { start: String(item.range[0]), end: String(item.range[1]) } : {}),
  })}`;
}

function pages(item: LimitationItem): string {
  const numbers = [...new Set(item.evidence.map((evidence) => evidence.page_no))];
  return numbers.sort((a, b) => a - b).join("、");
}

/** The quote is the author's words; clicking it jumps to that block through the reader. */
function Quote({
  projectId,
  item,
  onLocate,
}: {
  projectId: string;
  item: LimitationItem;
  onLocate?: (evidence: Evidence) => boolean;
}) {
  if (!item.quote) {
    return null;
  }
  // Prefer the block the quote actually came from; the server verified it is one of these.
  const target = item.evidence.find((evidence) => evidence.text.includes(item.quote ?? ""));
  if (!target) {
    return <blockquote data-testid="limitations-quote">{item.quote}</blockquote>;
  }
  return (
    <Link
      className="limitations-quote"
      data-testid="limitations-quote"
      href={evidenceHref(projectId, target)}
      onNavigate={(event) => {
        if (onLocate?.(target)) {
          event.preventDefault();
        }
      }}
    >
      {item.quote}
    </Link>
  );
}

function Item({
  projectId,
  item,
  testId,
  inference,
  onLocate,
}: {
  projectId: string;
  item: LimitationItem;
  testId: string;
  inference: boolean;
  onLocate?: (evidence: Evidence) => boolean;
}) {
  return (
    <div className="list-item" data-testid={testId}>
      {inference && (
        <span className="badge queued" data-testid="limitations-inferred-badge">
          AI 推断，不是作者原话
        </span>
      )}
      <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{item.text}</p>
      <Quote projectId={projectId} item={item} onLocate={onLocate} />
      {item.quote && <span className="muted small">第 {pages(item)} 页 · 点击引文回到原文</span>}
      {(() => {
        const rest = item.quote
          ? item.evidence.filter((evidence) => !evidence.text.includes(item.quote ?? ""))
          : item.evidence;
        return rest.length > 0 ? (
          <EvidenceList evidence={rest} projectId={projectId} onLocate={onLocate} />
        ) : null;
      })()}
    </div>
  );
}

export function LimitationsPanel({
  projectId,
  paperId,
  canAsk,
  onLocate,
}: {
  projectId: string;
  paperId: string;
  canAsk: boolean;
  onLocate?: (evidence: Evidence) => boolean;
}) {
  const [language, setLanguage] = useState<"zh" | "en">("zh");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [result, setResult] = useState<Limitations | null>(null);

  async function generate(refresh = false) {
    setBusy(true);
    setError(null);
    if (!refresh) {
      setResult(null);
    }
    try {
      let hit = false;
      let generatedAt: string | null = null;
      const generated = await sendJson<Limitations>(
        `/projects/${projectId}/papers/${paperId}/limitations`,
        "POST",
        { language, refresh },
        (headers) => {
          hit = headers.get("X-Limitations-Cache") === "hit";
          generatedAt = headers.get("X-Limitations-Generated-At");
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

  if (!canAsk) {
    return null;
  }
  const empty =
    result !== null && result.author_stated.length === 0 && result.model_inferred.length === 0;
  return (
    <div className="stack" data-testid="limitations-panel">
      <h2>局限与方向</h2>
      <p className="muted small" data-testid="limitations-disclaimer">
        生成时，这篇文献的解析文本会发送给 Anthropic 的模型服务并使用模型额度。
        <strong>作者陈述</strong>是作者明确写下的内容，附有逐字引文，可直接回到原文核对；
        <strong>AI 推断</strong>是模型根据原文提出的方向，不是作者原话。
      </p>
      <div className="row">
        <select
          aria-label="分析语言"
          value={language}
          onChange={(event) => setLanguage(event.target.value as "zh" | "en")}
          style={{ width: "auto" }}
        >
          <option value="zh">中文</option>
          <option value="en">English</option>
        </select>
        <button
          data-testid="limitations-generate"
          disabled={busy}
          onClick={() => void generate()}
        >
          {busy ? "分析中…" : "分析局限与方向"}
        </button>
        {result && (
          <button
            data-testid="limitations-refresh"
            disabled={busy}
            onClick={() => void generate(true)}
          >
            重新生成
          </button>
        )}
      </div>
      {busy && (
        <div data-testid="limitations-loading">
          <Loading />
        </div>
      )}
      {error && (
        <div data-testid="limitations-error">
          <ErrorNotice error={error} />
        </div>
      )}
      {result && (
        <div className="stack" data-testid="limitations-result">
          <p className="muted small" data-testid="limitations-coverage">
            {result.coverage}
            {result.cached ? " · 已读取缓存" : ""}
          </p>
          <p className="muted small" data-testid="limitations-meta">
            版本 v{result.version_no} · 解析指纹 {result.parse_fingerprint.slice(0, 12)}… · 提示 v
            {result.prompt_version} · 模型 {result.model_settings}
            {result.generated_at &&
              ` · 生成于 ${new Date(result.generated_at).toLocaleString()}`}
          </p>
          <div className="stack" data-testid="limitations-author">
            <h3>作者陈述</h3>
            {result.author_stated_not_found && (
              <div className="empty" data-testid="limitations-author-not-found">
                未找到：作者没有明确陈述局限或方向。
              </div>
            )}
            {result.author_stated.map((item, index) => (
              <Item
                key={`author-${index}`}
                projectId={projectId}
                item={item}
                testId="limitations-author-item"
                inference={false}
                onLocate={onLocate}
              />
            ))}
          </div>
          <div className="stack" data-testid="limitations-inferred">
            <h3>AI 推断（不是作者原话）</h3>
            {result.model_inferred_not_found && (
              <div className="empty" data-testid="limitations-inferred-not-found">
                未找到：模型没有给出可推断的方向。
              </div>
            )}
            {result.model_inferred.map((item, index) => (
              <Item
                key={`inferred-${index}`}
                projectId={projectId}
                item={item}
                testId="limitations-inferred-item"
                inference
                onLocate={onLocate}
              />
            ))}
          </div>
          {empty && (
            <p className="notice info small" data-testid="limitations-empty">
              这次两组都没有内容。可能文中确实没写，也可能是模型这次没有作答，可以再生成一次。
            </p>
          )}
          {result.warnings.length > 0 && (
            <div className="stack" data-testid="limitations-warnings">
              {result.warnings.map((warning) => (
                <span className="notice warn small" key={warning}>
                  {warning}
                </span>
              ))}
            </div>
          )}
          <span className="muted small">
            {result.usage.input_tokens !== null && `输入 ${result.usage.input_tokens} token`}
            {result.usage.output_tokens !== null &&
              ` · 输出 ${result.usage.output_tokens} token`}
          </span>
        </div>
      )}
    </div>
  );
}
