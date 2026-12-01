import PptxGenJS from "pptxgenjs";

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
const FONT = "Microsoft YaHei";
const COLUMNS = 40;
const LINES = 10;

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

export function buildMeetingPptx(report: MeetingReport, label: (kind: string) => string) {
  const pptx = new PptxGenJS();
  pptx.layout = "LAYOUT_WIDE";
  pptx.title = "项目组会汇报";
  const period = `${report.period.start} 至 ${report.period.end} · ${report.period.timezone} · 周报第 ${report.version} 版`;
  const slide = (heading: string, content: string) => {
    const item = pptx.addSlide();
    item.background = { color: "F4F7FC" };
    const base = { x: 0.85, w: 11.6, fontFace: FONT, lang: "zh-CN", margin: 0 };
    item.addText(heading, { ...base, y: 0.55, h: 0.65, fontSize: 30, bold: true, color: "123055" });
    item.addText(content.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, "\uFFFD"), {
      ...base, y: 1.55, h: 5.05, fontSize: 19, valign: "top", color: "182842", breakLine: false,
    });
    item.addText(period, { ...base, y: 6.95, h: 0.25, fontSize: 11, color: "405575" });
    return item;
  };
  slide("项目组会汇报", `报告范围：${period}\n\n来源：已保存的项目周报。系统事件与人工记录分开呈现。`);
  const counts = Object.entries(report.counts).map(([kind, count]) => `${label(kind)}：${count}`);
  const summary = report.sources.length ? counts.join("\n") : "该范围没有符合条件的项目事件。";
  const activity = slide("系统记录", `${summary}${report.truncated ? "\n来源已截断，计数仅反映已纳入事件。" : ""}`);
  if (report.sources.length) {
    activity.addNotes(report.sources.map((event) => `${event.id} · ${label(event.event_type)} · ${event.created_at}`).join("\n"));
  }
  for (const [key, heading] of SECTIONS) {
    const chunks = pages(report.sections[key]);
    chunks.forEach((body, i) => slide(chunks.length > 1 ? `${heading}（${i + 1}/${chunks.length}）` : heading, body));
  }
  return pptx;
}

export async function downloadMeetingPptx(report: MeetingReport, label: (kind: string) => string) {
  const deck = buildMeetingPptx(report, label);
  await deck.writeFile({ fileName: `meeting-${report.period.start}-${report.period.end}-v${report.version}.pptx`, compression: true });
}
