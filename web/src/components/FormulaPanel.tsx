"use client";

import { type ReactNode, useEffect, useState } from "react";

import { EvidenceList } from "@/components/AskPanel";
import { ErrorNotice } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type {
  DetectedFormula,
  Evidence,
  FormulaAnalysis,
  FormulaDetection,
  FormulaExplanation,
  FormulaItem,
  FormulaStatement,
  FormulaSymbol,
} from "@/lib/types";

export type FormulaSelection = {
  blockId: string;
  pageNo: number;
  text: string;
};

const KIND_LABELS: Record<DetectedFormula["kind"], string> = {
  latex: "LaTeX",
  display: "独立公式",
  inline: "行内公式",
};

const CONFIDENCE_LABELS: Record<DetectedFormula["confidence"], string> = {
  high: "高置信",
  medium: "中置信",
  low: "低置信",
};

function DetectedFormulaRow({
  formula,
  selected,
  explaining,
  onLocate,
  onExplain,
}: {
  formula: DetectedFormula;
  selected: boolean;
  explaining: boolean;
  onLocate?: (evidence: Evidence) => boolean;
  onExplain: () => void;
}) {
  return (
    <div
      className="list-item"
      data-testid="detected-formula"
      data-formula-id={formula.formula_id}
      data-kind={formula.kind}
      data-confidence={formula.confidence}
    >
      <p style={{ margin: 0, whiteSpace: "pre-wrap" }} data-testid="detected-formula-text">
        {formula.evidence.text}
      </p>
      <span className="muted small" data-testid="detected-formula-page">
        第 {formula.evidence.page_no} 页 · {KIND_LABELS[formula.kind]} ·{" "}
        {CONFIDENCE_LABELS[formula.confidence]}
      </span>
      <div className="row">
        {onLocate && (
          <button
            type="button"
            data-testid="detected-formula-locate"
            onClick={() => onLocate(formula.evidence)}
          >
            在阅读器中定位
          </button>
        )}
        <button
          type="button"
          data-testid="detected-formula-explain"
          disabled={explaining}
          onClick={onExplain}
        >
          {selected && explaining ? "解释中…" : "AI 解释这个公式"}
        </button>
      </div>
    </div>
  );
}

function Section({
  title,
  testId,
  empty,
  children,
}: {
  title: string;
  testId: string;
  empty: boolean;
  children: ReactNode;
}) {
  return (
    <section
      className="stack"
      aria-label={title}
      data-testid="formula-section"
      data-section={testId}
    >
      <h3>{title}</h3>
      {empty ? (
        <div className="empty" data-testid="formula-empty" data-section={testId}>
          未找到
        </div>
      ) : (
        children
      )}
    </section>
  );
}

function InferredBadge() {
  return (
    <span className="badge queued" data-testid="formula-inferred">
      模型推断（非原文）
    </span>
  );
}

function SymbolRow({
  symbol,
  projectId,
}: {
  symbol: FormulaSymbol;
  projectId: string;
}) {
  const shape = symbol.shape ?? (symbol.dimension_names.length
    ? symbol.dimension_names.join(" × ")
    : null);
  return (
    <div
      className="list-item"
      data-testid="formula-symbol-row"
      data-inferred={symbol.inferred}
    >
      <p style={{ margin: 0 }}>
        <strong data-testid="formula-symbol-name">{symbol.symbol}</strong>
        {symbol.meaning ? ` · ${symbol.meaning}` : null}
      </p>
      <p className="muted small" style={{ margin: 0 }} data-testid="formula-shape">
        张量维度：{shape ?? "原文未写出"}
        {symbol.dimension_names.length ? `（${symbol.dimension_names.join("、")}）` : null}
      </p>
      {symbol.inferred ? (
        <InferredBadge />
      ) : (
        <EvidenceList evidence={symbol.evidence} projectId={projectId} />
      )}
    </div>
  );
}

function StatementRow({
  statement,
  projectId,
}: {
  statement: FormulaStatement;
  projectId: string;
}) {
  return (
    <div className="list-item" data-testid="formula-statement">
      <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{statement.statement}</p>
      <EvidenceList evidence={statement.evidence} projectId={projectId} />
    </div>
  );
}

function ItemRow({ item, projectId }: { item: FormulaItem; projectId: string }) {
  return (
    <div className="list-item" data-testid="formula-step" data-inferred={item.inferred}>
      <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{item.text}</p>
      {item.inferred ? (
        <InferredBadge />
      ) : (
        <EvidenceList evidence={item.evidence} projectId={projectId} />
      )}
    </div>
  );
}

export function FormulaPanel({
  projectId,
  paperId,
  versionId,
  versionNo,
  canAnalyse,
  available,
  selection,
  onLocate,
}: {
  projectId: string;
  paperId: string;
  versionId: string;
  versionNo: number;
  canAnalyse: boolean;
  available: boolean | null;
  selection: FormulaSelection | null;
  onLocate?: (evidence: Evidence) => boolean;
}) {
  const [language, setLanguage] = useState<"zh" | "en">("zh");
  const [mode, setMode] = useState<"selection" | "excerpt">("excerpt");
  const [excerpt, setExcerpt] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [result, setResult] = useState<FormulaAnalysis | null>(null);
  const [detection, setDetection] = useState<FormulaDetection | null>(null);
  const [detecting, setDetecting] = useState(false);
  const [detectError, setDetectError] = useState<ApiFailure | null>(null);
  const [detectNonce, setDetectNonce] = useState(0);
  const [selectedFormula, setSelectedFormula] = useState<string | null>(null);
  const [explaining, setExplaining] = useState(false);
  const [explanation, setExplanation] = useState<FormulaExplanation | null>(null);
  const [explainError, setExplainError] = useState<ApiFailure | null>(null);

  useEffect(() => {
    setResult(null);
    setError(null);
    setMode(selection ? "selection" : "excerpt");
  }, [versionId, selection?.blockId, selection?.text]);

  useEffect(() => {
    setDetection(null);
    setDetectError(null);
    setSelectedFormula(null);
    setExplanation(null);
    setExplainError(null);
    if (!canAnalyse || !available) {
      setDetecting(false);
      return;
    }
    let current = true;
    setDetecting(true);
    api<FormulaDetection>(
      `/projects/${projectId}/papers/${paperId}/versions/${versionId}/formulas`,
    )
      .then((data) => {
        if (!current) return;
        if (data.version_id !== versionId) {
          setDetectError(
            new ApiFailure(409, "formula_stale", "公式识别结果不属于当前 PDF 版本，已丢弃。"),
          );
          return;
        }
        setDetection(data);
      })
      .catch((failure) => {
        if (current) setDetectError(failure as ApiFailure);
      })
      .finally(() => {
        if (current) setDetecting(false);
      });
    return () => {
      current = false;
    };
  }, [projectId, paperId, versionId, canAnalyse, available, detectNonce]);

  async function generate() {
    const text = excerpt.trim();
    if (mode === "selection" && !selection) {
      return;
    }
    if (mode === "excerpt" && !text) {
      return;
    }
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const data = await sendJson<FormulaAnalysis>(
        `/projects/${projectId}/papers/${paperId}/versions/${versionId}/formula-analysis`,
        "POST",
        mode === "selection" && selection
          ? { language, block_id: selection.blockId }
          : { language, excerpt: text },
      );
      if (data.version_id !== versionId) {
        setError(
          new ApiFailure(
            409,
            "formula_stale",
            "分析结果不属于当前 PDF 版本，已丢弃，请重新分析。",
          ),
        );
        return;
      }
      setResult(data);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function explain(formula: DetectedFormula) {
    setSelectedFormula(formula.formula_id);
    setExplaining(true);
    setExplainError(null);
    setExplanation(null);
    try {
      const data = await sendJson<FormulaExplanation>(
        `/projects/${projectId}/papers/${paperId}/versions/${versionId}/formulas/explain`,
        "POST",
        { formula_id: formula.formula_id, language },
      );
      if (data.version_id !== versionId || data.formula.formula_id !== formula.formula_id) {
        setExplainError(
          new ApiFailure(409, "formula_stale", "解释结果不属于当前公式或 PDF 版本，已丢弃。"),
        );
        return;
      }
      setExplanation(data);
    } catch (failure) {
      setExplainError(failure as ApiFailure);
    } finally {
      setExplaining(false);
    }
  }

  if (!canAnalyse) {
    return null;
  }
  if (available === null) {
    return (
      <div className="stack" data-testid="formula-panel">
        <h2>张量与公式推导</h2>
        <p className="muted" data-testid="formula-loading">
          正在读取此版本的解析文本。
        </p>
      </div>
    );
  }
  if (!available) {
    return (
      <div className="stack" data-testid="formula-panel">
        <h2>张量与公式推导</h2>
        <div className="empty" data-testid="formula-unavailable">
          此版本暂无可用于分析的解析文本。
        </div>
      </div>
    );
  }

  const canGenerate = mode === "selection" ? Boolean(selection) : Boolean(excerpt.trim());
  const selectedFormulaData = detection?.formulas.find(
    (item) => item.formula_id === selectedFormula,
  );
  return (
    <div className="stack" data-testid="formula-panel">
      <h2>张量与公式推导</h2>
      <p className="muted small" data-testid="formula-privacy">
        分析时，会把这篇文章当前版本中与该片段相邻的解析文本发送给 Anthropic 的模型服务。
        作者陈述必须附逐字原文，模型推断会单独标出；请对照原文核对。
      </p>
      <section className="stack" aria-label="识别到的公式" data-testid="formula-detect">
        <h3>识别到的公式</h3>
        <p className="muted small">
          由当前 PDF 版本的解析文本按规则识别，可复现、不调用模型；选择一条后可让 AI 解释。
        </p>
        {detecting && (
          <p className="muted small" data-testid="formula-detect-loading">
            正在识别公式…
          </p>
        )}
        {detectError && (
          <div data-testid="formula-detect-error">
            <ErrorNotice error={detectError} onRetry={() => setDetectNonce((value) => value + 1)} />
          </div>
        )}
        {detection && detection.count === 0 && (
          <div className="empty" data-testid="formula-detect-empty">
            未识别到公式。可能是纯文字论文、扫描件，或公式只以图片形式存在。
          </div>
        )}
        {detection && detection.count > 0 && (
          <div className="list" data-testid="formula-detect-list">
            {detection.formulas.map((formula) => (
              <DetectedFormulaRow
                key={formula.formula_id}
                formula={formula}
                selected={selectedFormula === formula.formula_id}
                explaining={explaining}
                onLocate={onLocate}
                onExplain={() => void explain(formula)}
              />
            ))}
          </div>
        )}
        {detection?.truncated && (
          <span className="muted small" data-testid="formula-detect-truncated">
            公式较多，只列出前 {detection.formulas.length} 条。
          </span>
        )}
      </section>
      {explainError && (
        <div data-testid="formula-explanation-error">
          <ErrorNotice
            error={explainError}
            onRetry={() => {
              if (selectedFormulaData) void explain(selectedFormulaData);
            }}
          />
        </div>
      )}
      {explanation && (
        <section className="stack" aria-label="AI 解释" data-testid="formula-explanation">
          <div className="row">
            <h3>公式解释</h3>
            <span className="badge queued" data-testid="formula-ai-label">
              {explanation.ai_label}
            </span>
          </div>
          <p className="muted small">
            基于 PDF 版本 v{versionNo} · 第 {explanation.formula.evidence.page_no} 页
          </p>
          <p className="muted small" data-testid="formula-explanation-formula">
            公式：{explanation.formula.evidence.text}
          </p>
          {explanation.not_found ? (
            <div className="empty" data-testid="formula-explanation-not-found">
              模型没有给出可核对的解释。可能原文只给出公式而未作说明，可以再解释一次。
            </div>
          ) : (
            explanation.segments.map((segment, index) => (
              <div
                className="list-item"
                data-testid="formula-explanation-segment"
                key={index}
              >
                <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{segment.text}</p>
                <EvidenceList
                  evidence={segment.evidence}
                  projectId={projectId}
                  onLocate={onLocate}
                />
              </div>
            ))
          )}
          {explanation.dropped_items > 0 && (
            <span className="muted small" data-testid="formula-explanation-dropped-items">
              AI 另有 {explanation.dropped_items} 条解释找不到原文，已舍弃。
            </span>
          )}
          {explanation.dropped_quotes > 0 && (
            <span className="muted small" data-testid="formula-explanation-dropped-quotes">
              AI 给出的 {explanation.dropped_quotes} 处引文在原文中找不到，已丢弃。
            </span>
          )}
          {explanation.dropped_citations > 0 && (
            <span className="muted small" data-testid="formula-explanation-dropped-citations">
              AI 给出了 {explanation.dropped_citations} 个无效的出处编号，已丢弃。
            </span>
          )}
          <span className="muted small">
            模型：{explanation.model}
            {explanation.usage.input_tokens !== null &&
              ` · 输入 ${explanation.usage.input_tokens} token`}
            {explanation.usage.output_tokens !== null &&
              ` · 输出 ${explanation.usage.output_tokens} token`}
          </span>
        </section>
      )}
      <div className="row">
        <select
          aria-label="分析对象"
          data-testid="formula-input-mode"
          value={mode}
          onChange={(event) => {
            setResult(null);
            setError(null);
            setMode(event.target.value as "selection" | "excerpt");
          }}
          style={{ width: "auto" }}
        >
          {selection && (
            <option value="selection">当前选中块（第 {selection.pageNo} 页）</option>
          )}
          <option value="excerpt">粘贴的公式或原文片段</option>
        </select>
        <select
          aria-label="分析语言"
          data-testid="formula-language"
          value={language}
          onChange={(event) => {
            setResult(null);
            setError(null);
            setExplanation(null);
            setExplainError(null);
            setLanguage(event.target.value as "zh" | "en");
          }}
          style={{ width: "auto" }}
        >
          <option value="zh">中文</option>
          <option value="en">English</option>
        </select>
        <button
          data-testid="formula-generate"
          disabled={busy || !canGenerate}
          onClick={() => void generate()}
        >
          {busy ? "分析中…" : "分析张量与公式"}
        </button>
        {result && (
          <button
            data-testid="formula-refresh"
            disabled={busy}
            onClick={() => void generate()}
          >
            重新分析
          </button>
        )}
      </div>
      {mode === "excerpt" && (
        <textarea
          aria-label="公式或原文片段"
          data-testid="formula-excerpt"
          maxLength={2000}
          placeholder="粘贴公式或与之相关的原文片段，例如：y = W_q x + b"
          value={excerpt}
          onChange={(event) => {
            setResult(null);
            setError(null);
            setExcerpt(event.target.value);
          }}
          rows={3}
        />
      )}
      {mode === "selection" && selection && (
        <p className="muted small" data-testid="formula-selection">
          已选：第 {selection.pageNo} 页，{selection.text.length} 个字符。
        </p>
      )}
      {error && (
        <div data-testid="formula-error">
          <ErrorNotice error={error} onRetry={() => void generate()} />
        </div>
      )}
      {result && (
        <div className="stack" data-testid="formula-result">
          <p className="muted small" role="status" data-testid="formula-version">
            基于 PDF 版本 v{versionNo} · 聚焦第 {result.focus_page_no} 页
          </p>
          {result.not_found && (
            <p className="notice info small" data-testid="formula-not-found">
              未在所选文本中找到可推导的公式。可能原文没有公式，也可能是模型这次没有作答，
              可以再分析一次。
            </p>
          )}
          <Section
            title="符号表"
            testId="symbols"
            empty={result.symbols.length === 0}
          >
            {result.symbols.map((symbol, index) => (
              <SymbolRow symbol={symbol} projectId={projectId} key={index} />
            ))}
          </Section>
          <Section
            title="公式陈述"
            testId="formulas"
            empty={result.formulas.length === 0}
          >
            {result.formulas.map((statement, index) => (
              <StatementRow statement={statement} projectId={projectId} key={index} />
            ))}
          </Section>
          <Section
            title="推导步骤"
            testId="steps"
            empty={result.steps.length === 0}
          >
            {result.steps.map((item, index) => (
              <ItemRow item={item} projectId={projectId} key={index} />
            ))}
          </Section>
          <Section
            title="前提假设"
            testId="assumptions"
            empty={result.assumptions.length === 0}
          >
            {result.assumptions.map((item, index) => (
              <ItemRow item={item} projectId={projectId} key={index} />
            ))}
          </Section>
          {result.dropped_items > 0 && (
            <span className="muted small" data-testid="formula-dropped-items">
              模型另有 {result.dropped_items} 条内容找不到原文，已舍弃。
            </span>
          )}
          {result.dropped_quotes > 0 && (
            <span className="muted small" data-testid="formula-dropped-quotes">
              模型给出的 {result.dropped_quotes} 处引文在原文中找不到，已丢弃。
            </span>
          )}
          {result.dropped_citations > 0 && (
            <span className="muted small" data-testid="formula-dropped-citations">
              模型给出了 {result.dropped_citations} 个无效的出处编号，已丢弃。
            </span>
          )}
          <span className="muted small">
            模型：{result.model}
            {result.usage.input_tokens !== null && ` · 输入 ${result.usage.input_tokens} token`}
            {result.usage.output_tokens !== null && ` · 输出 ${result.usage.output_tokens} token`}
          </span>
        </div>
      )}
    </div>
  );
}
