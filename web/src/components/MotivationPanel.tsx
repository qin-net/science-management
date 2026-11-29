"use client";

import { useState } from "react";

import { EvidenceList } from "@/components/AskPanel";
import { ErrorNotice } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type { AnswerSegment, Motivation } from "@/lib/types";

function pages(segment: AnswerSegment): string {
  const numbers = [...new Set(segment.evidence.map((item) => item.page_no))];
  return numbers.sort((a, b) => a - b).join("、");
}

/** The note text: every line says whose claim it is, so the two kinds stay apart once saved. */
export function motivationToNote(motivation: Motivation): string {
  const lines = ["研究动机分析（模型生成，请核对原文）"];
  for (const segment of motivation.author_statements) {
    lines.push(`【作者陈述】${segment.text}（第 ${pages(segment)} 页）`);
  }
  for (const segment of motivation.interpretations) {
    lines.push(
      segment.supported
        ? `【模型解释】${segment.text}（第 ${pages(segment)} 页）`
        : `【模型解释·无出处】${segment.text}`,
    );
  }
  return lines.join("\n");
}

export function MotivationPanel({
  projectId,
  paperId,
  canAsk,
  canWrite,
  onSaved,
}: {
  projectId: string;
  paperId: string;
  canAsk: boolean;
  canWrite: boolean;
  onSaved: () => void;
}) {
  const [language, setLanguage] = useState<"zh" | "en">("zh");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [result, setResult] = useState<Motivation | null>(null);
  const [saved, setSaved] = useState(false);

  async function generate() {
    setBusy(true);
    setError(null);
    setResult(null);
    setSaved(false);
    try {
      setResult(
        await sendJson<Motivation>(`/projects/${projectId}/papers/${paperId}/motivation`, "POST", {
          language,
        }),
      );
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    if (!result) {
      return;
    }
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/notes`, "POST", {
        body: motivationToNote(result),
        paper_id: paperId,
      });
      setSaved(true);
      onSaved();
    } catch (failure) {
      setError(failure as ApiFailure);
    }
  }

  if (!canAsk) {
    return null;
  }
  const hasContent =
    result !== null && result.author_statements.length + result.interpretations.length > 0;
  return (
    <div className="stack" data-testid="motivation-panel">
      <h2>研究动机分析</h2>
      <p className="muted small" data-testid="motivation-privacy">
        生成时，这篇文献的全部解析文本会发送给 Anthropic 的模型服务。内容由模型生成，
        作者陈述也请对照下方原文核对。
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
        <button data-testid="motivation-generate" disabled={busy} onClick={() => void generate()}>
          {busy ? "分析中…" : "分析研究动机"}
        </button>
      </div>
      {error && (
        <div data-testid="motivation-error">
          <ErrorNotice error={error} />
        </div>
      )}
      {result && (
        <div className="stack" data-testid="motivation-result">
          <div className="stack" data-testid="motivation-authors">
            <h3>作者陈述</h3>
            {result.author_statements.length === 0 && (
              <div className="empty">模型没有找到作者对动机的明确陈述</div>
            )}
            {result.author_statements.map((segment, index) => (
              <div className="list-item" key={index} data-testid="motivation-statement">
                <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{segment.text}</p>
                <EvidenceList evidence={segment.evidence} projectId={projectId} />
              </div>
            ))}
            {result.dropped_statements > 0 && (
              <span className="muted small" data-testid="motivation-dropped">
                模型另给出 {result.dropped_statements} 条作者陈述，但找不到原文，已舍弃。
              </span>
            )}
          </div>
          <div className="stack" data-testid="motivation-interpretations">
            <h3>模型解释（不是作者原话）</h3>
            {result.interpretations.length === 0 && <div className="empty">模型没有给出解释</div>}
            {result.interpretations.map((segment, index) => (
              <div className="list-item" key={index} data-testid="motivation-interpretation">
                <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{segment.text}</p>
                {segment.supported ? (
                  <details>
                    <summary>依据（{segment.evidence.length} 处原文）</summary>
                    <EvidenceList evidence={segment.evidence} projectId={projectId} />
                  </details>
                ) : (
                  <span className="badge queued" data-testid="motivation-unsupported">
                    无出处
                  </span>
                )}
              </div>
            ))}
          </div>
          {!hasContent && (
            <p className="notice info small" data-testid="motivation-empty">
              这次什么都没有返回。可能文中确实没写动机，也可能是模型这次没有作答（实测同一篇文献出现过一次），可以再生成一次。
            </p>
          )}
          {result.dropped_citations > 0 && (
            <span className="muted small">
              模型给出了 {result.dropped_citations} 个无效的出处编号，已丢弃。
            </span>
          )}
          <span className="muted small">
            模型：{result.model}
            {result.usage.input_tokens !== null && ` · 输入 ${result.usage.input_tokens} token`}
            {result.usage.output_tokens !== null && ` · 输出 ${result.usage.output_tokens} token`}
          </span>
          {hasContent && canWrite && (
            <div className="row">
              <button data-testid="motivation-save" disabled={saved} onClick={() => void save()}>
                {saved ? "已存为笔记" : "存为笔记"}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
