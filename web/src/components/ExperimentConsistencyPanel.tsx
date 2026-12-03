"use client";

import { useEffect, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type {
  ExperimentConsistencyFinding,
  ExperimentConsistencyReport,
} from "@/lib/types";

type Triage = "pending" | "confirmed" | "ignored";

const CATEGORY_ORDER = ["numeric", "table", "cross_section", "numbering", "model"] as const;
const CATEGORY_LABEL: Record<(typeof CATEGORY_ORDER)[number], string> = {
  numeric: "数字与排序断言",
  table: "表格",
  cross_section: "跨章节数字",
  numbering: "图表编号",
  model: "AI 辅助定性矛盾",
};
const STATUS_LABEL: Record<string, string> = {
  match: "一致",
  mismatch: "不一致",
  unverifiable: "无法核对",
};
const SEVERITY_LABEL: Record<ExperimentConsistencyFinding["severity"], string> = {
  high: "高优先级",
  warning: "需核查",
  info: "提示",
};
const TRIAGE_LABEL: Record<Triage, string> = {
  pending: "待确认",
  confirmed: "已确认",
  ignored: "已忽略",
};
const TRIAGE_ORDER: Triage[] = ["pending", "confirmed", "ignored"];
const EMPTY_REASON: Record<string, string> = {
  no_text: "当前版本没有可核对的正文。",
  no_experiment_runs: "项目还没有实验运行记录。",
  no_numeric_claims: "没有可解析的数字或排序断言。",
  no_tables: "当前版本没有可解析的 GFM 管道表格。",
  no_cross_section_numbers: "没有摘要、引言、结果或结论中的可比数字。",
  no_figure_table_numbering: "当前版本没有图表编号引用。",
  no_findings: "未发现需要人工核查的数据一致性问题。",
};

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
      if (value === "pending" || value === "confirmed" || value === "ignored") {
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
    // Private windows and disabled storage still allow in-memory triage.
  }
}

function formatValue(value: number | null): string {
  if (value === null || !Number.isFinite(value)) {
    return "—";
  }
  return String(Number(value.toPrecision(8)));
}

function FindingRow({
  finding,
  status,
  onChange,
}: {
  finding: ExperimentConsistencyFinding;
  status: Triage;
  onChange: (status: Triage) => void;
}) {
  const location = finding.location;
  const table = finding.table;
  const claim = finding.claim;
  return (
    <li
      className="list-item"
      data-testid="experiment-consistency-finding"
      data-category={finding.category}
      data-status={finding.status}
      data-severity={finding.severity}
      data-source={finding.source}
      data-finding-id={finding.id}
    >
      <div className="row-between">
        <strong>
          {CATEGORY_LABEL[finding.category]} · {STATUS_LABEL[finding.status] ?? finding.status}
        </strong>
        <span className={`badge ${finding.severity === "high" ? "failed" : "queued"}`}>
          {SEVERITY_LABEL[finding.severity]}
        </span>
      </div>
      <span>{finding.message}</span>
      <span className="muted small" data-testid="experiment-consistency-why">
        为什么不确定：{finding.why_uncertain}
      </span>
      {location && (
        <span className="muted small">
          {location.section === "draft" ? "草稿" : "大纲"} · {location.path.join(" / ")}
          {" · "}第 {location.paragraph + 1} 段 · 字符 {location.char_start}–{location.char_end}
        </span>
      )}
      {location?.sentence && (
        <span className="muted small" style={{ overflowWrap: "anywhere" }}>
          原文：{location.sentence}
        </span>
      )}
      {claim && (
        <span className="small" data-testid="experiment-consistency-claim">
          稿件断言：{claim.kind === "sample_size" ? "样本量" : claim.metric_name}
          {claim.metric_unit ? `（${claim.metric_unit}）` : ""} {claim.operator}{" "}
          {formatValue(claim.value)}
          {claim.value_end !== null ? `–${formatValue(claim.value_end)}` : ""}
          {claim.left_label && claim.right_label
            ? ` · ${claim.left_label} vs ${claim.right_label}`
            : ""}
        </span>
      )}
      {table && (
        <span className="small" data-testid="experiment-consistency-table-cell">
          表 {table.number ?? table.index}
          {table.caption ? `（${table.caption}）` : ""} · 第 {table.row} 行第 {table.column} 列
          {" · "}
          {table.row_label || "—"} / {table.column_label || "—"}
          {table.cell_value !== null ? ` = ${formatValue(table.cell_value)}` : ""}
        </span>
      )}
      {finding.recorded.length > 0 && (
        <details>
          <summary>已登记记录（{finding.recorded.length}）</summary>
          <ul className="small">
            {finding.recorded.map((item) => (
              <li key={`${item.run_id}:${item.metric_name}:${item.metric_unit}:${item.value}`}>
                {item.run_title || item.run_id.slice(0, 8)} · {item.method} · {item.metric_name}
                {item.metric_unit ? `（${item.metric_unit}）` : ""} = {formatValue(item.value)}
                {item.dataset ? ` · 数据集 ${item.dataset}` : ""} · 种子 {item.seed}
              </li>
            ))}
          </ul>
        </details>
      )}
      {finding.evidence.length > 0 && (
        <div className="stack" data-testid="experiment-consistency-evidence">
          {finding.evidence.map((item, index) => (
            <blockquote key={`${finding.id}-${index}`} className="muted small">
              {item.section_title}
              {item.quote ? <>：<q>{item.quote}</q></> : null}
              {item.note ? <>（{item.note}）</> : null}
              {" · 字符 "}{item.offset_start}–{item.offset_end}
            </blockquote>
          ))}
        </div>
      )}
      {finding.suggested_fix && (
        <span className="small" data-testid="experiment-consistency-fix">
          <strong>建议修改：</strong>{finding.suggested_fix}
        </span>
      )}
      <label className="row">
        确认状态
        <select
          data-testid="experiment-consistency-triage"
          value={status}
          onChange={(event) => onChange(event.target.value as Triage)}
        >
          {TRIAGE_ORDER.map((value) => (
            <option key={value} value={value}>{TRIAGE_LABEL[value]}</option>
          ))}
        </select>
        <span className="muted small" data-status={status}>{TRIAGE_LABEL[status]}</span>
      </label>
    </li>
  );
}

export function ExperimentConsistencyPanel({
  projectId,
  manuscriptId,
  version,
}: {
  projectId: string;
  manuscriptId: string;
  version: number | null;
}) {
  const [report, setReport] = useState<ExperimentConsistencyReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [includeModel, setIncludeModel] = useState(false);
  const storageKey = `researchos:experiment-consistency-triage:${manuscriptId}:${version ?? "none"}`;
  const [triage, setTriage] = useState<Record<string, Triage>>({});

  useEffect(() => {
    setTriage(loadTriage(storageKey));
  }, [storageKey]);

  useEffect(() => {
    let active = true;
    if (version === null) {
      setReport(null);
      setError(null);
      setLoading(false);
      return () => {
        active = false;
      };
    }
    setLoading(true);
    setError(null);
    setReport(null);
    api<ExperimentConsistencyReport>(
      `/projects/${projectId}/manuscripts/${manuscriptId}/experiment-consistency?version=${version}`,
    )
      .then((data) => {
        if (!active) return;
        if (data.version_no !== version) {
          setError(new ApiFailure(409, "version_conflict", ""));
          return;
        }
        setReport(data);
      })
      .catch((failure) => {
        if (active) setError(failure as ApiFailure);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [projectId, manuscriptId, version]);

  function setStatus(id: string, status: Triage) {
    setTriage((current) => {
      const next = { ...current, [id]: status };
      saveTriage(storageKey, next);
      return next;
    });
  }

  async function run() {
    if (version === null || busy) return;
    setBusy(true);
    setError(null);
    setReport(null);
    try {
      const data = await sendJson<ExperimentConsistencyReport>(
        `/projects/${projectId}/manuscripts/${manuscriptId}/experiment-consistency`,
        "POST",
        { version, include_model: includeModel },
      );
      if (data.version_no !== version) {
        setError(new ApiFailure(409, "version_conflict", ""));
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
    items: (report?.findings ?? []).filter((item) => item.category === category),
  })).filter((group) => group.items.length > 0);
  const emptyText = report && report.findings.length === 0
    ? report.empty_reasons.map((reason) => EMPTY_REASON[reason] ?? reason).join("；")
      || "未发现需要人工核查的数据一致性问题。"
    : null;

  return (
    <section
      className="stack"
      aria-label="实验数据一致性"
      data-testid="experiment-consistency-panel"
      data-version={report?.version_no ?? ""}
    >
      <div className="row-between">
        <h4>实验数据一致性</h4>
        <button type="button" onClick={() => void run()} disabled={busy || version === null}>
          {busy ? "正在检查…" : "重新检查"}
        </button>
      </div>
      <p className="muted small">
        按当前稿件版本与不可变实验记录计算，不写入稿件。数字、表格、跨章节数字与图表编号由确定性规则检查；
        AI 辅助意见只是候选，每条引文均由服务端在当前版本核对。
      </p>
      {version === null ? (
        <p data-testid="experiment-consistency-no-version">还没有可检查的稿件版本。</p>
      ) : (
        <>
          <label className="row">
            <input
              type="checkbox"
              data-testid="experiment-consistency-include-model"
              checked={includeModel}
              disabled={busy}
              onChange={(event) => setIncludeModel(event.target.checked)}
            />
            包含 AI 辅助的定性矛盾审查
          </label>
          <div className="row">
            <button
              type="button"
              data-testid="experiment-consistency-run"
              disabled={busy}
              onClick={() => void run()}
            >
              {busy ? "正在检查…" : "运行一致性检查"}
            </button>
            <span className="muted small">检查第 {version} 版；不会修改稿件。</span>
          </div>
        </>
      )}
      {(loading || busy) && <Loading label="正在检查实验数据一致性…" />}
      {error && (
        <div data-testid="experiment-consistency-error">
          <ErrorNotice error={error} onRetry={() => void run()} />
        </div>
      )}
      {report && !report.available && (
        <p data-testid="experiment-consistency-unavailable">
          {report.reason ?? "当前稿件版本无法检查。"}
        </p>
      )}
      {report?.available && (
        <>
          <p
            className={report.ai_assisted ? "notice warn" : "muted small"}
            data-testid="experiment-consistency-ai-label"
          >
            {report.ai_assisted
              ? "本报告包含 AI 模拟/辅助的定性意见；每条引文已由服务端在当前版本核对，不能当作事实或审稿结论。"
              : "本报告只包含确定性规则检查，未启用 AI 辅助。"}
          </p>
          <p className="muted small" data-testid="experiment-consistency-meta">
            第 {report.version_no} 版 · 生成于 {utc(report.generated_at)}
            {report.model ? ` · 模型 ${report.model}` : ""}
            {report.truncated ? " · 结果已按上限截断" : ""}
          </p>
          <p className="small" data-testid="experiment-consistency-summary">
            共 {report.counts.total} 条 · 数字与排序 {report.counts.numeric} · 表格 {report.counts.table}
            {" · "}跨章节 {report.counts.cross_section} · 编号 {report.counts.numbering}
            {" · "}AI 辅助 {report.counts.model}
          </p>
          <p className="muted small" data-testid="experiment-consistency-bounds">
            已提取断言/排序关系 {report.claims_extracted} 条；实验运行 {report.runs_considered} 条；
            表格 {report.tables.length} 张；上限 {report.bounds.max_findings} 条发现。
            {report.dropped_model_findings > 0
              ? ` 已丢弃 ${report.dropped_model_findings} 条无法核对原文的模型意见。`
              : ""}
          </p>
          {emptyText && (
            <div className="empty" data-testid="experiment-consistency-empty">{emptyText}</div>
          )}
          {groups.map((group) => (
            <div key={group.category} className="stack" data-testid="experiment-consistency-group"
              data-category={group.category}>
              <h5>{CATEGORY_LABEL[group.category]}（{group.items.length} 条）</h5>
              <ul className="list">
                {group.items.map((finding) => (
                  <FindingRow
                    key={finding.id}
                    finding={finding}
                    status={triage[finding.id] ?? "pending"}
                    onChange={(status) => setStatus(finding.id, status)}
                  />
                ))}
              </ul>
            </div>
          ))}
          {report.tables.length > 0 && (
            <details data-testid="experiment-consistency-tables">
              <summary>表格检查覆盖（{report.tables.length} 张）</summary>
              <ul className="small">
                {report.tables.map((table) => (
                  <li key={table.index}>
                    表 {table.number ?? table.index}
                    {table.caption ? `（${table.caption}）` : ""} · {table.rows} 行 {table.columns} 列
                    {" · "}检查 {table.cells_checked} 个单元格 · 不一致 {table.mismatches} 条
                  </li>
                ))}
              </ul>
            </details>
          )}
          <div data-testid="experiment-consistency-coverage">
            <strong>检查覆盖</strong>
            <ul>
              {report.coverage.map((row) => (
                <li key={row.rule}>
                  {row.label}：{row.status === "ran" ? "已检查" : "无法检查"}
                  （{row.findings} 条）{row.note ? ` · ${row.note}` : ""}
                </li>
              ))}
            </ul>
          </div>
          <p className="muted small" data-testid="experiment-consistency-triage-note">
            确认状态只保存在此浏览器（localStorage），不会写入服务器；换设备、清理浏览器数据或
            稿件版本变化后会丢失。服务端持久化需要后续迁移。
          </p>
        </>
      )}
    </section>
  );
}
