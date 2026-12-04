"use client";

import { useState } from "react";

import { EvidenceList } from "@/components/AskPanel";
import { ErrorNotice } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type { ExperimentDesign, ExperimentDesignItem } from "@/lib/types";

const SECTIONS = [
  { key: "baselines", label: "基线 / 对比方法", testId: "baselines" },
  { key: "datasets", label: "数据集", testId: "datasets" },
  { key: "metrics", label: "评价指标", testId: "metrics" },
  { key: "ablations", label: "消融实验", testId: "ablations" },
  { key: "conditions", label: "实验条件与设置", testId: "conditions" },
  { key: "limitations", label: "实验设置的限制", testId: "limitations" },
] as const;

function Item({ item, projectId }: { item: ExperimentDesignItem; projectId: string }) {
  return (
    <div className="list-item" data-testid="experiment-design-item" data-inferred={item.inferred}>
      <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{item.text}</p>
      {item.inferred ? (
        <span className="badge queued" data-testid="experiment-design-inferred">
          模型推断（非原文）
        </span>
      ) : (
        <div data-testid="experiment-design-quotes">
          <EvidenceList evidence={item.evidence} projectId={projectId} />
        </div>
      )}
    </div>
  );
}

export function ExperimentDesignPanel({
  projectId,
  paperId,
  versionId,
  versionNo,
  canAnalyse,
  available,
}: {
  projectId: string;
  paperId: string;
  versionId: string;
  versionNo: number;
  canAnalyse: boolean;
  available: boolean | null;
}) {
  const [language, setLanguage] = useState<"zh" | "en">("zh");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [result, setResult] = useState<ExperimentDesign | null>(null);

  async function generate() {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const data = await sendJson<ExperimentDesign>(
        `/projects/${projectId}/papers/${paperId}/versions/${versionId}/experiment-design`,
        "POST",
        { language },
      );
      if (data.version_id !== versionId) {
        // Never show an analysis made for another PDF version against this one.
        setError(
          new ApiFailure(
            409,
            "experiment_design_stale",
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

  if (!canAnalyse) {
    return null;
  }
  if (available === null) {
    return (
      <div className="stack" data-testid="experiment-design-panel">
        <h2>实验设计分析</h2>
        <p className="muted" data-testid="experiment-design-loading">
          正在读取此版本的解析文本。
        </p>
      </div>
    );
  }
  if (!available) {
    return (
      <div className="stack" data-testid="experiment-design-panel">
        <h2>实验设计分析</h2>
        <div className="empty" data-testid="experiment-design-unavailable">
          此版本暂无可用于分析的解析文本。
        </div>
      </div>
    );
  }
  const found = result
    ? SECTIONS.reduce((total, section) => total + result[section.key].length, 0)
    : 0;
  return (
    <div className="stack" data-testid="experiment-design-panel">
      <h2>实验设计分析</h2>
      <p className="muted small" data-testid="experiment-design-privacy">
        分析时，这篇文献当前版本的全部解析文本会发送给 Anthropic 的模型服务。作者陈述必须附原文，
        模型推断会单独标出；请对照原文核对。
      </p>
      <div className="row">
        <select
          aria-label="分析语言"
          data-testid="experiment-design-language"
          value={language}
          onChange={(event) => {
            setResult(null);
            setError(null);
            setLanguage(event.target.value as "zh" | "en");
          }}
          style={{ width: "auto" }}
        >
          <option value="zh">中文</option>
          <option value="en">English</option>
        </select>
        <button
          data-testid="experiment-design-generate"
          disabled={busy}
          onClick={() => void generate()}
        >
          {busy ? "分析中…" : "分析实验设计"}
        </button>
        {result && (
          <button
            data-testid="experiment-design-refresh"
            disabled={busy}
            onClick={() => void generate()}
          >
            重新分析
          </button>
        )}
      </div>
      {error && (
        <div data-testid="experiment-design-error">
          <ErrorNotice error={error} onRetry={() => void generate()} />
        </div>
      )}
      {result && (
        <div className="stack" data-testid="experiment-design-result">
          <p className="muted small" role="status" data-testid="experiment-design-version">
            基于 PDF 版本 v{versionNo}
          </p>
          {SECTIONS.map((section) => (
            <section
              className="stack"
              key={section.key}
              aria-label={section.label}
              data-testid="experiment-design-section"
              data-category={section.testId}
            >
              <h3>{section.label}</h3>
              {result[section.key].length === 0 ? (
                <div
                  className="empty"
                  data-testid="experiment-design-empty"
                  data-category={section.testId}
                >
                  未找到
                </div>
              ) : (
                result[section.key].map((item, index) => (
                  <Item item={item} projectId={projectId} key={index} />
                ))
              )}
            </section>
          ))}
          {found === 0 && (
            <p className="notice info small" data-testid="experiment-design-nothing">
              六个方面都没有找到可支撑的内容。可能论文没有报告这些信息，也可能是模型这次没有作答，
              可以再分析一次。
            </p>
          )}
          {result.dropped_items > 0 && (
            <span className="muted small" data-testid="experiment-design-dropped-items">
              模型另有 {result.dropped_items} 条内容找不到原文，已舍弃。
            </span>
          )}
          {result.dropped_quotes > 0 && (
            <span className="muted small" data-testid="experiment-design-dropped-quotes">
              模型给出的 {result.dropped_quotes} 处引文在原文中找不到，已丢弃。
            </span>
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
        </div>
      )}
    </div>
  );
}
