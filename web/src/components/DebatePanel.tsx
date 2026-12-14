"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type { Debate, DebateEvidence } from "@/lib/types";

const DISCLAIMER =
  "AI 模拟辩论，非真实同行评审。角色发言由模型基于本项目证据生成，引文经服务端逐字核对；" +
  "结果不构成评审结论，也不代表任何真实评审人。";

function evidenceHref(projectId: string, item: DebateEvidence): string {
  if (item.kind === "paper" && item.paper_id) {
    const query = new URLSearchParams();
    if (item.block_id) query.set("block", item.block_id);
    if (item.version_id) query.set("version", item.version_id);
    const suffix = query.toString();
    return `/projects/${projectId}/papers/${item.paper_id}${suffix ? `?${suffix}` : ""}`;
  }
  return item.kind === "note"
    ? `/projects/${projectId}/planning#notes`
    : `/projects/${projectId}/planning#project-questions`;
}

export function DebatePanel({ projectId }: { projectId: string }) {
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [result, setResult] = useState<Debate | null>(null);

  async function generate() {
    const value = question.trim();
    if (!value) {
      return;
    }
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const debate = await sendJson<Debate>(`/projects/${projectId}/debate`, "POST", {
        question: value,
      });
      setResult(debate);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const emptyContext = error?.code === "no_debate_evidence";
  const counts = result
    ? {
        paper: result.sources.filter((source) => source.kind === "paper").length,
        note: result.sources.filter((source) => source.kind === "note").length,
        claim: result.sources.filter((source) => source.kind === "claim").length,
      }
    : null;

  return (
    <section className="panel stack" aria-label="研究辩论" data-testid="debate-panel">
      <h2>研究辩论</h2>
      <p className="muted small" data-testid="debate-disclaimer">
        {DISCLAIMER}
      </p>
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          void generate();
        }}
      >
        <label className="stack">
          辩论问题
          <textarea
            data-testid="debate-question"
            value={question}
            rows={3}
            maxLength={500}
            disabled={busy}
            placeholder="例如：这个方法在我们的数据上还成立吗？"
            onChange={(event) => {
              setQuestion(event.target.value);
              setError(null);
              setResult(null);
            }}
          />
        </label>
        <div className="row">
          <button
            type="submit"
            className="primary"
            data-testid="debate-submit"
            disabled={busy || question.trim() === ""}
          >
            {busy ? "正在辩论…" : "开始辩论"}
          </button>
          <span className="muted small">{question.length}/500</span>
        </div>
      </form>

      {busy && (
        <div data-testid="debate-loading">
          <Loading label="正在组织多角色辩论…" />
        </div>
      )}
      {error && !emptyContext && (
        <div data-testid="debate-error">
          <ErrorNotice error={error} onRetry={() => void generate()} />
        </div>
      )}
      {emptyContext && (
        <div className="empty" data-testid="debate-empty">
          {error.message}
        </div>
      )}

      {result && result.turns.length === 0 && (
        <p data-testid="debate-empty-result">模型没有返回可用的辩论内容，请重试。</p>
      )}

      {result && result.turns.length > 0 && counts && (
        <div className="stack" data-testid="debate-result" data-turns={result.turns.length}>
          <p className="muted small" data-testid="debate-sources">
            证据池：已解析原文 {counts.paper} 处 · 笔记 {counts.note} 条 · 研究假设{" "}
            {counts.claim} 条，共 {result.sources.length} 条；服务端已逐条核对引文。
          </p>
          <ol className="stack">
            {result.turns.map((turn, index) => (
              <li
                className="list-item stack"
                key={`${turn.role}-${index}`}
                data-testid="debate-turn"
                data-role={turn.role}
              >
                <div className="row-between">
                  <h5 data-testid="debate-turn-role">{turn.role_label}</h5>
                  <span
                    className="badge"
                    data-testid="debate-turn-uncertainty"
                    data-uncertainty={turn.uncertainty}
                  >
                    不确定度：{turn.uncertainty_label}（模型自评）
                  </span>
                </div>
                <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{turn.text}</p>
                <div>
                  <strong>证据</strong>
                  {turn.evidence.length > 0 ? (
                    <ul>
                      {turn.evidence.map((item, itemIndex) => (
                        <li key={`${item.source}-${itemIndex}`}>
                          <Link data-testid="debate-evidence" href={evidenceHref(projectId, item)}>
                            <span>{item.label}</span>：<q>{item.quote}</q>
                          </Link>
                          {item.page_no !== null && (
                            <span className="muted small"> · 第 {item.page_no} 页</span>
                          )}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="muted small">没有可核对的证据。</p>
                  )}
                </div>
                {turn.dropped_evidence > 0 && (
                  <p className="muted small" data-testid="debate-turn-dropped">
                    本回合有 {turn.dropped_evidence} 条引文未能在来源中逐字核对，已丢弃。
                  </p>
                )}
                {turn.open_questions.length > 0 && (
                  <div data-testid="debate-open-questions">
                    <strong>仍待确认</strong>
                    <ul>
                      {turn.open_questions.map((item, itemIndex) => (
                        <li key={itemIndex}>{item}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </li>
            ))}
          </ol>
          {result.dropped_turns > 0 && (
            <p className="notice warn" data-testid="debate-dropped-turns">
              有 {result.dropped_turns} 个角色的发言因没有可核对的证据被整段舍弃。
            </p>
          )}
          {result.dropped_evidence > 0 && (
            <p className="muted small" data-testid="debate-dropped">
              共丢弃 {result.dropped_evidence} 条无法核对的引文。
            </p>
          )}
          {result.warnings.length > 0 && (
            <ul className="muted small" data-testid="debate-warnings">
              {result.warnings.map((warning, index) => (
                <li key={index}>{warning}</li>
              ))}
            </ul>
          )}
          <p className="muted small">
            模型：{result.model}（输入 {result.usage.input_tokens ?? "未知"} / 输出{" "}
            {result.usage.output_tokens ?? "未知"} tokens）
          </p>
        </div>
      )}
    </section>
  );
}
