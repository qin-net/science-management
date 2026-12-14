"use client";

import { useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type {
  DnaDimension,
  DnaDimensionKey,
  DnaSelfAssessmentResult,
  ResearchDna as Dna,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";
import styles from "./ResearchDna.module.css";

const BASIS: Record<string, string> = {
  current_pdfs: "当前 PDF",
  current_manuscripts: "当前稿件与近 90 天版本",
  last_90_days: "近 90 天",
};

const SCOPE: Record<string, string> = { user: "个人记录", workspace: "项目记录" };

function windowText(item: DnaDimension): string {
  const since = item.window.since ? `${formatTime(item.window.since)} 至 ` : "";
  return `${BASIS[item.window.basis] ?? item.window.basis}（${since}${formatTime(
    item.window.until,
  )}）`;
}

/** Only dimensions with real records enter the radar; no-data dimensions never become zero. */
function Radar({ items }: { items: DnaDimension[] }) {
  if (items.length < 3) {
    return (
      <p className="muted small" data-testid="dna-radar-skip">
        有记录的维度不足 3 个，暂不画雷达图。下表是全部七个维度。
      </p>
    );
  }
  const size = 320;
  const center = size / 2;
  const radius = 104;
  const point = (index: number, value: number) => {
    const angle = -Math.PI / 2 + (index * 2 * Math.PI) / items.length;
    return [
      center + Math.cos(angle) * radius * value,
      center + Math.sin(angle) * radius * value,
    ] as const;
  };
  const rings = [0.25, 0.5, 0.75, 1];
  const polygon = items
    .map((item, index) => point(index, Math.max(0, Math.min(100, item.value ?? 0)) / 100))
    .map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`)
    .join(" ");
  return (
    <div className={styles.radarWrap}>
      <svg
        className={styles.radar}
        viewBox={`0 0 ${size} ${size}`}
        role="img"
        aria-label="Research DNA 雷达图，只包含有真实记录的维度"
        data-testid="dna-radar"
      >
        <title>Research DNA 雷达图</title>
        <desc>
          {items
            .map((item) => `${item.label} ${item.value} / ${item.cap}`)
            .join("；")}
          。这些是解释性活动指标，不是能力评分。
        </desc>
        {rings.map((ring) => (
          <polygon
            key={ring}
            className={styles.grid}
            points={items
              .map((_, index) => point(index, ring))
              .map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`)
              .join(" ")}
          />
        ))}
        {items.map((_, index) => {
          const [x, y] = point(index, 1);
          return (
            <line
              key={`axis-${index}`}
              className={styles.axis}
              x1={center}
              y1={center}
              x2={x}
              y2={y}
            />
          );
        })}
        <polygon className={styles.area} points={polygon} />
        {items.map((item, index) => {
          const [x, y] = point(
            index,
            Math.max(0, Math.min(100, item.value ?? 0)) / 100,
          );
          const [lx, ly] = point(index, 1.24);
          const anchor = lx > center + 4 ? "start" : lx < center - 4 ? "end" : "middle";
          return (
            <g key={item.key}>
              <circle className={styles.point} cx={x} cy={y} r={3} />
              <text className={styles.label} x={lx} y={ly} textAnchor={anchor}>
                {item.label}
              </text>
              <text className={styles.value} x={lx} y={ly + 13} textAnchor={anchor}>
                {item.value}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

function DimensionList({ items }: { items: DnaDimension[] }) {
  return (
    <ol className={styles.list} aria-label="Research DNA 维度定义与证据">
      {items.map((item) => (
        <li
          key={item.key}
          className={styles.item}
          data-testid="dna-dimension"
          data-key={item.key}
          data-status={item.status}
          data-value={item.value ?? "none"}
        >
          <details>
            <summary>
              <strong>{item.label}</strong>
              <span
                className={item.data_coverage ? styles.measured : styles.noData}
                data-testid="dna-coverage"
              >
                {item.data_coverage ? "有记录" : "无记录"}
              </span>
              <span data-testid="dna-value">
                {item.value !== null ? `${item.value} / ${item.cap}` : "无记录，不显示数值"}
              </span>
              <span className="muted small">（{SCOPE[item.scope] ?? item.scope}）</span>
            </summary>
            <p className={styles.definition} data-testid="dna-definition">
              {item.definition}
            </p>
            <p className={`muted small ${styles.formula}`} data-testid="dna-formula">
              公式：{item.formula}（上限 {item.cap}）
            </p>
            <p className="muted small" data-testid="dna-window">
              数据窗口：{windowText(item)}
            </p>
            {item.empty_reason && (
              <p className="muted small" data-testid="dna-empty-reason">
                无记录原因：{item.empty_reason}
              </p>
            )}
            <p className="muted small">证据（id 最多返回 50 个）：</p>
            <ul className={styles.evidence} data-testid="dna-evidence">
              {item.evidence.map((entry) => (
                <li key={entry.key}>
                  <span>
                    {entry.label}：<strong>{entry.count}</strong>
                    {entry.truncated ? "（已截断）" : ""}
                  </span>
                  {entry.ids.length > 0 && (
                    <ul className={styles.ids}>
                      {entry.ids.map((id) => (
                        <li key={id}>
                          <code>{id}</code>
                        </li>
                      ))}
                    </ul>
                  )}
                </li>
              ))}
            </ul>
          </details>
        </li>
      ))}
    </ol>
  );
}

function SelfAssessment({
  data,
  endpoint,
}: {
  data: Dna;
  endpoint: string;
}) {
  const [scores, setScores] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [applied, setApplied] = useState<DnaSelfAssessmentResult | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<ApiFailure | string | null>(null);

  const labels = new Map(data.dimensions.map((item) => [item.key, item.label]));

  async function apply() {
    const assessments = data.dimensions
      .filter((item) => scores[item.key] !== undefined && scores[item.key] !== "")
      .map((item) => ({
        key: item.key as DnaDimensionKey,
        score: Number(scores[item.key]),
        note: notes[item.key] ?? "",
      }));
    if (assessments.length === 0) {
      setError("请至少填写一个维度的自评。");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      setApplied(
        await sendJson<DnaSelfAssessmentResult>(`${endpoint}/self-assessment`, "POST", {
          assessments,
        }),
      );
    } catch (failure) {
      setError(failure instanceof ApiFailure ? failure : String(failure));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="stack" data-testid="dna-self-assessment">
      <h3>自评（可选，0–5）</h3>
      <p className="muted small" data-testid="dna-self-note">
        自评只在本次请求中返回，不写入数据库，刷新后丢失，也不并入任何指标。
      </p>
      <div className={styles.selfForm}>
        {data.dimensions.map((item) => (
          <div className={styles.selfRow} key={item.key}>
            <label htmlFor={`dna-score-${item.key}`}>{item.label}</label>
            <select
              id={`dna-score-${item.key}`}
              data-testid={`dna-self-score-${item.key}`}
              value={scores[item.key] ?? ""}
              onChange={(event) =>
                setScores((current) => ({ ...current, [item.key]: event.target.value }))
              }
            >
              <option value="">未填</option>
              {[0, 1, 2, 3, 4, 5].map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
            <label htmlFor={`dna-note-${item.key}`}>
              <span className="muted small">备注（可选，最多 500 字）</span>
              <input
                id={`dna-note-${item.key}`}
                data-testid={`dna-self-notes-${item.key}`}
                maxLength={500}
                value={notes[item.key] ?? ""}
                onChange={(event) =>
                  setNotes((current) => ({ ...current, [item.key]: event.target.value }))
                }
              />
            </label>
          </div>
        ))}
        <div>
          <button type="button" onClick={() => void apply()} disabled={saving}>
            {saving ? "应用中…" : "应用自评（仅本次展示）"}
          </button>
        </div>
      </div>
      {typeof error === "string" && (
        <p role="alert" className="muted small" data-testid="dna-self-error">
          {error}
        </p>
      )}
      {error instanceof ApiFailure && <ErrorNotice error={error} />}
      {applied && (
        <div className={styles.applied} data-testid="dna-self-applied">
          <p>
            已应用自评：
            {applied.assessments.length === 0
              ? "未填写"
              : applied.assessments
                  .map((item) => {
                    const label = labels.get(item.key as DnaDimensionKey) ?? item.key;
                    return `${label} ${item.score}${item.note ? `（${item.note}）` : ""}`;
                  })
                  .join("；")}
          </p>
          <p className="muted small">
            {applied.persisted
              ? "已保存。"
              : "未写入数据库；刷新后丢失，也不会并入任何计算指标。"}
          </p>
        </div>
      )}
    </div>
  );
}

export function ResearchDna({
  workspaceId,
  projectId,
}: {
  workspaceId?: string;
  projectId?: string;
}) {
  const endpoint = projectId
    ? `/projects/${projectId}/research-dna`
    : `/workspaces/${workspaceId}/research-dna`;
  const profile = useResource(() => api<Dna>(endpoint), endpoint);
  const data = profile.data;
  const measured = data?.dimensions.filter((item) => item.data_coverage) ?? [];

  return (
    <section className="panel stack" aria-label="科研 DNA" data-testid="research-dna">
      <h2>科研 DNA</h2>
      {profile.loading && <Loading />}
      {profile.error && <ErrorNotice error={profile.error} onRetry={profile.reload} />}
      {data && (
        <>
          <div className={styles.summary}>
            <p data-testid="dna-summary">{data.summary.headline}</p>
            <span className="muted small">
              {data.scope === "workspace" ? "工作区" : "项目"}视角 · 有记录{" "}
              {data.summary.measured} · 无记录 {data.summary.no_data} · 生成于{" "}
              {formatTime(data.generated_at)}
            </span>
            <span className="muted small" data-testid="dna-disclaimer">
              数值由真实记录按固定公式归一化到 0–100，不是能力判断。
            </span>
          </div>
          {measured.length === 0 && (
            <div className="empty" data-testid="dna-empty">
              当前范围没有可用于计算的活动记录；七个维度保持“无记录”，不显示 0 分或雷达图。
            </div>
          )}
          <Radar items={measured} />
          <DimensionList items={data.dimensions} />
          <SelfAssessment data={data} endpoint={endpoint} />
          <details className="caliber">
            <summary>计算口径</summary>
            <p>{data.disclaimer}</p>
            <p data-testid="dna-summary-rule">{data.summary.rule}</p>
          </details>
        </>
      )}
    </section>
  );
}
