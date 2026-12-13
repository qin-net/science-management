"use client";

import Link from "next/link";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api } from "@/lib/api";
import type {
  DigitalTwin,
  DigitalTwinCoverage,
  DigitalTwinCoverageGroup,
  DigitalTwinRhythm,
  DigitalTwinRhythmBucket,
  DigitalTwinSource,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";
import styles from "./DigitalTwinPanel.module.css";

const ACTIVITY_REASONS: Record<string, string> = {
  no_recorded_activity: "近 90 天没有你创建或署名的记录",
  insufficient_activity: "记录少于最小样本，不计算占比",
};

const COVERAGE_REASONS: Record<string, string> = {
  no_papers: "作用域内还没有文献",
  small_sample: "文献少于最小样本，不计算占比",
};

const RHYTHM_REASONS: Record<string, string> = {
  no_events: "近 90 天没有你操作的项目事件",
  small_sample: "事件少于最小样本，不计算占比",
};

const KIND_LABELS: Record<string, string> = {
  paper_version: "文献版本",
  paper: "文献",
  note: "笔记",
  experiment_run: "实验运行",
  task: "任务",
  manuscript_version: "稿件版本",
  meeting: "组会",
  research_event: "事件",
};

function statusText(status: "ok" | "insufficient", reason: string | null): string {
  if (status === "ok") return "有足够数据";
  return reason ? "数据不足" : "数据不足";
}

function reasonText(reason: string | null, messages: Record<string, string>): string {
  return (reason && messages[reason]) || "数据不足";
}

function Bar({
  label,
  count,
  percent,
  testId,
  dataKey,
}: {
  label: string;
  count: number;
  percent: number | null;
  testId: string;
  dataKey: string;
}) {
  return (
    <li className={styles.barRow} data-testid={testId} data-key={dataKey} data-count={count}>
      <span className={styles.barLabel}>{label}</span>
      <span className={styles.track} aria-hidden="true">
        <span className={styles.fill} style={{ width: `${percent ?? 0}%` }} />
      </span>
      <span className={styles.barValue} data-testid={`${testId}-value`}>
        {count}
        {percent === null ? " · 不计占比" : ` · ${percent}%`}
      </span>
    </li>
  );
}

function Activity({ data }: { data: DigitalTwin["activity"] }) {
  return (
    <div className="stack" data-testid="digital-twin-activity" data-status={data.status}>
      <h3>行为模式</h3>
      <p className="muted small" data-testid="digital-twin-activity-window">
        近 {data.window.days} 天（{formatTime(data.window.since)} 至{" "}
        {formatTime(data.window.until)}，UTC）· 共 {data.total} 条 ·{" "}
        {statusText(data.status, data.reason)}
        {data.status !== "ok" && `：${reasonText(data.reason, ACTIVITY_REASONS)}`}
      </p>
      <ul className={styles.bars}>
        {data.sources.map((item: DigitalTwinSource) => (
          <Bar
            key={item.key}
            label={item.label}
            count={item.count}
            percent={item.percent}
            testId="digital-twin-source"
            dataKey={item.key}
          />
        ))}
      </ul>
    </div>
  );
}

function GroupList({
  title,
  groups,
  testId,
  emptyReason,
}: {
  title: string;
  groups: DigitalTwinCoverageGroup[];
  testId: string;
  emptyReason: string | null;
}) {
  return (
    <div className="stack">
      <h4>{title}</h4>
      {groups.length === 0 ? (
        <p className="muted small" data-testid={`${testId}-empty`}>
          {reasonText(emptyReason, COVERAGE_REASONS)}
        </p>
      ) : (
        <ul className={styles.bars}>
          {groups.map((group) => (
            <Bar
              key={group.key}
              label={group.label}
              count={group.count}
              percent={group.percent}
              testId={testId}
              dataKey={group.key}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function Coverage({ data }: { data: DigitalTwinCoverage }) {
  return (
    <div className="stack" data-testid="digital-twin-coverage" data-status={data.status}>
      <h3>专长与覆盖图</h3>
      <p className="muted small" data-testid="digital-twin-coverage-summary">
        扫描 {data.total_papers} 篇文献 · 最小样本 {data.minimum_sample} ·{" "}
        {statusText(data.status, data.reason)}
        {data.status !== "ok" && `：${reasonText(data.reason, COVERAGE_REASONS)}`}
        {data.truncated && " · 已达到扫描上限，数字不是全量"}
      </p>
      <div className="grid-2">
        <GroupList
          title="按来源"
          groups={data.by_venue}
          testId="digital-twin-venue"
          emptyReason={data.reason}
        />
        <GroupList
          title="按年份"
          groups={data.by_year}
          testId="digital-twin-year"
          emptyReason={data.reason}
        />
      </div>
    </div>
  );
}

function BucketList({
  title,
  buckets,
  testId,
  emptyReason,
}: {
  title: string;
  buckets: DigitalTwinRhythmBucket[];
  testId: string;
  emptyReason: string | null;
}) {
  const max = buckets.reduce((best, bucket) => Math.max(best, bucket.count), 0);
  return (
    <div className="stack">
      <h4>{title}</h4>
      {max === 0 ? (
        <p className="muted small" data-testid={`${testId}-empty`}>
          {reasonText(emptyReason, RHYTHM_REASONS)}
        </p>
      ) : (
        <ul className={`${styles.bars} ${buckets.length > 12 ? styles.barsTwo : ""}`}>
          {buckets.map((bucket) => (
            <Bar
              key={bucket.key}
              label={bucket.label}
              count={bucket.count}
              percent={bucket.percent}
              testId={testId}
              dataKey={bucket.key}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function Rhythm({ data }: { data: DigitalTwinRhythm }) {
  return (
    <div className="stack" data-testid="digital-twin-rhythm" data-status={data.status}>
      <h3>工作节奏（UTC）</h3>
      <p className="muted small" data-testid="digital-twin-rhythm-summary">
        共 {data.total_events} 条事件 · {data.active_days} 个活跃日 · {data.active_weeks} 个活跃周 ·{" "}
        {statusText(data.status, data.reason)}
        {data.status !== "ok" && `：${reasonText(data.reason, RHYTHM_REASONS)}`}
        {data.truncated && " · 已达到扫描上限，数字不是全量"}
      </p>
      <p className="small" data-testid="digital-twin-peak">
        {data.peak_weekday === null || data.peak_hour === null
          ? "暂无峰值"
          : `峰值：${data.weekday.find((item) => item.key === data.peak_weekday)?.label ?? data.peak_weekday} · ${data.peak_hour} 时`}
      </p>
      <div className="grid-2">
        <BucketList
          title="按星期"
          buckets={data.weekday}
          testId="digital-twin-weekday"
          emptyReason={data.reason}
        />
        <BucketList
          title="按小时"
          buckets={data.hour}
          testId="digital-twin-hour"
          emptyReason={data.reason}
        />
      </div>
    </div>
  );
}

export function DigitalTwinPanel({
  workspaceId,
  projectId,
}: {
  workspaceId?: string;
  projectId?: string;
}) {
  const endpoint = projectId
    ? `/projects/${projectId}/digital-twin`
    : `/workspaces/${workspaceId}/digital-twin`;
  const result = useResource(() => api<DigitalTwin>(endpoint), endpoint);
  const data = result.data;
  const readOnlyProject = data?.scope === "project" && (data.projects.archived ?? 0) > 0;

  return (
    <section className="panel stack" data-testid="digital-twin">
      <div className="row-between">
        <div className="row">
          <h2>学术数字孪生</h2>
          {readOnlyProject && (
            <span className="badge cancelled" data-testid="digital-twin-read-only">
              已归档，只读
            </span>
          )}
        </div>
        <button onClick={() => void result.reload()}>刷新</button>
      </div>
      <p className="muted small" data-testid="digital-twin-disclaimer">
        {data?.disclaimer ??
          "这是根据已记录活动生成的只读描述，不是能力评分、排名或预测；不调用模型，不推断没有记录的信息。"}
      </p>
      {result.loading && <Loading />}
      {result.error && <ErrorNotice error={result.error} onRetry={result.reload} />}
      {data && (
        <>
          <p className="muted small" data-testid="digital-twin-status">
            {data.researcher_name} · {data.scope === "workspace" ? "工作区" : "项目"}「
            {data.scope_name}」 · 活跃项目 {data.projects.active} · 已归档项目{" "}
            {data.projects.archived} · 生成于 {formatTime(data.generated_at)}
          </p>
          <Activity data={data.activity} />
          <Coverage data={data.coverage} />
          <Rhythm data={data.rhythm} />
          <div className="stack" data-testid="digital-twin-evidence">
            <h3>证据</h3>
            {data.evidence.length === 0 ? (
              <p className="muted small" data-testid="digital-twin-evidence-empty">
                没有可引用的记录
              </p>
            ) : (
              <ul className="list">
                {data.evidence.map((ref) => (
                  <li
                    className="row small"
                    key={`${ref.kind}:${ref.id}`}
                    data-testid="digital-twin-evidence-item"
                    data-kind={ref.kind}
                  >
                    <span className="badge cancelled">
                      {KIND_LABELS[ref.kind] ?? ref.kind}
                    </span>
                    {ref.route ? (
                      <Link href={ref.route}>{ref.label}</Link>
                    ) : (
                      <span>{ref.label}</span>
                    )}
                    <span className="muted">{formatTime(ref.occurred_at)}</span>
                  </li>
                ))}
              </ul>
            )}
            <p className="muted small">
              只展示最多 {data.limits.evidence_total} 条证据；每条记录 id 来自数据库。
            </p>
          </div>
          <details className="caliber">
            <summary>计算口径</summary>
            <p data-testid="digital-twin-activity-rule">{data.activity.rule}</p>
            <p data-testid="digital-twin-coverage-rule">{data.coverage.rule}</p>
            <p data-testid="digital-twin-rhythm-rule">{data.rhythm.rule}</p>
          </details>
        </>
      )}
    </section>
  );
}
