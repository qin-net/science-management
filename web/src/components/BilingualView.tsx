"use client";

import { useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { BilingualResult, GlossaryLanguage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const PAGE_SIZE = 500;

/** Loads every window of the version payload so the side-by-side view is the whole text. */
async function loadAll(
  base: string,
  language: GlossaryLanguage,
  signal: AbortSignal,
): Promise<BilingualResult> {
  const page = (offset: number) =>
    api<BilingualResult>(
      `${base}/bilingual?language=${language}&offset=${offset}&limit=${PAGE_SIZE}`,
      { signal },
    );
  const first = await page(0);
  const items = [...first.items];
  while (items.length < first.total) {
    if (signal.aborted) throw new DOMException("aborted", "AbortError");
    const next = await page(items.length);
    if (next.items.length === 0) break;
    items.push(...next.items);
  }
  return { ...first, items };
}

/** Version-level 原文 / 译文 columns, one row per parsed block. A missing translation is shown
 * as missing; the view never fills it in. */
export function BilingualView({
  base,
  language,
  canTranslate,
  onLanguage,
}: {
  base: string;
  language: GlossaryLanguage;
  canTranslate: boolean;
  onLanguage: (language: GlossaryLanguage) => void;
}) {
  const result = useResource<BilingualResult>(
    (signal) => loadAll(base, language, signal),
    `${base}:${language}`,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [outcome, setOutcome] = useState<{ missing: number; model: string | null } | null>(
    null,
  );

  const data = result.data;
  const progress = data?.progress;
  const pending = (progress?.untranslated ?? 0) + (progress?.stale ?? 0);

  async function generate() {
    setBusy(true);
    setError(null);
    setOutcome(null);
    try {
      const out = await sendJson<BilingualResult>(`${base}/bilingual`, "POST", { language });
      setOutcome({ missing: out.missing.length, model: out.model });
      await result.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack" data-testid="bilingual-view" style={{ width: "100%", maxWidth: 980 }}>
      <div className="row-between">
        <h2>全文双语对照</h2>
        <select
          aria-label="对照译文语言"
          data-testid="bilingual-language"
          value={language}
          onChange={(event) => {
            setOutcome(null);
            setError(null);
            onLanguage(event.target.value as GlossaryLanguage);
          }}
          style={{ width: "auto" }}
        >
          <option value="zh">中文</option>
          <option value="en">English</option>
        </select>
      </div>
      {progress && (
        <p className="muted small" data-testid="bilingual-progress">
          共 {progress.blocks} 块，可翻译 {progress.translatable} 块；已译 {progress.current} 块
          {progress.stale > 0 ? `，术语过时 ${progress.stale} 块` : ""}
          {progress.untranslated > 0 ? `，未译 ${progress.untranslated} 块` : ""}
          {progress.no_text > 0 ? `，无文本 ${progress.no_text} 块` : ""}
        </p>
      )}
      {canTranslate && (
        <p className="muted small" data-testid="bilingual-privacy">
          生成译文时，这些文本块的原文会发送给 Anthropic 的模型服务。译文由模型生成，请对照原文核对。
        </p>
      )}
      {canTranslate && data?.parsed && (
        <div className="row">
          <button
            data-testid="bilingual-generate"
            disabled={busy || pending === 0}
            onClick={() => void generate()}
          >
            {busy ? "生成中…" : pending > 0 ? `生成缺失译文（${pending} 块）` : "译文已齐全"}
          </button>
        </div>
      )}
      {data?.parsed && !data.complete && progress && progress.translatable > 0 && (
        <p className="notice info small" data-testid="bilingual-partial">
          还有 {progress.untranslated} 块没有译文、{progress.stale} 块因术语表变化而过时，
          每次生成一批，可再点一次继续。
        </p>
      )}
      {outcome && outcome.missing > 0 && (
        <p className="notice warn small" data-testid="bilingual-missing">
          这一批有 {outcome.missing} 块模型没有给出可用译文，可以再点一次重试。
        </p>
      )}
      {result.loading && <Loading label="正在读取双语对照…" />}
      {result.error && <ErrorNotice error={result.error} onRetry={result.reload} />}
      {error && (
        <div data-testid="bilingual-error">
          <ErrorNotice error={error} />
        </div>
      )}
      {data && !data.parsed && (
        <div className="empty" data-testid="bilingual-unavailable">
          这个版本还没有解析结果，无法按块对照。
        </div>
      )}
      {data?.parsed && data.total === 0 && (
        <div className="empty" data-testid="bilingual-empty">
          这个版本没有可提取的文本（可能是扫描件），无法生成双语对照。
        </div>
      )}
      {data?.parsed && data.items.length > 0 && (
        <div style={{ overflowX: "auto" }}>
          <table
            data-testid="bilingual-table"
            style={{ width: "100%", borderCollapse: "collapse", fontSize: 13, lineHeight: 1.5 }}
          >
            <caption className="muted small" style={{ textAlign: "left", paddingBottom: 6 }}>
              原文与机器译文按解析出的文本块对齐；缺失的译文显示为「未翻译」，不会补写。
            </caption>
            <thead>
              <tr>
                <th scope="col" style={{ textAlign: "left", width: 56 }}>
                  位置
                </th>
                <th scope="col" style={{ textAlign: "left", width: "50%" }}>
                  原文
                </th>
                <th scope="col" style={{ textAlign: "left" }}>
                  译文
                </th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((block) => (
                <tr
                  key={block.block_id}
                  data-testid="bilingual-block"
                  data-block-id={block.block_id}
                  data-state={block.state}
                  style={{ borderTop: "1px solid var(--line)", verticalAlign: "top" }}
                >
                  <td className="muted small" style={{ padding: "6px 8px", whiteSpace: "nowrap" }}>
                    第 {block.page_no} 页
                  </td>
                  <td
                    data-testid="bilingual-source"
                    style={{ padding: "6px 8px", whiteSpace: "pre-wrap" }}
                  >
                    {block.source || <span className="muted">（空白块）</span>}
                  </td>
                  <td
                    data-testid="bilingual-translation"
                    style={{ padding: "6px 8px", whiteSpace: "pre-wrap" }}
                  >
                    {block.state === "no_text" ? (
                      <span className="muted" data-testid="bilingual-no-text">
                        无可翻译文本
                      </span>
                    ) : block.translation ? (
                      <>
                        {block.translation}
                        {block.stale && (
                          <span className="muted small" data-testid="bilingual-stale">
                            {" "}
                            · 术语表已变，可重新生成
                          </span>
                        )}
                      </>
                    ) : (
                      <span className="muted" data-testid="bilingual-untranslated">
                        未翻译
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
