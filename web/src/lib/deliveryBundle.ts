import JSZip from "jszip";

import type { MeetingGanttArchiveSnapshot } from "./meetingGanttSnapshot";
import { buildMeetingPptx, type MeetingReport } from "./meetingPptx";

type Failure = { path: string; code: "report_text_unavailable" | "presentation_generation_failed" };

async function checksum(file: Blob) {
  const hash = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export async function buildDeliveryBundle({ report, projectId, getText, label, scheduleFile }: {
  report: MeetingReport & { id: string };
  projectId: string;
  getText: () => Promise<Blob>;
  label: (kind: string) => string;
  scheduleFile?: Blob;
}) {
  if (!globalThis.crypto?.subtle) throw new Error("SHA-256 is unavailable in this browser context");
  const schedule: MeetingGanttArchiveSnapshot | undefined = scheduleFile
    ? JSON.parse(await scheduleFile.text())
    : undefined;
  if (scheduleFile && (!schedule || schedule.schemaVersion !== 1 || schedule.projectId !== projectId ||
    schedule.reportId !== report.id || schedule.reportVersion !== report.version ||
    schedule.window?.start !== report.period.start || schedule.window.due !== report.period.end)) {
    throw new Error("The task schedule belongs to a different project or weekly report version.");
  }
  const zip = new JSZip();
  const artifacts: { path: string; bytes: number; sha256: string }[] = [];
  const failures: Failure[] = [];

  async function include(path: string, code: Failure["code"], generate: () => Promise<Blob>) {
    let file: Blob;
    try {
      file = await generate();
      if (!file.size) throw new Error("empty output");
    } catch {
      failures.push({ path, code });
      return;
    }
    artifacts.push({ path, bytes: file.size, sha256: await checksum(file) });
    zip.file(path, file);
  }

  await include("weekly-report.txt", "report_text_unavailable", getText);
  await include("meeting.pptx", "presentation_generation_failed", async () => {
    const bytes = await buildMeetingPptx(report, label, schedule)
      .write({ outputType: "arraybuffer", compression: true });
    if (!(bytes instanceof ArrayBuffer)) throw new Error("invalid PPTX output type");
    return new Blob([bytes]);
  });
  if (!artifacts.length) throw new Error("No deliverable could be generated");
  if (scheduleFile) {
    artifacts.push({
      path: "gantt-snapshot.json", bytes: scheduleFile.size, sha256: await checksum(scheduleFile),
    });
    zip.file("gantt-snapshot.json", scheduleFile);
  }
  const complete = failures.length === 0;
  zip.file("manifest.json", JSON.stringify({
    schema_version: scheduleFile ? 2 : 1,
    complete,
    input: {
      project_id: projectId,
      report_id: report.id,
      report_version: report.version,
      period: report.period,
      source_count: report.sources.length,
      sources_truncated: report.truncated,
    },
    tools: {
      report_text: "weekly-report-v1", template: scheduleFile ? "meeting-gantt-v2" : "meeting-v1",
      pptxgenjs: "4.0.1", jszip: "3.10.2",
    },
    artifacts,
    failures,
  }, null, 2));
  const blob = await zip.generateAsync({ type: "blob", compression: "DEFLATE" });
  const filename = `meeting-${report.period.start}-${report.period.end}-v${report.version}${complete ? "" : "-partial"}.zip`;
  return { blob, filename, complete };
}

export function downloadDeliveryBundle(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.append(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
