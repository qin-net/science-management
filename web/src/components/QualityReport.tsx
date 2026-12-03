"use client";

import { useEffect, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";

type Severity = "high" | "medium" | "low";
type Category = "structure" | "logic" | "innovation" | "consistency" | "expression";
type Triage = "open" | "fixed" | "ignored";

type Evidence = {
  section: string;
  section_title: string;
  quote: string;
  offset_start: number | null;
  offset_end: number | null;
  note: string | null;
};
type Issue = {
  id: string;
  source: "rule" | "model";
  category: Category;
  rule: string;
  severity: Severity;
  location: {
    section: string;
    path: string[];
    paragraph_index: number;
    offset_start: number | null;
    offset_end: number | null;
  };
  reason: string;
  evidence: Evidence[];
  suggested_fix: string;
  ai_assisted: boolean;
  dropped_evidence: number;
};
type Coverage = {
  rule: string;
  category: Category;
  label: string;
  status: "ran" | "not_checkable";
  issues: number;
  note: string | null;
};
type Report = {
  manuscript_id: string;
  question_id: string;
  version_no: number | null;
  available: boolean;
  reason: string | null;
  generated_at: string;
  ai_assisted: boolean;
  model: string | null;
  usage: { input_tokens: number | null; output_tokens: number | null } | null;
  issues: Issue[];
  total_issues: number;
  truncated: boolean;
  dropped_model_claims: number;
  severity_counts: Record<Severity, number>;
  category_counts: Record<Category, number>;
  coverage: Coverage[];
};

const CATEGORY_ORDER: Category[] = [
  "structure",
  "logic",
  "innovation",
  "consistency",
  "expression",
];
const CATEGORY_LABEL: Record<Category, string> = {
  structure: "结构",
  logic: "逻辑",
  innovation: "创新论证",
  consistency: "全文一致性",
  expression: "表达",
};
const SEVERITY_LABEL: Record<Severity, string> = { high: "高", medium: "中", low: "低" };
const TRIAGE_LABEL: Record<Triage, string> = {
  open: "待处理",
  fixed: "已修复",
  ignored: "已忽略",
};
const TRIAGE_ORDER: Triage[] = ["open", "fixed", "ignored"];

function utc(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())}`
    + ` ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())} UTC`;
}

function loadTriage(key: string): Record<string, Triage> {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) {
      return {};
    }
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") {
      return {};
    }
    const result: Record<string, Triage> = {};
    for (const [id, value] of Object.entries(parsed)) {
      if (value === "open" || value === "fixed" || value === "ignored") {
        result[id] = value;
      }
    }
    return result;
  } catch {
    return {};
  }
}

function saveTriage(key: string, value: Record<string, Triage>): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // A private window or disabled storage is not an error: triage is still usable in memory.
  }
}

export function QualityReport({
  projectId,
  manuscriptId,
  version,
}: {
  projectId: string;
  manuscriptId: string;
  version: number | null;
}) {
  const [includeModel, setIncludeModel] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const storageKey = `researchos:quality-triage:${manuscriptId}:${version ?? "none"}`;
  const [triage, setTriage] = useState<Record<string, Triage>>({});

  useEffect(() => {
    setTriage(loadTriage(storageKey));
  }, [storageKey]);

  function setStatus(id: string, status: Triage) {
    setTriage((current) => {
      const next = { ...current, [id]: status };
      saveTriage(storageKey, next);
      return next;
    });
  }

  async function run() {
    if (version === null) {
      return;
    }
    setBusy(true);
    setError(null);
    setReport(null);
    try {
      const data = await sendJson<Report>(
        `/projects/${projectId}/manuscripts/${manuscriptId}/quality-report`,
        "POST",
        { version, include_model: includeModel },
      );
      if (data.version_no !== version) {
        setError(new ApiFailure(409, "quality_version_changed", ""));
        return;
      }
      setReport(data);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const groups = CATEGORY_ORDER.map((category) => ({
    category,
    issues: (report?.issues ?? []).filter((issue) => issue.category === category),
  })).filter((group) => group.issues.length > 0);

  return (
    <section className="stack" aria-label="论文质量报告" data-testid="quality-panel"
      data-version={report?.version_no ?? ""}>
      <div className="row">
        <h4>论文质量报告</h4>
        <span className="muted small">绑定当前稿件版本；不写入服务器。</span>
      </div>
      <p className="muted small" data-testid="quality-privacy">
        确定性规则检查不改动稿件。启用 AI 辅助后，当前版本的大纲与草稿会发送给 Anthropic
        的模型服务；AI 意见是模拟和辅助判断，不是真实审稿结论，也不提供录用概率或分数。
      </p>
      {version === null ? (
        <p data-testid="quality-empty-workspace">还没有可检查的稿件。</p>
      ) : (
        <>
          <label className="row">
            <input
              type="checkbox"
              data-testid="quality-include-model"
              checked={includeModel}
              disabled={busy}
              onChange={(event) => {
                setIncludeModel(event.target.checked);
                setReport(null);
              }}
            />
            包含 AI 辅助的逻辑与创新论证审查
          </label>
          <div className="row">
            <button
              type="button"
              data-testid="quality-run"
              disabled={busy}
              onClick={() => void run()}
            >
              {busy ? "正在生成质量报告…" : "生成质量报告"}
            </button>
            <span className="muted small">检查第 {version} 版。</span>
          </div>
        </>
      )}
      {busy && <Loading label="正在生成质量报告…" />}
      {error && (
        <div data-testid="quality-error">
          <ErrorNotice error={error} onRetry={() => void run()} />
        </div>
      )}
      {report && !report.available && (
        <p data-testid="quality-unavailable">
          {report.reason ?? "当前稿件无法检查。"} 本版本没有可核对的正文，报告不可生成。
        </p>
      )}
      {report?.available && (
        <>
          <p className={report.ai_assisted ? "notice warn" : "muted small"}
            data-testid="quality-ai-label">
            {report.ai_assisted
              ? "本报告包含 AI 模拟/辅助审查意见；每条引文已由服务端在当前版本核对，不能当作真实审稿结论。"
              : "本报告只包含确定性规则检查，未启用 AI 辅助。"}
          </p>
          <p className="muted small" data-testid="quality-meta">
            第 {report.version_no} 版 · 生成于 {utc(report.generated_at)}
            {report.model ? ` · 模型 ${report.model}` : ""}
          </p>
          <div className="row" data-testid="quality-buckets" aria-label="按严重程度统计">
            <span>高 {report.severity_counts.high}</span>
            <span>中 {report.severity_counts.medium}</span>
            <span>低 {report.severity_counts.low}</span>
            <span className="muted small">共 {report.total_issues} 条</span>
          </div>
          {report.dropped_model_claims > 0 && (
            <p className="muted small" data-testid="quality-dropped">
              已丢弃 {report.dropped_model_claims} 条无法在本版本原文中核对的模型意见。
            </p>
          )}
          {report.issues.length === 0 ? (
            <p data-testid="quality-empty">未发现可报告的质量问题。</p>
          ) : (
            groups.map((group) => (
              <div key={group.category} data-testid="quality-group"
                data-category={group.category}>
                <h5>{CATEGORY_LABEL[group.category]}（{group.issues.length} 条）</h5>
                <ul className="stack">
                  {group.issues.map((issue) => {
                    const status = triage[issue.id] ?? "open";
                    return (
                      <li className="stack" key={issue.id} data-testid="quality-issue"
                        data-category={issue.category} data-severity={issue.severity}
                        data-source={issue.source} data-issue-id={issue.id}>
                        <div className="row-between">
                          <div className="row">
                            <span className="badge" data-testid="quality-severity"
                              data-severity={issue.severity}>
                              {SEVERITY_LABEL[issue.severity]}
                            </span>
                            <span className="muted small" data-testid="quality-source">
                              {issue.source === "model" ? "AI 辅助（模拟）" : "规则检查"}
                            </span>
                          </div>
                          <span className="muted small" data-testid="quality-location">
                            {issue.location.path.join(" / ")} · 第{" "}
                            {issue.location.paragraph_index + 1} 段
                            {issue.location.offset_start !== null
                              && issue.location.offset_end !== null
                              ? ` · 字符 ${issue.location.offset_start}–${issue.location.offset_end}`
                              : ""}
                          </span>
                        </div>
                        <p data-testid="quality-reason">{issue.reason}</p>
                        <div>
                          <a data-testid="quality-evidence-link"
                            href={`#quality-evidence-${issue.id}`}>
                            查看证据
                          </a>
                          <div className="stack" id={`quality-evidence-${issue.id}`}
                            data-testid="quality-evidence">
                            {issue.evidence.map((item, index) => (
                              <blockquote key={`${issue.id}-${index}`} className="muted small">
                                <span>{item.section_title}</span>
                                {item.quote ? <>：<q>{item.quote}</q></> : null}
                                {item.note ? <>（{item.note}）</> : null}
                                {item.offset_start !== null && item.offset_end !== null
                                  ? ` · 字符 ${item.offset_start}–${item.offset_end}`
                                  : ""}
                              </blockquote>
                            ))}
                          </div>
                        </div>
                        <p data-testid="quality-fix">
                          <strong>建议修改：</strong>{issue.suggested_fix}
                        </p>
                        <label className="row">
                          复查状态
                          <select data-testid="quality-triage" value={status}
                            onChange={(event) => setStatus(issue.id, event.target.value as Triage)}>
                            {TRIAGE_ORDER.map((value) => (
                              <option key={value} value={value}>{TRIAGE_LABEL[value]}</option>
                            ))}
                          </select>
                          <span className="muted small" data-testid="quality-triage-state"
                            data-status={status}>
                            {TRIAGE_LABEL[status]}
                          </span>
                        </label>
                      </li>
                    );
                  })}
                </ul>
              </div>
            ))
          )}
          {report.truncated && (
            <p data-testid="quality-truncated">
              仅显示前 {report.issues.length} 条，共 {report.total_issues} 条。
            </p>
          )}
          <div data-testid="quality-coverage">
            <strong>检查覆盖</strong>
            <ul>
              {report.coverage.map((row) => (
                <li key={row.rule}>
                  {row.label}：{row.status === "ran" ? "已检查" : "未检查"}
                  （{row.issues} 条）{row.note ? ` · ${row.note}` : ""}
                </li>
              ))}
            </ul>
          </div>
          <p className="muted small" data-testid="quality-triage-note">
            复查状态只保存在此浏览器（localStorage），不会写入服务器；换设备、清理浏览器数据或
            稿件版本变化后会丢失。
          </p>
        </>
      )}
    </section>
  );
}
