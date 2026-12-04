import PptxGenJS from "pptxgenjs";
import type { MeetingExperimentSnapshot } from "./meetingExperiments";
import type { MeetingGanttArchiveSnapshot, MeetingGanttSnapshot } from "./meetingGanttSnapshot";
import type { MeetingPaperRelations, MeetingProjectDiagrams } from "./meetingProjectDiagrams";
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

function experimentSlides(
  pptx: PptxGenJS, slide: AddSlide, report: { id?: string; version: number },
  experiments: MeetingExperimentSnapshot, theme: (typeof MEETING_THEMES)[MeetingThemeId],
) {
  const { baseline, candidate, measurements, loss } = experiments;
  const reportSource = `项目 ${experiments.projectId} · 周报 ${report.id} · 第 ${report.version} 版`;
  function runSource(role: string, run: NonNullable<MeetingExperimentSnapshot["baseline"]>) {
    function inputSource(label: string, input: typeof run.dataset_input) {
      return input ? `${label} ${input.name} · ${input.version} · ${input.id}${input.sha256 ? ` · SHA-256 ${input.sha256}` : ""}`
        : `${label}未绑定固定版本`;
    }
    return safeText([
      `${role} ${run.title} · 运行 ${run.id} · 登记 ${run.created_at} · Git ${run.commit}`,
      inputSource("数据集", run.dataset_input), inputSource("环境", run.environment_input),
    ].join("\n"));
  }

  const chart: PptxGenJS.IChartOpts = {
    x: 0.85, y: 2.05, w: 11.6, h: 4.45,
    chartArea: { fill: { color: theme.gantt.day } },
    chartColors: [theme.gantt.bars?.doing ?? STATUS_COLORS.doing],
    showTitle: false, showLegend: false,
    catAxisLabelColor: theme.body, catAxisLabelFontFace: theme.bodyFont, catAxisLabelFontSize: 12,
    valAxisLabelColor: theme.body, valAxisLabelFontFace: theme.bodyFont, valAxisLabelFontSize: 12,
    catAxisLineColor: theme.gantt.border, valAxisLineColor: theme.gantt.border,
    valGridLine: { color: theme.gantt.border },
  };
  const description = {
    x: 0.85, y: 1.35, w: 11.6, h: 0.6, fontFace: theme.bodyFont, lang: "zh-CN",
    margin: 0, fontSize: 16, color: theme.body, fit: "shrink" as const,
  };
  const caption = { ...description, y: 6.55, h: 0.25, color: theme.secondary, fontSize: 10 };

  if (baseline) for (const metric of measurements) {
    const item = slide("实验性能对比");
    const unit = metric.unit || "未登记单位";
    item.addText(safeText(`${metric.name}（${unit}）`), description);
    item.addChart(pptx.ChartType.bar, [
      { name: "实测值", labels: ["基线", "对比"], values: [metric.baseline, metric.candidate] },
    ], {
      ...chart, barDir: "bar", barGrouping: "clustered",
      showValue: true, dataLabelPosition: "outEnd", dataLabelColor: theme.body, dataLabelFormatCode: "General",
      valAxisMinVal: Math.min(metric.baseline, metric.candidate) >= 0 ? 0 : undefined,
      valAxisMaxVal: Math.max(metric.baseline, metric.candidate) < 0 ? 0 : undefined,
    });
    item.addText(`基线 ${taskTitle(baseline.title)}  ·  对比 ${taskTitle(candidate.title)}`, caption);
    item.addNotes([
      reportSource, safeText(`指标 ${metric.name} · 单位 ${unit} · 基线 ${metric.baseline} · 对比 ${metric.candidate}`),
      runSource("基线实验", baseline), runSource("对比实验", candidate),
    ].join("\n"));
  }

  if (loss) {
    const item = slide("Loss 曲线");
    const axis = loss.stepUnit === "step" ? "训练步数（step）" : "训练轮次（epoch）";
    const unit = loss.unit ? `Loss（${loss.unit}）` : "Loss";
    item.addText(`对比实验 ${taskTitle(candidate.title)} · ${loss.points.length} 个已记录点`, description);
    item.addChart(pptx.ChartType.scatter, [
      { name: axis, values: loss.points.map(({ step }) => step) },
      { name: safeText(unit), values: loss.points.map(({ value }) => value) },
    ], {
      ...chart, lineSize: 2, lineDataSymbol: "circle", lineDataSymbolSize: 4, lineSmooth: false,
      showCatAxisTitle: true, catAxisTitle: axis, catAxisTitleColor: theme.body,
      catAxisTitleFontFace: theme.bodyFont, catAxisTitleFontSize: 12,
      showValAxisTitle: true, valAxisTitle: safeText(unit), valAxisTitleColor: theme.body,
      valAxisTitleFontFace: theme.bodyFont, valAxisTitleFontSize: 12,
    });
    item.addText(safeText(`数据文件 ${loss.artifact.filename}`), caption);
    item.addNotes([
      reportSource, runSource("对比实验", candidate),
      safeText(`数据文件 ${loss.artifact.filename} · 附件 ${loss.artifact.id} · 上传 ${loss.artifact.created_at} · SHA-256 ${loss.artifact.sha256}`),
      safeText(`横轴单位 ${loss.stepUnit} · 纵轴指标 Loss · 纵轴单位 ${loss.unit || "未登记单位"}`),
      ...(baseline && measurements.length === 0 ? [
        "未生成标量对比，两次运行没有同名同单位的可比较指标。", runSource("基线实验", baseline),
      ] : []),
    ].join("\n"));
  }
}

function projectDiagramSlides(
  pptx: PptxGenJS, slide: AddSlide, data: MeetingProjectDiagrams, theme: (typeof MEETING_THEMES)[MeetingThemeId],
) {
  const rows = 6;
  const rowY = (index: number) => 1.86 + index * 0.73;
  const line = { color: theme.gantt.border, width: 1 };
  const accent = theme.gantt.bars?.doing ?? STATUS_COLORS.doing;
  const accentLine = { color: accent, width: 1.5 };
  const text = { fontFace: theme.bodyFont, color: theme.body, lang: "zh-CN", margin: 0, fit: "shrink" as const };
  const provenance = `项目 ${data.projectId} · 周报 ${data.reportId} · 第 ${data.reportVersion} 版 · ${data.readAt} 读取`;
  const milestonesSummary = `纳入 ${data.milestones.length}/${data.milestoneTotal} 项非归档里程碑${data.milestones.length < data.milestoneTotal ? " · 按最近更新截取" : ""}`;
  const tasksSummary = `读取 ${data.taskCount}/${data.taskTotal} 项任务 · 绘制 ${data.edges.length}/${data.edgeCount} 条已读依赖${data.taskCount < data.taskTotal || data.edges.length < data.edgeCount ? " · 范围已截取" : ""}`;
  function footer(item: ReturnType<AddSlide>, summary: string) {
    item.addText(summary, { ...text, x: 0.85, y: 6.58, w: 11.6, h: 0.24, color: theme.secondary, fontSize: 10 });
  }

  if (data.milestones.length === 0) {
    const item = slide("里程碑路线图", "当前项目没有非归档里程碑。");
    item.addNotes(`${provenance}\n${milestonesSummary}`);
  }
  for (const dated of [true, false]) {
    const milestones = data.milestones.filter((milestone) => Boolean(milestone.due_date) === dated);
    for (let offset = 0; offset < milestones.length; offset += rows) {
      const group = milestones.slice(offset, offset + rows);
      const item = slide(dated ? "里程碑路线图" : "未设日期的里程碑");
      const page = `第 ${offset / rows + 1}/${Math.ceil(milestones.length / rows)} 页`;
      item.addText(dated ? `按目标日期排序 · 间距表示顺序 · ${page}` : page,
        { ...text, x: 0.85, y: 1.34, w: 11.6, h: 0.23, fontSize: 12, color: theme.secondary });
      if (dated && group.length > 1) {
        item.addShape(pptx.ShapeType.line, {
          x: 2.78, y: rowY(0) + 0.3, w: 0, h: (group.length - 1) * 0.73,
          line: accentLine, objectName: "Milestone timeline",
        });
      }
      group.forEach((milestone, index) => {
        const y = rowY(index);
        const state = milestone.state === "accepted" ? "已验收" : "待验收";
        if (dated) item.addShape(pptx.ShapeType.ellipse, {
          x: 2.72, y: y + 0.24, w: 0.12, h: 0.12, fill: { color: accent }, line: accentLine,
        });
        item.addShape(pptx.ShapeType.rect, {
          x: 3.03, y, w: 9.42, h: 0.6, fill: { color: theme.gantt.day }, line,
        });
        item.addText(milestone.due_date ?? "日期未设", { ...text, x: 0.85, y, w: 1.72, h: 0.6, fontSize: 13 });
        item.addText(taskTitle(milestone.title), { ...text, x: 3.23, y, w: 6.8, h: 0.6, fontSize: 16 });
        item.addText(`${state} · v${milestone.version}`, {
          ...text, x: 10.03, y, w: 2.22, h: 0.6, fontSize: 12, align: "right",
        });
      });
      footer(item, milestonesSummary);
      item.addNotes(safeText([provenance, milestonesSummary, ...group.map((milestone) =>
        `${milestone.id} · 第 ${milestone.version} 版 · ${milestone.updated_at} · ${milestone.title} · ${milestone.due_date ?? "日期未设"} · ${milestone.state}`,
      )].join("\n")));
    }
  }

  if (data.edges.length === 0) {
    const empty = data.taskTotal === 0 ? "当前项目还没有任务。" : "已读取的任务未记录直接前置依赖。";
    const item = slide("任务依赖结构", `${empty}\n${tasksSummary}`);
    item.addNotes(`${provenance}\n${tasksSummary}`);
  }
  function nodeSource(node: MeetingProjectDiagrams["edges"][number]["before"]) {
    return `${node.id} · ${node.version === undefined ? "未纳入该端版本" : `第 ${node.version} 版 · ${node.updated_at}`} · ${node.title} · ${STATUS_LABELS[node.status]}`;
  }
  for (let offset = 0; offset < data.edges.length; offset += rows) {
    const group = data.edges.slice(offset, offset + rows);
    const item = slide("任务依赖结构");
    item.addText(`前置任务 → 后续任务 · 第 ${offset / rows + 1}/${Math.ceil(data.edges.length / rows)} 页`,
      { ...text, x: 0.85, y: 1.34, w: 11.6, h: 0.23, fontSize: 12, color: theme.secondary });
    group.forEach(({ before, after }, index) => {
      const y = rowY(index);
      item.addShape(pptx.ShapeType.line, {
        x: 5.74, y: y + 0.3, w: 1.84, h: 0, line: { ...accentLine, endArrowType: "triangle" },
        objectName: "Prerequisite to successor",
      });
      for (const [node, x] of [[before, 0.85], [after, 7.58]] as const) {
        item.addShape(pptx.ShapeType.rect, { x, y, w: 4.87, h: 0.6, fill: { color: theme.gantt.day }, line });
        item.addText(taskTitle(node.title), { ...text, x: x + 0.17, y: y + 0.04, w: 4.53, h: 0.26, fontSize: 14 });
        item.addText(`${STATUS_LABELS[node.status]} · ${node.version === undefined ? "未纳入该端版本" : `v${node.version}`}`,
          { ...text, x: x + 0.17, y: y + 0.34, w: 4.53, h: 0.19, fontSize: 10, color: theme.secondary });
      }
    });
    footer(item, tasksSummary);
    item.addNotes(safeText([provenance, tasksSummary, ...group.map(({ before, after }) =>
      `前置 ${nodeSource(before)} → 后续 ${nodeSource(after)}`,
    )].join("\n")));
  }
}

function paperRelationSlides(
  pptx: PptxGenJS, slide: AddSlide, data: MeetingPaperRelations,
  theme: (typeof MEETING_THEMES)[MeetingThemeId],
) {
  const rows = 6;
  const rowY = (index: number) => 1.86 + index * 0.73;
  const line = { color: theme.gantt.border, width: 1 };
  const accent = theme.gantt.bars?.doing ?? STATUS_COLORS.doing;
  const accentLine = { color: accent, width: 1.5 };
  const text = { fontFace: theme.bodyFont, color: theme.body, lang: "zh-CN", margin: 0, fit: "shrink" as const };
  const source = `项目 ${data.projectId} · ${data.readAt} 读取 · 关系来自项目文献矩阵的人工填写单元格`;
  const summary = `读取 ${data.paperCount} 篇文献 · 绘制 ${data.edges.length}/${data.edgeCount} 条共享方法或数据集关系${
    data.edges.length < data.edgeCount ? " · 范围已截取" : ""}`;
  const footer = (item: ReturnType<AddSlide>) => item.addText(
    summary, { ...text, x: 0.85, y: 6.58, w: 11.6, h: 0.24, color: theme.secondary, fontSize: 10 },
  );
  if (data.edges.length === 0) {
    const empty = data.paperCount === 0 ? "当前项目还没有文献。" : "已读取的文献矩阵没有共享方法或数据集。";
    const item = slide("论文关系图", `${empty}\n${summary}`);
    item.addNotes(`${source}\n${summary}`);
    return;
  }
  for (let offset = 0; offset < data.edges.length; offset += rows) {
    const group = data.edges.slice(offset, offset + rows);
    const item = slide("论文关系图");
    item.addText(`共享方法/数据集 → 关联论文 · 第 ${offset / rows + 1}/${Math.ceil(data.edges.length / rows)} 页`,
      { ...text, x: 0.85, y: 1.34, w: 11.6, h: 0.23, fontSize: 12, color: theme.secondary });
    group.forEach(({ left, right, relation, evidence }, index) => {
      const y = rowY(index);
      item.addShape(pptx.ShapeType.line, {
        x: 5.74, y: y + 0.3, w: 1.84, h: 0, line: { ...accentLine, endArrowType: "triangle" },
        objectName: "Paper relation",
      });
      for (const [node, x] of [[left, 0.85], [right, 7.58]] as const) {
        item.addShape(pptx.ShapeType.rect, { x, y, w: 4.87, h: 0.6, fill: { color: theme.gantt.day }, line });
        item.addText(taskTitle(node.title), { ...text, x: x + 0.17, y: y + 0.04, w: 4.53, h: 0.26, fontSize: 14 });
        item.addText(node.id, { ...text, x: x + 0.17, y: y + 0.34, w: 4.53, h: 0.19, fontSize: 10, color: theme.secondary });
      }
      item.addText(`${relation}：${evidence}`, {
        ...text, x: 5.74, y: y - 0.12, w: 1.84, h: 0.2, fontSize: 9, align: "center", color: theme.secondary,
      });
    });
    footer(item);
    item.addNotes(safeText([source, summary, ...group.map(({ left, right, relation, evidence }) =>
      `${relation} · ${left.id} ${left.title} → ${right.id} ${right.title} · ${evidence}`,
    )].join("\n")));
  }
}

export function buildMeetingPptx(
  report: MeetingReport & { id?: string }, label: (kind: string) => string, schedule?: Schedule,
  themeId: MeetingThemeId = DEFAULT_MEETING_THEME, experiments?: MeetingExperimentSnapshot,
  diagrams?: MeetingProjectDiagrams, paperRelations?: MeetingPaperRelations,
) {
  if (schedule && (schedule.reportId !== report.id || schedule.reportVersion !== report.version ||
    schedule.window.start !== report.period.start || schedule.window.due !== report.period.end)) {
    throw new Error("The task schedule belongs to a different weekly report version or period.");
  }
  if (diagrams && (diagrams.reportId !== report.id || diagrams.reportVersion !== report.version)) {
    throw new Error("The project diagrams belong to a different weekly report version.");
  }
  if (paperRelations && paperRelations.projectId !== diagrams?.projectId) {
    throw new Error("The paper relations belong to a different project.");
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
  if (diagrams) projectDiagramSlides(pptx, slide, diagrams, theme);
  if (paperRelations) paperRelationSlides(pptx, slide, paperRelations, theme);
  if (experiments) experimentSlides(pptx, slide, report, experiments, theme);
  for (const [key, heading] of SECTIONS) {
    const chunks = pages(report.sections[key]);
    chunks.forEach((body, i) => slide(chunks.length > 1 ? `${heading}（${i + 1}/${chunks.length}）` : heading, body));
  }
  return pptx;
}

export async function downloadMeetingPptx(
  report: MeetingReport & { id?: string }, label: (kind: string) => string, schedule?: MeetingGanttSnapshot,
  themeId: MeetingThemeId = DEFAULT_MEETING_THEME, experiments?: MeetingExperimentSnapshot,
  diagrams?: MeetingProjectDiagrams, paperRelations?: MeetingPaperRelations,
) {
  const deck = buildMeetingPptx(report, label, schedule, themeId, experiments, diagrams, paperRelations);
  const suffix = schedule ? "-schedule" : "";
  const themeSuffix = themeId === DEFAULT_MEETING_THEME ? "" : `-${themeId}`;
  const experimentSuffix = experiments ? "-experiments" : "";
  const diagramSuffix = diagrams ? "-diagrams" : "";
  await deck.writeFile({
    fileName: `meeting-${report.period.start}-${report.period.end}-v${report.version}${themeSuffix}${suffix}${experimentSuffix}${diagramSuffix}.pptx`,
    compression: true,
  });
}
