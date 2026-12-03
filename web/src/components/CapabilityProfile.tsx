"use client";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api } from "@/lib/api";
import type { CapabilityDimension, CapabilityProfile as Profile } from "@/lib/types";
import { useResource } from "@/lib/useResource";
import styles from "./CapabilityProfile.module.css";

const REASONS: Record<string, string> = {
  no_current_pdfs: "活跃项目里还没有当前 PDF",
  no_tracked_chapters: "活跃项目还没有记录章节的当前稿件",
  no_assigned_tasks: "没有分给你的任务",
  all_tasks_cancelled: "分给你的任务都已取消",
  no_experiments: "近 90 天没有你登记的实验运行",
  no_active_projects: "工作区没有活跃项目",
};

const BASIS: Record<string, string> = {
  current_versions: "当前 PDF 版本",
  current_manuscripts: "当前稿件版本",
  current_tasks: "当前任务列表",
  last_90_days: "近 90 天",
};

function reasonText(item: CapabilityDimension): string {
  if (item.status === "ok") return "";
  if (item.reason === "small_sample") {
    return `样本不足：分母 ${item.denominator}，至少需要 ${item.minimum_sample}`;
  }
  return (item.reason && REASONS[item.reason]) || "数据不足";
}

function windowText(item: CapabilityDimension): string {
  const since = item.window.since ? `${formatTime(item.window.since)} 至 ` : "";
  return `${BASIS[item.window.basis] ?? item.window.basis}（${since}${formatTime(item.window.until)}）`;
}

function valueText(item: CapabilityDimension): string {
  return `${item.numerator} / ${item.denominator} ${item.unit}`;
}

/** Only dimensions with enough data enter the radar; small samples must not shape it. */
function Radar({ items }: { items: CapabilityDimension[] }) {
  if (items.length < 3) {
    return (
      <p className="muted small" data-testid="capability-radar-skip">
        有足够数据的维度少于 3 个，暂不绘制雷达图，避免用少量样本画出误导形状。以下表格列出全部维度。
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
    .map((item, index) => point(index, Math.min(100, Math.max(0, item.percent ?? 0))))
    .map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`)
    .join(" ");
  return (
    <div className={styles.radarWrap}>
      <svg
        className={styles.radar}
        viewBox={`0 0 ${size} ${size}`}
        role="img"
        aria-label="科研能力画像雷达图，只包含有足够数据的维度"
        data-testid="capability-radar"
      >
        <title>科研能力画像雷达图</title>
        <desc>
          {items
            .map((item) => `${item.label} ${item.percent}%（${item.numerator}/${item.denominator}）`)
            .join("；")}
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
          const [x, y] = point(index, Math.min(100, Math.max(0, item.percent ?? 0)));
          const [lx, ly] = point(index, 1.24);
          const anchor = lx > center + 4 ? "start" : lx < center - 4 ? "end" : "middle";
          return (
            <g key={item.key}>
              <circle className={styles.point} cx={x} cy={y} r={3} />
              <text className={styles.label} x={lx} y={ly} textAnchor={anchor}>
                {item.label}
              </text>
              <text className={styles.value} x={lx} y={ly + 13} textAnchor={anchor}>
                {item.percent}%
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

function DimensionTable({ items }: { items: CapabilityDimension[] }) {
  return (
    <div className={styles.tableWrap}>
      <table className={styles.table} aria-label="科研能力画像维度明细" data-testid="capability-table">
        <thead>
          <tr>
            <th scope="col">维度</th>
            <th scope="col">状态</th>
            <th scope="col">分子 / 分母</th>
            <th scope="col">数据窗口</th>
            <th scope="col">样本 / 最小样本</th>
            <th scope="col">证据</th>
            <th scope="col">计算规则</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr
              key={item.key}
              data-testid="capability-dimension"
              data-key={item.key}
              data-status={item.status}
              data-percent={item.percent ?? "none"}
            >
              <th scope="row">
                {item.label}
                <span className="muted small">（{item.scope === "user" ? "个人" : "活跃项目"}）</span>
              </th>
              <td
                className={item.status === "ok" ? styles.statusOk : styles.statusInsufficient}
                data-testid="capability-status"
              >
                {item.status === "ok" ? "有足够数据" : "数据不足"}
                {item.status !== "ok" && (
                  <span className="muted small" data-testid="capability-insufficient">
                    {" "}
                    {reasonText(item)}
                  </span>
                )}
              </td>
              <td data-testid="capability-value">
                {valueText(item)}
                {item.percent !== null && (
                  <strong data-testid="capability-percent"> · {item.percent}%</strong>
                )}
              </td>
              <td className="muted small" data-testid="capability-window">
                {windowText(item)}
              </td>
              <td className="muted small" data-testid="capability-sample">
                {item.sample_size} / 最小 {item.minimum_sample}
              </td>
              <td className="muted small" data-testid="capability-evidence">
                {item.evidence.map((entry) => `${entry.label} ${entry.count}`).join(" · ")}
              </td>
              <td className={`muted small ${styles.rule}`} data-testid="capability-rule">
                {item.rule}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function CapabilityProfile({ workspaceId }: { workspaceId: string }) {
  const endpoint = `/workspaces/${workspaceId}/capability-profile`;
  const profile = useResource(() => api<Profile>(endpoint), endpoint);
  const data = profile.data;
  const measured = data?.dimensions.filter((item) => item.status === "ok") ?? [];

  return (
    <section className="panel stack" aria-label="科研能力画像" data-testid="capability-profile">
      <h2>科研能力画像</h2>
      {profile.loading && <Loading />}
      {profile.error && <ErrorNotice error={profile.error} onRetry={profile.reload} />}
      {data && (
        <>
          <div className={styles.summary}>
            <p data-testid="capability-summary">{data.summary.headline}</p>
            <span className="muted small">
              共 {data.summary.total} 个维度 · 有足够数据 {data.summary.measured} · 数据不足{" "}
              {data.summary.insufficient} · 生成于 {formatTime(data.generated_at)}
            </span>
            <span className="muted small" data-testid="capability-summary-rule">
              {data.summary.rule}
            </span>
          </div>
          <Radar items={measured} />
          <DimensionTable items={data.dimensions} />
        </>
      )}
    </section>
  );
}
