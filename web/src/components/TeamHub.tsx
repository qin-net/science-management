"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { LabView } from "@/components/LabView";
import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { api } from "@/lib/api";
import type {
  CollaborationCandidate,
  CollaborationRecommendations,
  TeamDailyReport,
  TeamHub,
  TeamHubFeedback,
  TeamHubMeeting,
  TeamHubOutcome,
  TeamHubResource,
  OverlapEvidence,
  TeamProjectStatus,
  TeamReportItem,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

type Zone = "UTC" | "Asia/Shanghai";
type StatusFilter = "all" | "active" | "archived";

const STATUS_LABEL: Record<TeamProjectStatus, string> = {
  active: "进行中",
  archived: "已归档",
};

function dayIn(zone: Zone, offsetDays = 0): string {
  const point = new Date(Date.now() + offsetDays * 86_400_000);
  return new Intl.DateTimeFormat("sv-SE", { timeZone: zone }).format(point);
}

function timeIn(iso: string, zone: Zone): string {
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: zone,
    dateStyle: "short",
    timeStyle: "short",
    hour12: false,
  }).format(new Date(iso));
}

function StatusBadge({ status }: { status: TeamProjectStatus }) {
  return (
    <span className={`badge ${status === "archived" ? "cancelled" : "queued"}`}>
      {STATUS_LABEL[status]}
    </span>
  );
}

function MeetingList({
  items,
  empty,
  testId,
}: {
  items: TeamHubMeeting[];
  empty: string;
  testId: string;
}) {
  if (items.length === 0) {
    return <p className="muted small">{empty}</p>;
  }
  return (
    <ul className="list">
      {items.map((item) => (
        <li className="list-item" key={`${item.meeting_id}:${item.occurrence_id ?? ""}`} data-testid={testId}>
          <div className="row-between">
            <Link href={item.href}>{item.title}</Link>
            <StatusBadge status={item.project_status} />
          </div>
          <span className="muted small">{item.project_name}</span>
          <time className="muted small" dateTime={item.starts_at}>
            {formatTime(item.starts_at)}
          </time>
        </li>
      ))}
    </ul>
  );
}

function OutcomeList({
  items,
  truncated,
  empty,
  testId,
}: {
  items: TeamHubOutcome[];
  truncated: boolean;
  empty: string;
  testId: string;
}) {
  return (
    <div className="stack">
      {items.length === 0 ? (
        <p className="muted small">{empty}</p>
      ) : (
        <ul className="list">
          {items.map((item) => (
            <li className="list-item" key={`${item.href}:${item.at}:${item.title}`} data-testid={testId}>
              <div className="row-between">
                <Link href={item.href}>{item.title}</Link>
                <StatusBadge status={item.project_status} />
              </div>
              <span className="muted small">
                {item.project_name}
                {item.detail ? ` · ${item.detail}` : ""}
                {item.version != null ? ` · 第 ${item.version} 版` : ""}
              </span>
              <time className="muted small" dateTime={item.at}>
                {formatTime(item.at)}
              </time>
            </li>
          ))}
        </ul>
      )}
      {truncated && <p className="muted small">这一组只显示最近的若干条。</p>}
    </div>
  );
}

function ResourceList({ items, truncated }: { items: TeamHubResource[]; truncated: boolean }) {
  if (items.length === 0) {
    return <p className="muted small">这些项目还没有登记数据集、环境或结果附件。</p>;
  }
  return (
    <div className="stack">
      <ul className="list">
        {items.map((item) => (
          <li className="list-item" key={item.project_id} data-testid="team-hub-resource">
            <div className="row-between">
              <Link href={item.href}>{item.project_name}</Link>
              <StatusBadge status={item.project_status} />
            </div>
            <span className="muted small">
              数据集 {item.datasets} · 环境 {item.environments} · 结果附件 {item.artifacts}
            </span>
          </li>
        ))}
      </ul>
      {truncated && <p className="muted small">资源列表只显示计数最多的若干项目。</p>}
    </div>
  );
}

function FeedbackList({
  items,
  truncated,
  note,
}: {
  items: TeamHubFeedback[];
  truncated: boolean;
  note: string;
}) {
  return (
    <div className="stack">
      <p className="muted small">{note}</p>
      {items.length === 0 ? (
        <p className="muted small">还没有已保存的组会问题或待讨论事项。</p>
      ) : (
        <ul className="list">
          {items.map((item) => (
            <li
              className="list-item"
              key={`${item.report_id}:${item.kind}`}
              data-testid="team-hub-feedback"
            >
              <div className="row-between">
                <strong>{item.label}</strong>
                <StatusBadge status={item.project_status} />
              </div>
              <span className="muted small">
                {item.project_name} · 第 {item.version} 版 · {item.period_start} 至 {item.period_end}
              </span>
              <p className="note-body">
                {item.text}
                {item.text_truncated && <span className="muted">（已截断）</span>}
              </p>
              <Link href={item.href} className="muted small">
                查看项目周报
              </Link>
            </li>
          ))}
        </ul>
      )}
      {truncated && <p className="muted small">反馈只显示最新的若干条。</p>}
    </div>
  );
}

function HubSection({ workspaceId }: { workspaceId: string }) {
  const [status, setStatus] = useState<StatusFilter>("all");
  const [recentDays, setRecentDays] = useState(14);
  const hub = useResource(
    () =>
      api<TeamHub>(
        `/workspaces/${workspaceId}/team-hub?project_status=${status}&recent_days=${recentDays}`,
      ),
    `${workspaceId}:hub:${status}:${recentDays}`,
  );

  return (
    <section className="panel stack" aria-label="团队协作中心" data-testid="team-hub">
      <div className="row-between">
        <h2>团队协作中心</h2>
        <label className="small">
          项目范围
          <select
            data-testid="team-hub-filter-status"
            value={status}
            onChange={(event) => setStatus(event.target.value as StatusFilter)}
          >
            <option value="all">全部</option>
            <option value="active">进行中</option>
            <option value="archived">已归档</option>
          </select>
        </label>
      </div>
      <p className="muted small" data-testid="team-hub-privacy">
        {hub.data?.privacy_note ??
          "只聚合本工作区内共享的团队对象，不读取笔记正文、用户私人记忆或其他工作区。"}
      </p>
      <label className="small">
        最近组会回看
        <select
          value={recentDays}
          onChange={(event) => setRecentDays(Number(event.target.value))}
        >
          <option value={7}>7 天</option>
          <option value={14}>14 天</option>
          <option value={30}>30 天</option>
          <option value={0}>不显示</option>
        </select>
      </label>
      {hub.loading && <Loading />}
      {hub.error && <ErrorNotice error={hub.error} onRetry={hub.reload} />}
      {hub.data && (
        <div className="stack" data-testid="team-hub-content">
          <p className="small" data-testid="team-hub-counts">
            项目 {hub.data.projects.total} 个（进行中 {hub.data.projects.active}，已归档{" "}
            {hub.data.projects.archived}）
          </p>
          {hub.data.projects.total === 0 && (
            <div className="empty" data-testid="team-hub-empty">
              这个工作区还没有项目。
            </div>
          )}
          {hub.data.projects.items.length > 0 && (
            <div className="stack">
              <h3>项目</h3>
              <ul className="list">
                {hub.data.projects.items.map((project) => (
                  <li className="list-item" key={project.id} data-testid="team-hub-project">
                    <div className="row-between">
                      <Link href={project.href}>{project.name}</Link>
                      <StatusBadge status={project.status} />
                    </div>
                    <span className="muted small">
                      更新于 {formatTime(project.updated_at)}
                      {project.read_only ? " · 只读" : ""}
                    </span>
                  </li>
                ))}
              </ul>
              {hub.data.projects.truncated && (
                <p className="muted small">项目列表只显示最近的若干项。</p>
              )}
            </div>
          )}

          <div className="grid-2">
            <div className="stack">
              <h3>即将开始</h3>
              <MeetingList
                items={hub.data.meetings.upcoming}
                empty="没有即将开始的组会。"
                testId="team-hub-meeting"
              />
              {hub.data.meetings.truncated_upcoming && (
                <p className="muted small">只显示最近的若干场。</p>
              )}
            </div>
            <div className="stack">
              <h3>最近组会</h3>
              <MeetingList
                items={hub.data.meetings.recent}
                empty="所选时间内没有已开始的组会。"
                testId="team-hub-meeting"
              />
              {hub.data.meetings.truncated_recent && (
                <p className="muted small">只显示最近的若干场。</p>
              )}
            </div>
          </div>

          <div className="stack">
            <h3>成果</h3>
            <h4>稿件</h4>
            <OutcomeList
              items={hub.data.outcomes.manuscripts}
              truncated={hub.data.outcomes.truncated_manuscripts}
              empty="还没有已保存的稿件版本。"
              testId="team-hub-outcome"
            />
            <h4>组会成果包</h4>
            <OutcomeList
              items={hub.data.outcomes.deliveries}
              truncated={hub.data.outcomes.truncated_deliveries}
              empty="还没有归档的组会成果包。"
              testId="team-hub-outcome"
            />
            <h4>投稿目标</h4>
            <OutcomeList
              items={hub.data.outcomes.submissions}
              truncated={hub.data.outcomes.truncated_submissions}
              empty="还没有登记投稿目标。"
              testId="team-hub-outcome"
            />
          </div>

          <div className="stack">
            <h3>资源</h3>
            <p className="small" data-testid="team-hub-resource-totals">
              数据集 {hub.data.resources.datasets} · 环境 {hub.data.resources.environments} · 结果附件{" "}
              {hub.data.resources.artifacts}
            </p>
            <ResourceList items={hub.data.resources.items} truncated={hub.data.resources.truncated} />
          </div>

          <div className="stack">
            <h3>反馈</h3>
            <FeedbackList
              items={hub.data.feedback.items}
              truncated={hub.data.feedback.truncated}
              note={hub.data.feedback.note}
            />
          </div>
        </div>
      )}
    </section>
  );
}

function ReportItemLink({ item, zone }: { item: TeamReportItem; zone: Zone }) {
  return (
    <li className="list-item" data-testid="team-report-item">
      <div className="row-between">
        <Link href={item.href}>
          {item.label}
          {item.title ? ` · ${item.title}` : ""}
        </Link>
        <StatusBadge status={item.project_status} />
      </div>
      <span className="muted small">
        {item.project_name} · {item.actor_name}
      </span>
      <time className="muted small" dateTime={item.created_at}>
        {timeIn(item.created_at, zone)}
      </time>
    </li>
  );
}

function ReportSection({ workspaceId }: { workspaceId: string }) {
  const [zone, setZone] = useState<Zone>("Asia/Shanghai");
  const [start, setStart] = useState(() => dayIn("Asia/Shanghai", -6));
  const [end, setEnd] = useState(() => dayIn("Asia/Shanghai"));
  useEffect(() => {
    // Keep a valid window when the user moves a boundary past the other one.
    if (start > end) setEnd(start);
  }, [start, end]);
  const report = useResource(
    () =>
      api<TeamDailyReport>(
        `/workspaces/${workspaceId}/team-daily-report?start=${start}&end=${end}&timezone=${zone}`,
      ),
    `${workspaceId}:report:${start}:${end}:${zone}`,
  );
  const items = new Map((report.data?.items ?? []).map((item) => [item.event_id, item]));
  const resolve = (ids: string[]): TeamReportItem[] =>
    ids.map((id) => items.get(id)).filter(Boolean) as TeamReportItem[];

  return (
    <section className="panel stack" aria-label="团队日报" data-testid="team-daily-report">
      <h2>团队日报</h2>
      <p className="muted small" data-testid="team-report-privacy">
        {report.data?.privacy_note ??
          "只统计本工作区内共享的项目活动；个人阅读标记、私人记忆和其他工作区不会出现。"}
      </p>
      <div className="grid-2">
        <label>
          起始日期
          <input type="date" value={start} onChange={(event) => setStart(event.target.value)} />
        </label>
        <label>
          结束日期
          <input type="date" value={end} onChange={(event) => setEnd(event.target.value)} />
        </label>
      </div>
      <label>
        显示时区
        <select value={zone} onChange={(event) => setZone(event.target.value as Zone)}>
          <option value="Asia/Shanghai">Asia/Shanghai</option>
          <option value="UTC">UTC</option>
        </select>
      </label>
      {report.loading && <Loading />}
      {report.error && <ErrorNotice error={report.error} onRetry={report.reload} />}
      {report.data && (
        <div className="stack" data-testid="team-report-content">
          <p className="small" data-testid="team-report-totals">
            {report.data.totals.events} 条活动 · {report.data.totals.members} 位成员 ·{" "}
            {report.data.totals.projects} 个项目 · {report.data.totals.days} 天
            {report.data.totals.truncated ? "（已截断）" : ""}
          </p>
          <p className="muted small">{report.data.totals.note}</p>
          {report.data.totals.truncated && (
            <p className="notice info small" data-testid="team-report-truncated">
              活动超过 200 条，只返回前 200 条。
            </p>
          )}
          {report.data.status === "empty" ? (
            <div className="empty" data-testid="team-report-empty">
              该窗口没有团队活动。
            </div>
          ) : (
            <>
              <div className="stack">
                <h3>按成员</h3>
                <ul className="list">
                  {report.data.by_member.map((group) => (
                    <li
                      className="list-item"
                      key={group.actor_id ?? "unknown"}
                      data-testid="team-report-member"
                    >
                      <div className="row-between">
                        <strong>{group.actor_name}</strong>
                        <span className="muted small">{group.event_count} 条</span>
                      </div>
                      <ul className="list">
                        {resolve(group.event_ids).map((item) => (
                          <ReportItemLink key={item.event_id} item={item} zone={zone} />
                        ))}
                      </ul>
                    </li>
                  ))}
                </ul>
              </div>
              <div className="stack">
                <h3>按项目</h3>
                <ul className="list">
                  {report.data.by_project.map((group) => (
                    <li
                      className="list-item"
                      key={group.project_id}
                      data-testid="team-report-project"
                    >
                      <div className="row-between">
                        <Link href={`/projects/${group.project_id}`}>{group.project_name}</Link>
                        <span className="muted small">{group.event_count} 条</span>
                      </div>
                      <StatusBadge status={group.project_status} />
                    </li>
                  ))}
                </ul>
              </div>
            </>
          )}
        </div>
      )}
    </section>
  );
}

function EvidenceLinks({ items }: { items: OverlapEvidence[] }) {
  if (items.length === 0) return null;
  return (
    <span className="small">
      {items.map((item) => (
        <Link key={`${item.kind}:${item.id}:${item.label}`} href={item.href} className="muted">
          [{item.label}]
        </Link>
      ))}
    </span>
  );
}

function Candidate({ item }: { item: CollaborationCandidate }) {
  const { overlap } = item;
  return (
    <li className="list-item" data-testid="team-recommendation">
      <div className="row-between">
        <strong data-testid="team-recommendation-member">{item.member.display_name}</strong>
        <span className="muted small">交集分数 {item.score}</span>
      </div>
      <p data-testid="team-recommendation-reason">{item.reason}</p>
      <div className="stack">
        {overlap.projects.length > 0 && (
          <span className="small">
            共同项目：
            {overlap.projects.map((project) => (
              <Link key={project.id} href={project.href} className="muted">
                [{project.name}]
              </Link>
            ))}
          </span>
        )}
        {overlap.topics.length > 0 && (
          <div className="small" data-testid="team-recommendation-topics">
            共同主题：
            {overlap.topics.map((topic) => (
              <span key={topic.label} className="muted">
                「{topic.label}」 <EvidenceLinks items={topic.mine} />
              </span>
            ))}
          </div>
        )}
        {overlap.papers.length > 0 && (
          <div className="small" data-testid="team-recommendation-papers">
            共同文献：
            {overlap.papers.map((paper) => (
              <span key={paper.title} className="muted">
                《{paper.title}》 <EvidenceLinks items={paper.mine} />
              </span>
            ))}
          </div>
        )}
        {overlap.methods.length > 0 && (
          <div className="small" data-testid="team-recommendation-methods">
            相近方法：
            {overlap.methods.map((method) => (
              <span key={`${method.dimension}:${method.term}`} className="muted">
                {method.dimension} · {method.mine[0]?.label ?? method.term}{" "}
                <EvidenceLinks items={method.mine} />
              </span>
            ))}
          </div>
        )}
      </div>
      <p className="muted small" data-testid="team-recommendation-privacy">
        {item.privacy_note}
      </p>
    </li>
  );
}

function RecommendationsSection({ workspaceId }: { workspaceId: string }) {
  const recommendations = useResource(
    () =>
      api<CollaborationRecommendations>(
        `/workspaces/${workspaceId}/collaboration-recommendations?limit=10`,
      ),
    `${workspaceId}:recommendations`,
  );
  return (
    <section className="panel stack" aria-label="合作推荐" data-testid="team-recommendations">
      <h2>合作推荐</h2>
      <p className="muted small" data-testid="team-recommendations-privacy">
        {recommendations.data?.privacy.note ??
          "只使用工作区内共享字段的确定性关键词交集，不调用模型，也不授予访问权限。"}
      </p>
      {recommendations.loading && <Loading />}
      {recommendations.error && (
        <ErrorNotice error={recommendations.error} onRetry={recommendations.reload} />
      )}
      {recommendations.data && (
        <div className="stack">
          {recommendations.data.items.length === 0 ? (
            <div className="empty" data-testid="team-recommendations-empty">
              {recommendations.data.reason === "no_members"
                ? "这个工作区还没有其他成员。"
                : "暂时没有找到有真实研究交集的成员。"}
            </div>
          ) : (
            <ul className="list">
              {recommendations.data.items.map((item) => (
                <Candidate key={item.member_id} item={item} />
              ))}
            </ul>
          )}
          {recommendations.data.truncated && (
            <p className="muted small">候选较多，只显示分数最高的若干位。</p>
          )}
          {recommendations.data.signals_truncated && (
            <p className="muted small">共享资料很多，推荐只基于有界的一部分对象。</p>
          )}
          <details>
            <summary className="small">隐私范围</summary>
            <p className="muted small">
              使用：{recommendations.data.privacy.uses.join("、")}
            </p>
            <p className="muted small">
              排除：{recommendations.data.privacy.excludes.join("、")}
            </p>
          </details>
        </div>
      )}
    </section>
  );
}

export function TeamHub({ workspaceId }: { workspaceId: string }) {
  return (
    <div className="stack" data-testid="team-workspace">
      <LabView key={`lab:${workspaceId}`} workspaceId={workspaceId} />
      <HubSection key={`hub:${workspaceId}`} workspaceId={workspaceId} />
      <ReportSection key={`report:${workspaceId}`} workspaceId={workspaceId} />
      <RecommendationsSection key={`rec:${workspaceId}`} workspaceId={workspaceId} />
    </div>
  );
}
