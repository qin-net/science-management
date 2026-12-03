import PptxGenJS from "pptxgenjs";
import type { MeetingGanttArchiveSnapshot, MeetingGanttSnapshot } from "./meetingGanttSnapshot";
import { DEFAULT_MEETING_THEME, MEETING_THEMES, type MeetingThemeId } from "./meetingThemes";
import { addDays, daysBetween, shortDate } from "./taskDates";
import { STATUS_LABELS } from "./taskLabels";

export type MeetingReport = {
  version: number;
  period: { start: string; end: string; timezone: string };
  sources: { id: string; event_type: string; created_at: string }[];
  counts: Record<string, number>;
  truncated: boolean;
  sections: Record<"results" | "problems" | "next_steps" | "discussion", string>;
};

const SECTIONS = [
  ["results", "结果"],
  ["problems", "问题"],
  ["next_steps", "下周计划"],
  ["discussion", "待讨论事项"],
] as const;
const COLUMNS = 40;
const LINES = 10;
const GANTT_ROWS = 8;
const STATUS_COLORS: Record<keyof typeof STATUS_LABELS, string> = {
  todo: "5D7189", doing: "2160A3", blocked: "9D4B24", done: "287360", cancelled: "8994A3",
};

function safeText(text: string): string {
  return text.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, "\uFFFD");
}

function taskTitle(title: string): string {
  const characters = Array.from(safeText(title).replace(/\s+/g, " ").trim());
  return characters.length > 25 ? `${characters.slice(0, 24).join("")}…` : characters.join("");
}

function pages(value: string): string[] {
  const lines: string[] = [];
  for (const source of (value || "未填写").replace(/\r\n?/g, "\n").replace(/\t/g, "    ").split("\n")) {
    let line = "";
    let width = 0;
    for (const char of source) {
      const units = /^[a-z0-9 .,;:!'"|il()/-]$/i.test(char) && !/^[MWmw]$/.test(char) ? 1 : 2;
      if (width + units > COLUMNS * 2) {
        lines.push(line);
        line = "";
        width = 0;
      }
      line += char;
      width += units;
    }
    lines.push(line);
  }
  return Array.from({ length: Math.ceil(lines.length / LINES) }, (_, i) =>
    lines.slice(i * LINES, (i + 1) * LINES).join("\n"),
  );
}

type AddSlide = (heading: string, content?: string) => ReturnType<PptxGenJS["addSlide"]>;
type Schedule = MeetingGanttSnapshot | MeetingGanttArchiveSnapshot;

function addGanttSlides(
  pptx: PptxGenJS, slide: AddSlide, snapshot: Schedule, theme: (typeof MEETING_THEMES)[MeetingThemeId],
) {
  const { window, scheduled, undated, outsideWindow, omittedTaskCount } = snapshot;
  const days = daysBetween(window.start, window.due) + 1;
  const columnX = 4.15;
  const dayWidth = 8.3 / days;
  const pages = Math.max(1, Math.ceil(scheduled.length / GANTT_ROWS));
  const base = { fontFace: theme.bodyFont, lang: "zh-CN", margin: 0 };
  const barColors = theme.gantt.bars ?? STATUS_COLORS;
  const timestamp = "generatedAt" in snapshot
    ? `采集于 ${snapshot.generatedAt}`
    : `来源更新于 ${snapshot.sourceUpdatedAt}`;
  const provenance = `排期快照 · ${timestamp} · 周报 ID ${snapshot.reportId} · 版本 ${snapshot.reportVersion}`;
  const summary = [
    `区间内 ${scheduled.length} 项`,
    `未排期 ${undated.length} 项`,
    `区间外 ${outsideWindow} 项`,
    omittedTaskCount ? `超出采集上限，未纳入 ${omittedTaskCount} 项` : "",
  ].filter(Boolean).join(" · ");

  for (let page = 0; page < pages; page += 1) {
    const items = scheduled.slice(page * GANTT_ROWS, (page + 1) * GANTT_ROWS);
    const item = slide(pages > 1 ? `任务排期快照（${page + 1}/${pages}）` : "任务排期快照");
    item.addText(summary, {
      ...base, x: 0.85, y: 1.31, w: 11.6, h: 0.27, fontSize: 11, color: theme.secondary,
    });
    if (items.length) {
      for (let day = 0; day < days; day += 1) {
        const x = columnX + day * dayWidth;
        item.addShape(pptx.ShapeType.rect, {
          x, y: 1.96, w: dayWidth, h: items.length * 0.52,
          fill: { color: day % 2 ? theme.gantt.alternateDay : theme.gantt.day },
          line: { color: theme.gantt.border, width: 0.4 },
        });
        item.addText(shortDate(addDays(window.start, day)), {
          ...base, x, y: 1.66, w: dayWidth, h: 0.24, fontSize: 11, align: "center", color: theme.secondary,
        });
      }
      items.forEach((task, index) => {
        const y = 1.97 + 0.52 * index;
        const clip = [
          task.clippedStart ? "起点裁切" : "",
          task.clippedDue ? "终点裁切" : "",
        ].filter(Boolean);
        const detail = [STATUS_LABELS[task.status], ...clip].join(" · ");
        const start = daysBetween(window.start, task.visible.start);
        const duration = daysBetween(task.visible.start, task.visible.due) + 1;
        item.addText(taskTitle(task.title), {
          ...base, x: 0.85, y, w: 3.15, h: 0.24, fontSize: 11, bold: true, fit: "shrink", color: theme.body,
        });
        item.addText(detail, {
          ...base, x: 0.85, y: y + 0.25, w: 3.15, h: 0.2, fontSize: 9, color: theme.secondary,
        });
        item.addShape(pptx.ShapeType.rect, {
          x: columnX + dayWidth * start + 0.07, y: y + 0.1, w: dayWidth * duration - 0.14, h: 0.3,
          fill: { color: barColors[task.status] }, line: { color: barColors[task.status], width: 0 },
        });
      });
    } else {
      item.addText("本次采集在周报范围内没有排期任务。", {
        ...base, x: 0.85, y: 2.15, w: 11.6, h: 0.4, fontSize: 16, color: theme.body,
      });
    }
    item.addText(`任务排期${timestamp.replace("T", " ").replace(/:\d{2}(\.\d+)?Z$/, " UTC")}`, {
      ...base, x: 0.85, y: 6.59, w: 11.6, h: 0.23, fontSize: 10, color: theme.secondary,
    });
    item.addNotes([provenance, ...items.map((task) =>
      `${task.id} · 第 ${task.version} 版 · ${safeText(task.title)} · ${STATUS_LABELS[task.status]} · 开始 ${task.start_date ?? "未设"} · 期限 ${task.due_date ?? "未设"}`,
    )].join("\n"));
  }
  for (let offset = 0; offset < undated.length; offset += GANTT_ROWS) {
    const items = undated.slice(offset, offset + GANTT_ROWS);
    const item = slide("未安排日期", items.map((task) => `${taskTitle(task.title)} · ${STATUS_LABELS[task.status]}`).join("\n"));
    item.addNotes([provenance, ...items.map((task) => `${task.id} · 第 ${task.version} 版 · ${safeText(task.title)}`)].join("\n"));
  }
}

export function buildMeetingPptx(
  report: MeetingReport & { id?: string }, label: (kind: string) => string, schedule?: Schedule,
  themeId: MeetingThemeId = DEFAULT_MEETING_THEME,
) {
  if (schedule && (schedule.reportId !== report.id || schedule.reportVersion !== report.version ||
    schedule.window.start !== report.period.start || schedule.window.due !== report.period.end)) {
    throw new Error("The task schedule belongs to a different weekly report version or period.");
  }
  const pptx = new PptxGenJS();
  const theme = MEETING_THEMES[themeId];
  pptx.layout = "LAYOUT_WIDE";
  pptx.title = "项目组会汇报";
  const period = `${report.period.start} 至 ${report.period.end} · ${report.period.timezone} · 周报第 ${report.version} 版`;
  const slide: AddSlide = (heading, content) => {
    const item = pptx.addSlide();
    item.background = { color: theme.background };
    for (const { x, y, w, h, color } of theme.decoration) {
      item.addShape(pptx.ShapeType.rect, { x, y, w, h, fill: { color }, line: { transparency: 100 } });
    }
    const base = { x: 0.85, w: 11.6, fontFace: theme.bodyFont, lang: "zh-CN", margin: 0 };
    item.addText(heading, {
      ...base, fontFace: theme.headingFont, y: 0.55, h: 0.65, fontSize: theme.headingSize,
      bold: true, color: theme.heading,
    });
    if (content !== undefined) item.addText(safeText(content), {
      ...base, y: 1.55, h: 5.05, fontSize: 19, valign: "top", color: theme.body, breakLine: false,
    });
    item.addText(period, { ...base, y: 6.95, h: 0.25, fontSize: 11, color: theme.secondary });
    return item;
  };
  slide("项目组会汇报", `报告范围：${period}\n\n来源：已保存的项目周报。系统事件与人工记录分开呈现。`);
  const counts = Object.entries(report.counts).map(([kind, count]) => `${label(kind)}：${count}`);
  const summary = report.sources.length ? counts.join("\n") : "该范围没有符合条件的项目事件。";
  const activity = slide("系统记录", `${summary}${report.truncated ? "\n来源已截断，计数仅反映已纳入事件。" : ""}`);
  if (report.sources.length) {
    activity.addNotes(report.sources.map((event) => `${event.id} · ${label(event.event_type)} · ${event.created_at}`).join("\n"));
  }
  if (schedule) addGanttSlides(pptx, slide, schedule, theme);
  for (const [key, heading] of SECTIONS) {
    const chunks = pages(report.sections[key]);
    chunks.forEach((body, i) => slide(chunks.length > 1 ? `${heading}（${i + 1}/${chunks.length}）` : heading, body));
  }
  return pptx;
}

export async function downloadMeetingPptx(
  report: MeetingReport & { id?: string }, label: (kind: string) => string, schedule?: MeetingGanttSnapshot,
  themeId: MeetingThemeId = DEFAULT_MEETING_THEME,
) {
  const deck = buildMeetingPptx(report, label, schedule, themeId);
  const suffix = schedule ? "-schedule" : "";
  const themeSuffix = themeId === DEFAULT_MEETING_THEME ? "" : `-${themeId}`;
  await deck.writeFile({
    fileName: `meeting-${report.period.start}-${report.period.end}-v${report.version}${themeSuffix}${suffix}.pptx`,
    compression: true,
  });
}
