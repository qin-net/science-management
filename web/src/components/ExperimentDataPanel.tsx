"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type {
  Evidence,
  ExperimentData,
  ExperimentDataRef,
  ExperimentDataResult,
  ExperimentDataTable,
} from "@/lib/types";

function evidenceHref(projectId: string, item: Evidence): string {
  return `/projects/${projectId}/papers/${item.paper_id}?${new URLSearchParams({
    block: item.block_id,
    version: item.version_id,
    ...(item.range
      ? { start: String(item.range[0]), end: String(item.range[1]) }
      : {}),
  })}`;
}

function QuoteLink({
  projectId,
  quote,
  evidence,
  onLocate,
}: {
  projectId: string;
  quote: string;
  evidence: Evidence[];
  onLocate?: (evidence: Evidence) => boolean;
}) {
  const target = evidence[0];
  if (!target) {
    return <blockquote data-testid="experiment-data-quote">{quote}</blockquote>;
  }
  return (
    <Link
      className="limitations-quote"
      data-testid="experiment-data-quote"
      href={evidenceHref(projectId, target)}
      onNavigate={(event) => {
        if (onLocate?.(target)) {
          event.preventDefault();
        }
      }}
    >
      {quote}
    </Link>
  );
}

function RefItem({
  projectId,
  item,
  section,
  onLocate,
}: {
  projectId: string;
  item: ExperimentDataRef;
  section: string;
  onLocate?: (evidence: Evidence) => boolean;
}) {
  const quote = item.evidence[0]?.text ?? "";
  return (
    <div className="list-item" data-testid="experiment-data-item" data-section={section}>
      <p style={{ margin: 0 }}>
        {item.name}
        {item.unit && <span className="muted small"> · 单位 {item.unit}</span>}
      </p>
      <QuoteLink
        projectId={projectId}
        quote={quote}
        evidence={item.evidence}
        onLocate={onLocate}
      />
      <span className="muted small">
        第 {item.evidence[0]?.page_no} 页 · 点击引文回到原文
      </span>
    </div>
  );
}

function TableItem({
  projectId,
  item,
  onLocate,
}: {
  projectId: string;
  item: ExperimentDataTable;
  onLocate?: (evidence: Evidence) => boolean;
}) {
  return (
    <div className="list-item" data-testid="experiment-data-table">
      <p style={{ margin: 0 }}>
        {item.table_no && <strong>{item.table_no} · </strong>}
        {item.caption ?? "未命名表格"}
      </p>
      {item.rows.length > 0 ? (
        <table data-testid="experiment-data-table-rows">
          <tbody>
            {item.rows.map((row, rowIndex) => (
              <tr key={rowIndex}>
                {row.map((cell, cellIndex) => (
                  <td key={cellIndex}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <span className="muted small">未找到原始单元格</span>
      )}
      <QuoteLink
        projectId={projectId}
        quote={item.quote}
        evidence={item.evidence}
        onLocate={onLocate}
      />
      <span className="muted small">第 {item.page_no} 页 · 点击引文回到原文</span>
    </div>
  );
}

function ResultItem({
  projectId,
  item,
  onLocate,
}: {
  projectId: string;
  item: ExperimentDataResult;
  onLocate?: (evidence: Evidence) => boolean;
}) {
  return (
    <div
      className="list-item"
      data-testid="experiment-data-result"
      data-source={item.source}
      data-estimated={item.estimated}
    >
      <p style={{ margin: 0 }} data-testid="experiment-data-value">
        <strong>
          {item.value}
          {item.unit ? ` ${item.unit}` : ""}
        </strong>
        {item.dataset && <span> · 数据集 {item.dataset}</span>}
        {item.metric && <span> · 指标 {item.metric}</span>}
        {item.method && <span> · 方法 {item.method}</span>}
        {item.table_no && <span> · {item.table_no}</span>}
      </p>
      {item.estimated ? (
        <span className="badge queued" data-testid="experiment-data-estimated">
          图中估读，非表格精确值
        </span>
      ) : (
        <span className="muted small" data-testid="experiment-data-source">
          来源：{item.source === "table" ? "表格" : "正文"}
        </span>
      )}
      <QuoteLink
        projectId={projectId}
        quote={item.quote}
        evidence={item.evidence}
        onLocate={onLocate}
      />
      <span className="muted small">
        第 {item.evidence[0]?.page_no} 页 · 点击引文回到原文
      </span>
    </div>
  );
}

const REF_SECTIONS = [
  { key: "datasets", label: "数据集", testId: "datasets" },
  { key: "metrics", label: "评价指标与单位", testId: "metrics" },
  { key: "baselines", label: "基线 / 对比方法", testId: "baselines" },
] as const;

export function ExperimentDataPanel({
  projectId,
  paperId,
  versionId,
  versionNo,
  canExtract,
  available,
  onLocate,
}: {
  projectId: string;
  paperId: string;
  versionId: string;
  versionNo: number;
  canExtract: boolean;
  available: boolean | null;
  onLocate?: (evidence: Evidence) => boolean;
}) {
  const [language, setLanguage] = useState<"zh" | "en">("zh");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [result, setResult] = useState<ExperimentData | null>(null);

  async function generate(refresh = false) {
    setBusy(true);
    setError(null);
    if (!refresh) {
      setResult(null);
    }
    try {
      let hit = false;
      const data = await sendJson<ExperimentData>(
        `/projects/${projectId}/papers/${paperId}/versions/${versionId}/experiment-data`,
        "POST",
        { language, refresh },
        (headers) => {
          hit = headers.get("X-Experiment-Data-Cache") === "hit";
        },
      );
      if (data.version_id !== versionId) {
        setError(
          new ApiFailure(
            409,
            "experiment_data_stale",
            "抽取结果不属于当前 PDF 版本，已丢弃，请重新抽取。",
          ),
        );
        return;
      }
      setResult({ ...data, cached: data.cached || hit });
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  if (!canExtract) {
    return null;
  }
  if (available === null) {
    return (
      <div className="stack" data-testid="experiment-data-panel">
        <h2>实验数据</h2>
        <p className="muted" data-testid="experiment-data-loading">
          正在读取此版本的解析文本。
        </p>
      </div>
    );
  }
  if (!available) {
    return (
      <div className="stack" data-testid="experiment-data-panel">
        <h2>实验数据</h2>
        <div className="empty" data-testid="experiment-data-unavailable">
          此版本暂无可用于抽取的解析文本。
        </div>
      </div>
    );
  }

  const total = result
    ? result.datasets.length +
      result.metrics.length +
      result.baselines.length +
      result.tables.length +
      result.results.length
    : 0;

  return (
    <div className="stack" data-testid="experiment-data-panel">
      <h2>实验数据</h2>
      <p className="muted small" data-testid="experiment-data-disclaimer">
        抽取时，这篇文献当前版本的全部解析文本会发送给 Anthropic 的模型服务并使用模型额度。
        表格数值、正文数值和单位都附逐字原文，可点击回到原文核对；<strong>图中估读</strong>
        是模型从图里读出的近似值，不是表格中的精确数值。
      </p>
      <div className="row">
        <select
          aria-label="抽取语言"
          data-testid="experiment-data-language"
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
          data-testid="experiment-data-generate"
          disabled={busy}
          onClick={() => void generate()}
        >
          {busy ? "抽取中…" : "抽取实验数据"}
        </button>
        {result && (
          <button
            data-testid="experiment-data-refresh"
            disabled={busy}
            onClick={() => void generate(true)}
          >
            重新抽取
          </button>
        )}
      </div>
      {busy && (
        <div data-testid="experiment-data-loading">
          <Loading />
        </div>
      )}
      {error && (
        <div data-testid="experiment-data-error">
          <ErrorNotice error={error} onRetry={() => void generate()} />
        </div>
      )}
      {result && (
        <div className="stack" data-testid="experiment-data-result">
          <p className="muted small" data-testid="experiment-data-version">
            基于 PDF 版本 v{versionNo}
          </p>
          <p className="muted small" data-testid="experiment-data-coverage">
            {result.coverage}
            {result.cached ? " · 已读取缓存" : ""}
          </p>
          <p className="muted small" data-testid="experiment-data-meta">
            解析指纹 {result.parse_fingerprint.slice(0, 12)}… · 提示 v{result.prompt_version} ·
            模型 {result.model_settings}
            {result.generated_at &&
              ` · 生成于 ${new Date(result.generated_at).toLocaleString()}`}
          </p>

          {REF_SECTIONS.map((section) => (
            <section
              className="stack"
              key={section.key}
              aria-label={section.label}
              data-testid={`experiment-data-${section.testId}`}
            >
              <h3>{section.label}</h3>
              {result[section.key].length === 0 ? (
                <div
                  className="empty"
                  data-testid="experiment-data-empty"
                  data-section={section.testId}
                >
                  未找到
                </div>
              ) : (
                result[section.key].map((item, index) => (
                  <RefItem
                    key={`${section.key}-${index}`}
                    projectId={projectId}
                    item={item}
                    section={section.testId}
                    onLocate={onLocate}
                  />
                ))
              )}
            </section>
          ))}

          <section className="stack" aria-label="结果表格" data-testid="experiment-data-tables">
            <h3>结果表格</h3>
            {result.tables.length === 0 ? (
              <div className="empty" data-testid="experiment-data-empty" data-section="tables">
                未找到
              </div>
            ) : (
              result.tables.map((item, index) => (
                <TableItem
                  key={`table-${index}`}
                  projectId={projectId}
                  item={item}
                  onLocate={onLocate}
                />
              ))
            )}
          </section>

          <section className="stack" aria-label="数值结果" data-testid="experiment-data-results">
            <h3>数值结果</h3>
            {result.results.length === 0 ? (
              <div className="empty" data-testid="experiment-data-empty" data-section="results">
                未找到
              </div>
            ) : (
              result.results.map((item, index) => (
                <ResultItem
                  key={`result-${index}`}
                  projectId={projectId}
                  item={item}
                  onLocate={onLocate}
                />
              ))
            )}
          </section>

          {total === 0 && (
            <p className="notice info small" data-testid="experiment-data-nothing">
              五组都没有找到可支撑的内容。可能论文没有报告这些数据，也可能是模型这次没有作答，
              可以再抽取一次。
            </p>
          )}
          {(result.dropped_items > 0 ||
            result.dropped_quotes > 0 ||
            result.dropped_citations > 0 ||
            result.dropped_values > 0) && (
            <div className="stack" data-testid="experiment-data-warnings">
              {result.warnings.map((warning) => (
                <span className="notice warn small" key={warning}>
                  {warning}
                </span>
              ))}
            </div>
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
