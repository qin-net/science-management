"use client";

import { useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";

type Persona = "innovation" | "method" | "experiment" | "writing" | "ethics";
type Severity = "blocking" | "major" | "minor" | "none";
type Recommendation = "reject" | "major_revision" | "minor_revision" | "accept";
type Anchor = { section_id: string; section_title: string; quote: string };
type Reviewer = {
  persona: Persona; persona_label: string; summary: string;
  strengths: string[]; weaknesses: string[]; questions: string[];
  severity: Severity; anchors: Anchor[]; dropped_anchors: number;
};
type Section = { id: string; title: string; characters: number };
type Committee = {
  manuscript_id: string; version_no: number; sections: Section[];
  reviewers: Reviewer[]; severity_counts: Record<Severity, number>;
  disagreement: boolean; recommendation: Recommendation;
  model: string; usage: { input_tokens: number | null; output_tokens: number | null };
};

const PERSONAS: { id: Persona; label: string }[] = [
  { id: "innovation", label: "创新性" },
  { id: "method", label: "方法严谨性" },
  { id: "experiment", label: "实验充分性" },
  { id: "writing", label: "写作表达" },
  { id: "ethics", label: "伦理/可复现性" },
];
const SEVERITY: Record<Severity, string> = {
  blocking: "阻断", major: "重大", minor: "轻微", none: "无",
};
const RECOMMENDATION: Record<Recommendation, string> = {
  reject: "拒稿", major_revision: "大修", minor_revision: "小修", accept: "接受",
};

function Lists({ reviewer }: { reviewer: Reviewer }) {
  return <div className="stack">
    <div><strong>优点</strong>
      {reviewer.strengths.length
        ? <ul>{reviewer.strengths.map((item, index) => <li key={index}>{item}</li>)}</ul>
        : <p className="muted small">未列出优点。</p>}
    </div>
    <div><strong>不足</strong>
      {reviewer.weaknesses.length
        ? <ul>{reviewer.weaknesses.map((item, index) => <li key={index}>{item}</li>)}</ul>
        : <p className="muted small">未列出不足。</p>}
    </div>
    <div><strong>具体问题</strong>
      {reviewer.questions.length
        ? <ul>{reviewer.questions.map((item, index) => <li key={index}>{item}</li>)}</ul>
        : <p className="muted small">未提出具体问题。</p>}
    </div>
  </div>;
}

function Anchors({ anchors }: { anchors: Anchor[] }) {
  return <div>
    <strong>稿件锚点</strong>
    {anchors.length
      ? <ul>{anchors.map((anchor, index) => (
        <li key={`${anchor.section_id}-${index}`} data-testid="reviewer-anchor">
          <span>{anchor.section_title}</span>：<q>{anchor.quote}</q>
        </li>
      ))}</ul>
      : <p className="muted small">没有能在本版本中核对的锚点。</p>}
  </div>;
}

export function MockReview({ base, version }: { base: string; version: number | null }) {
  const [selected, setSelected] = useState<Persona[]>(PERSONAS.map((item) => item.id));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [result, setResult] = useState<Committee | null>(null);
  const [emptyResult, setEmptyResult] = useState(false);

  async function generate() {
    if (version === null || selected.length === 0) {
      return;
    }
    setBusy(true);
    setError(null);
    setResult(null);
    setEmptyResult(false);
    try {
      const committee = await sendJson<Committee>(`${base}/mock-review`, "POST", {
        version,
        reviewers: selected,
      });
      setResult(committee);
      setEmptyResult(committee.reviewers.length === 0);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="stack" aria-label="模拟审稿委员会" data-testid="mock-review-panel">
      <h4>模拟审稿委员会</h4>
      <p className="muted small" data-testid="mock-review-privacy">
        生成时，所选稿件版本的大纲与草稿会发送给 Anthropic 的模型服务。结果是 AI 模拟意见，
        不是真实审稿结论，也不会写回稿件；切换稿件版本会清空当前结果。
      </p>
      {version === null ? <p data-testid="mock-review-empty">还没有可审阅的稿件。</p> : <>
        <p className="muted small">本次评审绑定稿件第 {version} 版。</p>
        <fieldset className="stack" disabled={busy}>
          <legend>评审角色</legend>
          {PERSONAS.map((persona) => (
            <label className="row" key={persona.id}>
              <input
                type="checkbox"
                checked={selected.includes(persona.id)}
                onChange={(event) => {
                  setSelected((current) => event.target.checked
                    ? [...current.filter((id) => id !== persona.id), persona.id]
                    : current.filter((id) => id !== persona.id));
                  setResult(null);
                  setEmptyResult(false);
                }}
              />
              {persona.label}
            </label>
          ))}
        </fieldset>
        {selected.length === 0 && <p className="muted small">请至少选择一位评审角色。</p>}
        <div className="row">
          <button
            type="button"
            data-testid="mock-review-generate"
            disabled={busy || selected.length === 0}
            onClick={() => void generate()}
          >
            {busy ? "正在模拟审稿…" : "模拟审稿"}
          </button>
        </div>
      </>}
      {busy && <Loading label="评审委员会生成中…" />}
      {error && (
        <div data-testid="mock-review-error">
          <ErrorNotice error={error} onRetry={() => void generate()} />
        </div>
      )}
      {emptyResult && (
        <p data-testid="mock-review-empty-result">模型没有返回可用的评审意见，请重试。</p>
      )}
      {result && result.reviewers.length > 0 && (
        <div className="stack" data-testid="mock-review-result" data-version={result.version_no}>
          <section className="stack" aria-label="委员会结论">
            <p data-testid="mock-review-recommendation">
              总体建议：<strong>{RECOMMENDATION[result.recommendation]}</strong>
            </p>
            <p className="muted small">
              分级统计：阻断 {result.severity_counts.blocking} · 重大 {result.severity_counts.major}
              {" · "}轻微 {result.severity_counts.minor} · 无 {result.severity_counts.none}
            </p>
            {result.disagreement && (
              <p className="notice warn" data-testid="mock-review-disagreement">
                评审意见存在分歧：各角色的严重程度不同，委员会没有把分歧平均掉。
              </p>
            )}
            <p className="muted small">
              本次核对的大纲/草稿字符数：
              {result.sections.map((section) => `${section.title} ${section.characters}`).join("，") || "0"}
            </p>
          </section>
          <ul className="stack">
            {result.reviewers.map((reviewer) => (
              <li className="stack" key={reviewer.persona} data-testid="mock-reviewer-card"
                data-persona={reviewer.persona}>
                <div className="row-between">
                  <h5>{reviewer.persona_label}</h5>
                  <span className="badge" data-testid="reviewer-severity"
                    data-severity={reviewer.severity}>
                    {SEVERITY[reviewer.severity]}
                  </span>
                </div>
                <p>{reviewer.summary}</p>
                <Lists reviewer={reviewer} />
                <Anchors anchors={reviewer.anchors} />
                {reviewer.dropped_anchors > 0 && (
                  <p className="muted small" data-testid="reviewer-dropped">
                    已丢弃 {reviewer.dropped_anchors} 条无法在本版本稿件中核对的锚点。
                  </p>
                )}
              </li>
            ))}
          </ul>
          <p className="muted small">
            模型：{result.model}（输入 {result.usage.input_tokens ?? "未知"} / 输出
            {" "}{result.usage.output_tokens ?? "未知"} tokens）
          </p>
        </div>
      )}
    </section>
  );
}
