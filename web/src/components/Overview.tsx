import Link from "next/link";

import { WaitingFor } from "@/components/TaskDependencies";
import { PRIORITY_LABELS, STATUS_LABELS } from "@/lib/taskLabels";
import { formatTime } from "@/components/ui";
import { EVENT_LABELS } from "@/lib/events";
import { meetingZoneLabel } from "@/lib/meetingTime";
import type {
  Overview as OverviewData,
  OverviewProject,
  ReadingCoverage,
  TaskStatus,
} from "@/lib/types";
import styles from "./Overview.module.css";

const STATUSES: TaskStatus[] = [
  "todo",
  "doing",
  "blocked",
  "done",
  "cancelled",
];

function readingFraction(coverage: ReadingCoverage): string {
  return coverage.current_versions
    ? `${coverage.read_versions} / ${coverage.current_versions}`
    : "暂无 PDF";
}

// Every number here is computed by the server; this file only lays them out.
export function Totals({ data }: { data: OverviewData }) {
  const { totals } = data;
  const cells: [string, string, number | string][] = [
    ["projects", "活跃项目", totals.active_projects],
    ["papers", "文献", totals.papers],
    ["parsed", "已解析文献", totals.parsed_papers],
    ["noted", "有笔记的文献", totals.noted_papers],
    ["open", "未完成任务", totals.open_tasks],
    ["overdue", "逾期任务", totals.overdue_tasks],
  ];
  if (data.reading_coverage) {
    const coverage = data.reading_coverage;
    cells.splice(3, 0, [
      "read",
      coverage.current_versions ? "我读过 / 当前 PDF" : "我读过（暂无 PDF）",
      coverage.current_versions ? readingFraction(coverage) : "—",
    ]);
  }
  return (
    <div className="totals" data-testid="overview-totals">
      {cells.map(([key, label, value]) => (
        <div
          className="total"
          key={key}
          data-testid="overview-total"
          data-key={key}
          data-alert={key === "overdue" && Number(value) > 0 ? "true" : undefined}
        >
          <span className="total-value">{value}</span>
          <span className="muted small">{label}</span>
        </div>
      ))}
      {totals.archived_projects > 0 && (
        <span className="muted small" data-testid="overview-archived">
          另有 {totals.archived_projects} 个已归档项目（不计入任务数）
        </span>
      )}
    </div>
  );
}

export function ProjectCounts({
  project,
}: {
  project: OverviewProject | undefined;
}) {
  if (!project) return null;
  const progress = project.status === "active" ? project.progress : null;
  return (
    <div data-testid="project-counts">
      {progress && <ProjectProgress progress={progress} project={project} />}
      {project.writing_progress && (
        <ProjectWritingProgress projectId={project.id} writing={project.writing_progress} />
      )}
      <span className="muted small">
        文献 {project.paper_count}（已解析 {project.parsed_paper_count}，有笔记 {project.noted_paper_count}）
        {project.reading_coverage && (
          <span data-testid="project-reading-coverage">
            {" · "}我读过 {readingFraction(project.reading_coverage)}
          </span>
        )}
        {STATUSES.map(
          (status) => ` · ${STATUS_LABELS[status]} ${project.tasks[status]}`,
        )}
        {(!progress || progress.percent === null) && ` · 逾期 ${project.tasks.overdue}`}
        {project.last_activity_at
          ? ` · 最近活动 ${formatTime(project.last_activity_at)}`
          : " · 暂无活动"}
      </span>
      {project.reading_topics && project.reading_topics.length > 0 && (
        <span className="muted small" data-testid="project-reading-topics">
          {" · "}方向覆盖：
          {project.reading_topics.map((topic, index) => (
            <span key={topic.term} data-testid="project-reading-topic">
              {index > 0 ? "、" : ""}
              {topic.term} {topic.read_papers}/{topic.papers}
            </span>
          ))}
        </span>
      )}
    </div>
  );
}

function ProjectWritingProgress({ projectId, writing }: {
  projectId: string;
  writing: NonNullable<OverviewProject["writing_progress"]>;
}) {
  const hasReadableDraft = writing.drafted + writing.outline_only > 0;
  const citations = writing.current_citations + writing.unchecked_citations;
  return (
    <div className={styles.progress} data-testid="project-writing-progress">
      <div className={styles.readout}>
        <strong>写作进度</strong>
        <Link className="small" href={`/projects/${projectId}/planning#project-questions`}>查看稿件</Link>
      </div>
      {writing.manuscripts === 0 ? (
        <span className="muted small">暂无稿件</span>
      ) : (
        <>
          <span className="muted small">
            {writing.manuscripts} 份稿件 · 已有草稿 {writing.drafted} · 仅大纲 {writing.outline_only}
            {writing.unknown > 0 && ` · 版本待核对 ${writing.unknown}`}
          </span>
          <span className="small" data-testid="project-chapter-count">
            {writing.chapters > 0
              ? `已确认章节 ${writing.confirmed_chapters} / ${writing.chapters}`
              : "未记录章节范围"}
            {writing.chapters > 0 && writing.tracked_manuscripts < writing.manuscripts
              && `（覆盖 ${writing.tracked_manuscripts} / ${writing.manuscripts} 份稿件）`}
          </span>
          {hasReadableDraft && (
            <span className="muted small">
              {citations > 0
                ? `当前出处 ${writing.current_citations} · 待核对出处 ${writing.unchecked_citations}`
                : "已载入的稿件未附原文出处"}
            </span>
          )}
          {writing.latest_saved_at && (
            <span className="muted small">最近保存 {formatTime(writing.latest_saved_at)}</span>
          )}
        </>
      )}
    </div>
  );
}

function ProjectProgress({ progress, project }: {
  progress: NonNullable<OverviewProject["progress"]>;
  project: Pick<OverviewProject, "id" | "name">;
}) {
  const { milestones } = progress;
  const milestoneCount = milestones ? milestones.accepted + milestones.planned : 0;
  return (
    <div className={styles.progress} data-testid="project-progress">
      {progress.percent === null ? (
        <span className="muted small">
          任务进度：未开始统计
          {progress.empty_reason === "all_cancelled" ? "（任务均已取消）" : "（暂无任务）"}
        </span>
      ) : (
        <>
          <div className={styles.readout}>
            <strong>任务进度 {progress.percent}%</strong>
            <span className="muted small">已完成 {progress.completed_tasks} / {progress.eligible_tasks}</span>
          </div>
          <progress
            className={styles.meter}
            aria-label={`${project.name}的任务完成进度`}
            value={progress.completed_tasks}
            max={progress.eligible_tasks}
          />
          <div
            className={`small ${styles.risk}`}
            data-attention={progress.waiting_tasks + progress.overdue_tasks > 0}
          >
            等待前置 {progress.waiting_tasks} · 逾期 {progress.overdue_tasks}
          </div>
        </>
      )}
      {milestones && (
        <div className={styles.progress} data-testid="project-milestone-progress">
          <div className={styles.readout}>
            <strong>里程碑进度</strong>
            <span className="muted small">
              {milestoneCount ? `已验收 ${milestones.accepted} / ${milestoneCount}` : "暂无里程碑"}
            </span>
            <Link className="small" href={`/projects/${project.id}/planning#milestones`}>查看里程碑</Link>
          </div>
          {milestoneCount > 0 && (
            <>
              <progress
                className={styles.meter}
                aria-label={`${project.name}的里程碑验收进度`}
                value={milestones.accepted}
                max={milestoneCount}
              />
              <span className={`small ${styles.risk}`} data-attention={milestones.overdue > 0}>
                待验收 {milestones.planned} · 逾期 {milestones.overdue}
              </span>
            </>
          )}
        </div>
      )}
    </div>
  );
}

/** "还有 3 天 2 小时" style text from the server's whole seconds; the browser clock is not used. */
export function countdown(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  if (days > 0) return `还有 ${days} 天 ${hours} 小时`;
  if (minutes >= 60) return `还有 ${hours} 小时 ${minutes % 60} 分钟`;
  if (minutes >= 1) return `还有 ${minutes} 分钟`;
  return "不到 1 分钟";
}

export function NextMeeting({ data }: { data: OverviewData }) {
  const meeting = data.next_meeting;
  return (
    <section className="panel" data-testid="next-meeting">
      <h2>下一次组会</h2>
      {meeting === null ? (
        <div className="empty" data-testid="next-meeting-empty">
          没有安排组会
        </div>
      ) : (
        <div className="stack">
          <div className="row-between">
            <Link href={`/projects/${meeting.project_id}/meetings#project-meetings`} data-testid="next-meeting-title">
              {meeting.title}
            </Link>
            <strong data-testid="next-meeting-countdown">{countdown(meeting.seconds_until)}</strong>
          </div>
          <span className="muted small" data-testid="next-meeting-detail">
            {meeting.project_name} · {formatTime(meeting.starts_at)}
            {meeting.location ? ` · ${meeting.location}` : ""}
          </span>
          {meeting.timezone && <span className="muted small" data-testid="next-meeting-zone">
            {meetingZoneLabel(meeting.starts_at, meeting.timezone)}
          </span>}
        </div>
      )}
    </section>
  );
}

export function NextSubmission({ data }: { data: OverviewData }) {
  const submission = data.next_submission;
  return (
    <section className="panel" data-testid="next-submission">
      <h2>下一次投稿</h2>
      {submission === null ? (
        <div className="empty" data-testid="next-submission-empty">
          没有登记投稿
        </div>
      ) : (
        <div className="stack">
          <div className="row-between">
            <Link
              href={`/projects/${submission.project_id}/meetings#project-submissions`}
              data-testid="next-submission-venue"
            >
              {submission.venue}
            </Link>
            <strong data-testid="next-submission-countdown">
              {countdown(submission.seconds_until)}
            </strong>
          </div>
          <span className="muted small" data-testid="next-submission-detail">
            {submission.project_name} ·{" "}
            {meetingZoneLabel(submission.deadline_at, submission.timezone)}
          </span>
          <span className="muted small" data-testid="next-submission-source">
            日期来源：{submission.date_source}
          </span>
          {submission.verified_at && (
            <span className="muted small" data-testid="next-submission-verified">
              核实于 {formatTime(submission.verified_at)}
            </span>
          )}
        </div>
      )}
    </section>
  );
}

export function MyTasks({ data }: { data: OverviewData }) {
  const { total, items } = data.my_tasks;
  return (
    <section className="panel" data-testid="my-tasks">
      <h2>我的待办</h2>
      {items.length === 0 ? (
        <div className="empty" data-testid="my-tasks-empty">
          没有分给你的未完成任务
        </div>
      ) : (
        <ul className="list">
          {items.map((task) => (
            <li className="list-item" key={task.id} data-testid="my-task">
              <div className="row-between">
                <Link
                  href={`/projects/${task.project_id}/planning#tasks`}
                  data-testid="my-task-title"
                >
                  {task.title}
                </Link>
                {task.overdue && (
                  <span className="badge failed" data-testid="my-task-overdue">
                    已逾期
                  </span>
                )}
              </div>
              <span className="muted small">
                {task.project_name} · {STATUS_LABELS[task.status]} · {PRIORITY_LABELS[task.priority]}优先级
                {task.due_date ? ` · 期限 ${task.due_date}` : " · 无期限"}
              </span>
              <WaitingFor dependencies={task.dependencies ?? []} />
            </li>
          ))}
        </ul>
      )}
      {total > items.length && (
        <p className="muted small" data-testid="my-tasks-more">
          共 {total} 个，只显示前 {items.length} 个
        </p>
      )}
    </section>
  );
}

export function RecentEvents({ data }: { data: OverviewData }) {
  return (
    <section className="panel" data-testid="recent-events">
      <h2>最近动态</h2>
      {data.recent_events.length === 0 ? (
        <div className="empty" data-testid="events-empty">
          还没有动态
        </div>
      ) : (
        <ul className="list">
          {data.recent_events.map((event) => (
            <li className="small" key={event.id} data-testid="overview-event">
              {event.actor_name ?? "未知用户"} 在{" "}
              {event.project_name ?? "已删除的项目"}：
              {event.project_id && event.milestone_id && event.milestone_version ? (
                <Link data-testid="overview-milestone-link"
                  href={`/projects/${event.project_id}/planning?${new URLSearchParams({
                    milestone: event.milestone_id, milestone_version: String(event.milestone_version),
                  })}#milestones`}>
                  {EVENT_LABELS[event.event_type] ?? event.event_type}
                </Link>
              ) : EVENT_LABELS[event.event_type] ?? event.event_type}{" "}
              <span className="muted">{formatTime(event.created_at)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function Activity({ data }: { data: OverviewData }) {
  const days = data.activity;
  const peak = Math.max(1, ...days.map((day) => day.total));
  const sum = days.reduce((acc, day) => acc + day.total, 0);
  return (
    <section className="panel" data-testid="activity">
      <h2>最近 14 天活动</h2>
      <div className="bars" aria-hidden="true">
        {days.map((day) => (
          <div
            className="bar"
            key={day.date}
            style={{ height: `${(day.total / peak) * 100}%` }}
          />
        ))}
      </div>
      <p className="small" data-testid="activity-sum">
        共 {sum} 次操作
        {sum === 0 && "（这 14 天没有活动）"}
      </p>
      <details>
        <summary className="small">按日明细</summary>
        <div className="table-scroll">
          <table className="small" data-testid="activity-table">
            <thead>
              <tr>
                <th>日期（UTC）</th>
                <th>合计</th>
                <th>文献</th>
                <th>笔记</th>
                <th>任务</th>
                <th>项目</th>
                <th>组会</th>
              </tr>
            </thead>
            <tbody>
              {days.map((day) => (
                <tr key={day.date} data-testid="activity-day" data-date={day.date}>
                  <td>{day.date}</td>
                  <td data-key="total">{day.total}</td>
                  <td data-key="papers">{day.papers}</td>
                  <td data-key="notes">{day.notes}</td>
                  <td data-key="tasks">{day.tasks}</td>
                  <td data-key="projects">{day.projects}</td>
                  <td data-key="meetings">{day.meetings}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}

export function Basis({ today, taskProgressAt }: { today: string; taskProgressAt?: string }) {
  return (
    <details className="panel" data-testid="overview-basis">
      <summary>统计口径</summary>
      <ul className="small">
        <li>
          逾期：期限早于服务器的 UTC 日期（今天是 {today}
          ），且状态是待办、进行中或受阻的任务。
          完成、取消和没有期限的任务不算逾期。
        </li>
        <li>
          已解析：文献的当前版本有可读的解析结果。仅元数据、解析失败或还在解析的不算。
        </li>
        <li>文献数是导入的条数，不代表读过。</li>
        <li>
          有笔记的文献：至少有一条笔记或批注的文献，按文献去重，项目笔记不算。
          有笔记不等于读过。个人阅读覆盖只统计你主动标记读过的当前 PDF 版本，旧版标记不计入。
        </li>
        <li>
          最近 14 天活动：按 UTC 日期统计包含今天在内 14 天里属于项目的操作记录。
          文献一类也包含解析成功、失败、取消等系统事件，反映的是处理活动，不是人的阅读。
        </li>
        <li>
          下一次组会：活跃项目里开始时间不早于服务器当前时刻、最早的一个。
          倒计时按页面加载的时刻算，不会自动走，刷新才更新；已结束的和已归档项目的组会不计入。
        </li>
        <li>
          下一次投稿：活跃项目里截止时间不早于服务器当前时刻、最早的一个。
          倒计时按页面加载的时刻算，不会自动走；已截止的和已归档项目的不计入。
          日期由人工登记，请以日期来源和核实时间为准。
        </li>
        <li>
          未完成任务数和逾期任务数只含活跃项目；已归档项目的任务只在它自己的那一行里显示。
        </li>
        <li>
          我的待办：分给你、未完成、所属项目活跃的任务；逾期的在前，其次按期限，最多
          20 条。
        </li>
        <li>最近动态只显示谁在哪个项目做了什么类型的操作，不含标题和正文。</li>
        {taskProgressAt && (
          <>
            <li>
              活跃项目的任务进度以未取消任务为分母，百分比向下取整。
              每个有未完成前置的未完成且未取消任务只计一次。
            </li>
            <li>
              里程碑进度以当前版本为准，分母包含待验收和已验收里程碑。
              待验收里程碑的目标日期早于 UTC 今天时计入逾期。
              任务和里程碑统计于{" "}
              <time dateTime={taskProgressAt}>{formatTime(taskProgressAt)}</time>。
            </li>
          </>
        )}
      </ul>
    </details>
  );
}
