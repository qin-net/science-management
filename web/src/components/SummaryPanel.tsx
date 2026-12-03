"use client";

import { useState } from "react";

import { AnswerView } from "@/components/AskPanel";
import { ErrorNotice } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type { Answer } from "@/lib/types";

/** The note text: one line per paragraph, pages after the claim, unsupported ones flagged. */
export function summaryToNote(answer: Answer): string {
  const lines = ["核心贡献总结（模型生成，请核对原文）"];
  const versions = new Set(answer.segments.flatMap(
    (segment) => segment.evidence.map((evidence) => evidence.version_id),
  ));
  if (versions.size) {
    lines.push(`原文 PDF 版本 ID：${[...versions].join("、")}`);
  }
  for (const segment of answer.segments) {
    if (!segment.supported) {
      lines.push(`【无出处】${segment.text}`);
      continue;
    }
    const pages = [...new Set(segment.evidence.map((item) => item.page_no))].sort((a, b) => a - b);
    lines.push(`${segment.text}（第 ${pages.join("、")} 页）`);
  }
  return lines.join("\n");
}

export function SummaryPanel({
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
  const [result, setResult] = useState<{
    answer: Answer;
    language: "zh" | "en";
    hit: boolean;
    generatedAt: string | null;
  } | null>(null);
  const [saved, setSaved] = useState(false);
  const answer = result?.answer;

  async function generate(refresh = false) {
    setBusy(true);
    setError(null);
    if (!refresh) {
      setResult(null);
      setSaved(false);
    }
    try {
      let hit = false;
      let generatedAt: string | null = null;
      const generated = await sendJson<Answer>(
        `/projects/${projectId}/papers/${paperId}/summary`,
        "POST",
        { language, refresh },
        (headers) => {
          hit = headers.get("X-Summary-Cache") === "hit";
          generatedAt = headers.get("X-Summary-Generated-At");
        },
      );
      setResult({ answer: generated, language, hit, generatedAt });
      setSaved(false);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    if (!answer) {
      return;
    }
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/notes`, "POST", {
        body: summaryToNote(answer),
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
  return (
    <div className="stack" data-testid="summary-panel">
      <h2>核心贡献总结</h2>
      <p className="muted small" data-testid="summary-privacy">
        生成新总结会把所选解析文本发送给 Anthropic 的模型服务并使用模型额度。请对照原文核对。
      </p>
      <div className="row">
        <select
          aria-label="总结语言"
          value={language}
          onChange={(event) => setLanguage(event.target.value as "zh" | "en")}
          style={{ width: "auto" }}
        >
          <option value="zh">中文</option>
          <option value="en">English</option>
        </select>
        <button data-testid="summary-generate" disabled={busy} onClick={() => void generate()}>
          {busy ? "生成中…" : "生成核心贡献总结"}
        </button>
        {result?.language === language && (
          <button
            data-testid="summary-refresh"
            disabled={busy}
            onClick={() => void generate(true)}
          >
            重新生成
          </button>
        )}
      </div>
      {error && (
        <div data-testid="summary-error">
          <ErrorNotice error={error} />
        </div>
      )}
      {result && (
        <div data-testid="summary-result">
          {result.generatedAt && (
            <p className="muted small" role="status">
              {result.hit ? "已读取缓存 · " : ""}
              生成于 {new Date(result.generatedAt).toLocaleString()}
            </p>
          )}
          <AnswerView answer={result.answer} projectId={projectId} />
          {result.answer.segments.length > 0 && canWrite && (
            <div className="row">
              <button data-testid="summary-save" disabled={saved || busy} onClick={() => void save()}>
                {saved ? "已存为笔记" : "存为笔记"}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
