"use client";

import { useState } from "react";

import { EvidenceList } from "@/components/AskPanel";
import { ErrorNotice } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type { Evidence } from "@/lib/types";

type ReproCategory =
  | "environment"
  | "dataset"
  | "procedure"
  | "hyperparameters"
  | "seeds"
  | "artifacts";

type ReproItem = {
  category: ReproCategory;
  label: string;
  value: string;
  kind: "author_stated" | "inferred";
  supported: boolean;
  quote: string | null;
  evidence: Evidence[];
};

type ReproMissing = {
  category: ReproCategory;
  label: string;
  reason: string;
};

type Reproducibility = {
  version_id: string;
  generated_at: string;
  items: ReproItem[];
  missing: ReproMissing[];
  dropped_items: number;
  dropped_citations: number;
  model: string;
  usage: { input_tokens: number | null; output_tokens: number | null };
};

const GROUPS: { key: ReproCategory; title: string }[] = [
  { key: "environment", title: "运行环境与软硬件" },
  { key: "dataset", title: "数据集获取与预处理" },
  { key: "procedure", title: "训练与评估流程" },
  { key: "hyperparameters", title: "超参数" },
  { key: "seeds", title: "随机种子" },
  { key: "artifacts", title: "代码与制品链接" },
];

const KIND_LABELS = {
  author_stated: "作者陈述",
  inferred: "模型推断",
} as const;

/** A reproducibility guide for one parsed PDF version (specs/047, READ-17). */
export function ReproducibilityPanel({
  projectId,
  paperId,
  versionId,
  canAsk,
  parsed,
}: {
  projectId: string;
  paperId: string;
  versionId: string;
  canAsk: boolean;
  parsed: boolean | null;
}) {
  const [language, setLanguage] = useState<"zh" | "en">("zh");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [result, setResult] = useState<Reproducibility | null>(null);

  async function generate() {
    setBusy(true);
    setError(null);
    try {
      setResult(
        await sendJson<Reproducibility>(
          `/projects/${projectId}/papers/${paperId}/versions/${versionId}/reproducibility`,
          "POST",
          { language },
        ),
      );
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  if (!canAsk) {
    return null;
  }

  // A result belongs to the version it was generated from. Never render it under another one.
  const visible = result && result.version_id === versionId ? result : null;
  const stale = result !== null && result.version_id !== versionId;

  return (
    <div className="stack" data-testid="repro-panel">
      <h2>复现指南</h2>
      {parsed === null && <p className="muted small">正在检查此版本的解析状态…</p>}
      {parsed === false && (
        <div className="notice info" data-testid="repro-unparsed">
          此 PDF 版本尚未解析，无法生成复现指南。请等待解析完成或重新解析。
        </div>
      )}
      {stale && (
        <div className="notice warn" data-testid="repro-stale">
          这份复现指南属于另一个 PDF 版本，已隐藏。请为当前版本重新生成。
        </div>
      )}
      {parsed === true && (
        <>
          <p className="muted small" data-testid="repro-privacy">
            生成时，这个 PDF 版本的解析文本会发送给 Anthropic 的模型服务。结果由模型生成：
            作者陈述都附有可在原文中逐字定位的引用，模型推断单独标注，未找到的参数列在缺失清单里。
          </p>
          <div className="row">
            <select
              aria-label="复现指南语言"
              value={language}
              onChange={(event) => setLanguage(event.target.value as "zh" | "en")}
              style={{ width: "auto" }}
            >
              <option value="zh">中文</option>
              <option value="en">English</option>
            </select>
            <button
              data-testid="repro-generate"
              disabled={busy}
              onClick={() => void generate()}
            >
              {busy ? "生成中…" : "生成复现指南"}
            </button>
          </div>
          {error && (
            <div data-testid="repro-error">
              <ErrorNotice error={error} onRetry={() => void generate()} />
            </div>
          )}
          {visible && (
            <div className="stack" data-testid="repro-result">
              <div className="stack" data-testid="repro-missing">
                <h3>缺失信息清单</h3>
                {visible.missing.length === 0 ? (
                  <div className="empty">模型没有报告缺失项。</div>
                ) : (
                  <ul className="list">
                    {visible.missing.map((entry, index) => (
                      <li
                        className="list-item"
                        key={`${entry.category}:${entry.label}:${index}`}
                        data-testid="repro-missing-item"
                      >
                        <div className="row-between">
                          <strong>{entry.label}</strong>
                          <span className="badge queued">未找到</span>
                        </div>
                        <span className="muted small">{entry.reason}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div className="stack" data-testid="repro-items">
                <h3>复现步骤</h3>
                {visible.items.length === 0 ? (
                  <div className="empty" data-testid="repro-empty">
                    模型没有从原文中提取到可复现的步骤。
                  </div>
                ) : (
                  GROUPS.map(({ key, title }) => {
                    const items = visible.items.filter((item) => item.category === key);
                    if (items.length === 0) return null;
                    return (
                      <div className="stack" key={key} data-testid={`repro-group-${key}`}>
                        <h4 style={{ margin: 0 }}>{title}</h4>
                        {items.map((item, index) => (
                          <div
                            className="list-item"
                            key={`${key}:${index}`}
                            data-testid="repro-item"
                          >
                            <div className="row-between">
                              <strong>{item.label}</strong>
                              <span
                                className={`badge ${
                                  item.kind === "author_stated" ? "succeeded" : "queued"
                                }`}
                                data-testid={
                                  item.kind === "author_stated"
                                    ? "repro-author-stated"
                                    : "repro-inferred"
                                }
                              >
                                {KIND_LABELS[item.kind]}
                              </span>
                            </div>
                            <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{item.value}</p>
                            {item.supported ? (
                              <EvidenceList evidence={item.evidence} projectId={projectId} />
                            ) : (
                              <span className="badge queued" data-testid="repro-unsupported">
                                无出处
                              </span>
                            )}
                          </div>
                        ))}
                      </div>
                    );
                  })
                )}
              </div>
              {visible.dropped_items > 0 && (
                <span className="muted small" data-testid="repro-dropped">
                  模型给出 {visible.dropped_items} 条作者陈述，但引用无法在原文中逐字找到，已舍弃。
                </span>
              )}
              {visible.dropped_citations > 0 && (
                <span className="muted small">
                  模型给出了 {visible.dropped_citations} 个无效的引用编号或引文，已丢弃。
                </span>
              )}
              <span className="muted small">
                模型：{visible.model}
                {visible.usage.input_tokens !== null &&
                  ` · 输入 ${visible.usage.input_tokens} token`}
                {visible.usage.output_tokens !== null &&
                  ` · 输出 ${visible.usage.output_tokens} token`}
              </span>
            </div>
          )}
        </>
      )}
    </div>
  );
}
