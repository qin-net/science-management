"use client";

import { type FormEvent, useState } from "react";

import { MeetingExperimentControls } from "@/components/MeetingExperimentControls";
import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, fetchFile, sendJson } from "@/lib/api";
import { EMPTY_EXPERIMENT_SELECTION, MeetingExperimentError, readMeetingExperiments } from "@/lib/meetingExperiments";
import type { MeetingReport } from "@/lib/meetingPptx";
import { buildMeetingProjectDiagrams, listPaperRelations, listRoadmapMilestones, MEETING_TASK_PAGE_LIMIT } from "@/lib/meetingProjectDiagrams";
import { DEFAULT_MEETING_THEME, MEETING_THEME_NAMES, type MeetingThemeId } from "@/lib/meetingThemes";
import type { TasksPage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

type Zone = "UTC" | "Asia/Shanghai";
type Period = { start: string; end: string; timezone: Zone };
type Snapshot = {
  sources: { id: string; event_type: string; created_at: string }[];
  counts: Record<string, number>;
  truncated: boolean;
};
const SECTIONS = [
  ["results", "结果"], ["problems", "问题"], ["next_steps", "下周计划"], ["discussion", "待讨论事项"],
] as const;
type Sections = Record<(typeof SECTIONS)[number][0], string>;
type Report = MeetingReport & { id: string };
const EMPTY = { results: "", problems: "", next_steps: "", discussion: "" };
const LABEL: Record<string, string> = {
  "paper.imported": "导入文献", "paper.parsed": "解析文献", "task.created": "创建任务",
  "task.updated": "更新任务", "note.created": "创建笔记", "note.updated": "更新笔记",
  "meeting.created": "登记组会", "meeting.updated": "更新组会",
};
const label = (kind: string) => LABEL[kind] ?? kind;

function dates(): Period {
  const now = new Date();
  const formatter = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" });
  const end = formatter.format(now);
  const start = formatter.format(new Date(now.getTime() - 6 * 86400000));
  return { start, end, timezone: "Asia/Shanghai" };
}

function Sources({ snapshot, zone }: { snapshot: Snapshot; zone: Zone }) {
  const display = new Intl.DateTimeFormat("zh-CN", {
    timeZone: zone, dateStyle: "short", timeStyle: "medium", hour12: false,
  });
  return (
    <div className="stack">
      <p>纳入 {snapshot.sources.length} 条系统事件。</p>
      {snapshot.truncated && <p>来源列表已截断，以下计数不是区间总量。</p>}
      {snapshot.sources.length === 0 ? <p>该范围未发现符合条件的项目事件。</p> : <>
        <ul>{Object.entries(snapshot.counts).map(([kind, count]) => <li key={kind}>{label(kind)}：{count}</li>)}</ul>
        <details>
          <summary>查看事件来源</summary>
          <ul>{snapshot.sources.map((item) => <li key={item.id}>
            {display.format(new Date(item.created_at))} · {label(item.event_type)} · <code>{item.id}</code>
          </li>)}</ul>
        </details>
      </>}
    </div>
  );
}

function ReportView({ report, zone, fileUrl, versionUrl, projectId, canWrite }: {
  report: Report; zone: Zone; fileUrl: string; versionUrl: string; projectId: string; canWrite: boolean;
}) {
  const [exporting, setExporting] = useState<"deck" | "bundle" | "archive" | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [includeSchedule, setIncludeSchedule] = useState(false);
  const [includeDiagrams, setIncludeDiagrams] = useState(false);
  const [includeExperiments, setIncludeExperiments] = useState(false);
  const [experimentSelection, setExperimentSelection] = useState(EMPTY_EXPERIMENT_SELECTION);
  const [theme, setTheme] = useState<MeetingThemeId>(DEFAULT_MEETING_THEME);

  const archiveUrl = versionUrl.replace("/weekly-report?", "/weekly-report/archive?");
  const archive = useResource(async () => {
    try {
      return await api<{ size_bytes: number; sha256: string }>(archiveUrl);
    } catch (error) {
      if (error instanceof ApiFailure && error.code === "delivery_archive_missing") return null;
      throw error;
    }
  }, archiveUrl);

  async function exportReport(kind: "deck" | "bundle" | "archive") {
    setExporting(kind);
    setExportError(null);
    try {
      const saved = await api<Report>(versionUrl);
      if (kind === "deck") {
        const needsTasks = includeSchedule || includeDiagrams;
        const [{ downloadMeetingPptx }, experiments, page, milestones, paperRelations] = await Promise.all([
          import("@/lib/meetingPptx"),
          includeExperiments ? readMeetingExperiments(projectId, experimentSelection) : undefined,
          needsTasks ? api<TasksPage>(`/projects/${projectId}/tasks?limit=${MEETING_TASK_PAGE_LIMIT}`, {
            cache: "no-store",
          }).catch(() => null) : undefined,
          includeDiagrams ? listRoadmapMilestones(projectId) : undefined,
          includeDiagrams ? listPaperRelations(projectId) : undefined,
        ]);
        if (needsTasks && (!page || !Array.isArray(page.items) || !Number.isInteger(page.total) || page.total < page.items.length)) {
          setExportError("无法读取项目任务。请重试，或取消附带任务图后导出周报。");
          return;
        }
        if (includeDiagrams && !milestones) {
          setExportError("无法读取项目里程碑。请重试，或取消附带路线图和任务依赖图后导出周报。");
          return;
        }
        if (includeDiagrams && !paperRelations) {
          setExportError("无法读取项目文献矩阵。请重试，或取消附带论文关系图后导出周报。");
          return;
        }
        const readAt = new Date().toISOString();
        const diagrams = page && milestones ? buildMeetingProjectDiagrams(projectId, saved, readAt, milestones, page) : undefined;
        if (paperRelations) paperRelations.readAt = readAt;
        const snapshot = includeSchedule && page
          ? (await import("@/lib/meetingGanttSnapshot")).buildMeetingGanttSnapshot({
            reportId: saved.id,
            reportVersion: saved.version,
            generatedAt: readAt,
            window: { start: saved.period.start, due: saved.period.end },
            tasks: page.items,
            totalTaskCount: page.total,
          }) : undefined;
        await downloadMeetingPptx(saved, label, snapshot, theme, experiments, diagrams, paperRelations ?? undefined);
      } else {
        const { buildDeliveryBundle, downloadDeliveryBundle } = await import("@/lib/deliveryBundle");
        const scheduleFile = includeSchedule
          ? await fetchFile(archiveUrl.replace("/archive?", "/archive/schedule?")).catch(() => null)
          : undefined;
        if (scheduleFile === null) {
          setExportError("无法读取项目任务。请重试，或取消附带排期后单独导出周报。");
          return;
        }
        const result = await buildDeliveryBundle({
          projectId, report: saved, label, scheduleFile: scheduleFile?.blob,
          getText: async () => (await fetchFile(fileUrl)).blob,
        });
        if (kind === "archive") {
          if (!result.complete) {
            setExportError("成果包缺件，不能归档；请重试。");
            return;
          }
          await api(archiveUrl, { method: "POST", body: result.blob, headers: { "Content-Type": "application/zip" } });
          await archive.reload();
        } else {
          downloadDeliveryBundle(result.blob, result.filename);
          if (!result.complete) setExportError("已下载不完整的成果包；请查看 manifest.json 中缺失的文件。");
        }
      }
    } catch (failure) {
      if (failure instanceof MeetingExperimentError) {
        setExportError(failure.message);
        return;
      }
      if (kind === "archive" && failure instanceof ApiFailure && failure.code === "delivery_archive_exists") {
        await archive.reload();
        return;
      }
      if (failure instanceof ApiFailure && failure.code === "delivery_schedule_changed") {
        setExportError("归档前任务排期发生了变化。请重试以采集最新排期。");
        return;
      }
      setExportError(failure instanceof ApiFailure && failure.status === 404
        ? "该周报版本已不可用，或你无权访问。" : "导出失败，请在 HTTPS 或本机页面重试。");
    } finally {
      setExporting(null);
    }
  }

  return <article className="stack">
    <h3>周报第 {report.version} 版</h3>
    <Sources snapshot={report} zone={zone} />
    <h4>人工填写</h4>
    {SECTIONS.map(([key, title]) => <div key={key}>
      <strong>{title}</strong>
      <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{report.sections[key] || "未填写"}</p>
    </div>)}
    <a href={`/api/v1${fileUrl}`}>下载周报第 {report.version} 版</a>
    <label className="row">
      <input type="checkbox" checked={includeSchedule} disabled={exporting !== null}
        onChange={(event) => setIncludeSchedule(event.target.checked)} />
      在组会 PPTX 和成果包中附带任务排期
    </label>
    <label className="row">
      <input type="checkbox" checked={includeDiagrams} disabled={exporting !== null}
        onChange={(event) => setIncludeDiagrams(event.target.checked)} />
      附带里程碑路线图、任务依赖图和论文关系图（仅独立 PPTX）
    </label>
    <label className="row">
      组会 PPTX 风格（仅独立导出）
      <select value={theme} disabled={exporting !== null}
        onChange={(event) => setTheme(event.target.value as MeetingThemeId)}>
        {Object.entries(MEETING_THEME_NAMES).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
      </select>
    </label>
    <label className="row">
      <input type="checkbox" checked={includeExperiments} disabled={exporting !== null} onChange={(event) => {
        setIncludeExperiments(event.target.checked);
        if (!event.target.checked) setExperimentSelection(EMPTY_EXPERIMENT_SELECTION);
      }} />
      附带实验图表（仅独立 PPTX）
    </label>
    {includeExperiments && <MeetingExperimentControls projectId={projectId} selection={experimentSelection}
      onChange={setExperimentSelection} disabled={exporting !== null} />}
    <button type="button" disabled={exporting !== null} onClick={() => void exportReport("deck")}>
      {exporting === "deck" ? "正在导出组会 PPTX" : "导出组会 PPTX"}
    </button>
    <button type="button" disabled={exporting !== null} onClick={() => void exportReport("bundle")}>
      {exporting === "bundle" ? "正在生成成果包" : "下载成果包 ZIP"}
    </button>
    {archive.error && <ErrorNotice error={archive.error} onRetry={archive.reload} />}
    {archive.data ? <a href={`/api/v1${archiveUrl.replace("/archive?", "/archive/file?")}`}>下载已归档成果包</a> :
      canWrite && !archive.loading && !archive.error && <button type="button" disabled={exporting !== null} onClick={() => void exportReport("archive")}>
        {exporting === "archive" ? "正在归档" : "归档完整成果包"}
      </button>}
    {exportError && <p role="alert">{exportError}</p>}
  </article>;
}

function Editor({ url, initial, saved, cancel }: {
  url: string; initial: Report | null; saved: (report: Report) => void; cancel: () => void;
}) {
  const [sections, setSections] = useState<Sections>(initial?.sections ?? EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      saved(await sendJson<Report>(url, "PUT", { ...sections, expected_version: initial?.version ?? 0 }));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }
  return <form className="stack" aria-label="编辑周报" onSubmit={submit}>
    <p>保存为新版本，并重新采样该日期范围的项目事件。</p>
    {SECTIONS.map(([key, title]) => <label key={key}>{title}
      <textarea value={sections[key]} maxLength={2000} onChange={(e) => setSections({ ...sections, [key]: e.target.value })} />
    </label>)}
    {error && <ErrorNotice error={error} />}
    {error?.status === 409 && <p>已有人保存新版本。请复制未保存内容，再关闭编辑并刷新。</p>}
    <div className="row">
      <button type="submit" disabled={busy}>保存周报新版本</button>
      <button type="button" disabled={busy} onClick={cancel}>取消周报编辑</button>
    </div>
  </form>;
}

function LoadedPeriod({ base, period, canWrite, projectId }: { base: string; period: Period; canWrite: boolean; projectId: string }) {
  const query = new URLSearchParams(period).toString();
  const latestUrl = `${base}?${query}`;
  const latest = useResource(async () => {
    try {
      return await api<Report>(latestUrl);
    } catch (err) {
      if (err instanceof ApiFailure && err.status === 404 && err.code === "weekly_report_not_saved") return null;
      throw err;
    }
  }, latestUrl);
  const [revision, setRevision] = useState<Report | null>(null);
  const [history, setHistory] = useState("");
  const [historical, setHistorical] = useState<Report | null>(null);
  const [editor, setEditor] = useState<{ snapshot: Report | null } | null>(null);
  const [preview, setPreview] = useState<Snapshot | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const current = revision ?? latest.data;
  const shown = historical ?? current;

  async function lookup(action: "preview" | "history") {
    setBusy(true);
    setError(null);
    try {
      if (action === "preview") setPreview((await api<{ snapshot: Snapshot }>(`${base}/preview?${query}`)).snapshot);
      else setHistorical(await api<Report>(`${latestUrl}&version=${encodeURIComponent(history)}`));
    } catch (err) {
      setError(err as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return <div className="stack">
    <p>范围：{period.start} 至 {period.end}（{period.timezone}，含首尾）</p>
    {latest.loading && <Loading />}
    {latest.error && <ErrorNotice error={latest.error} onRetry={latest.reload} />}
    {error && <ErrorNotice error={error} />}
    {editor ? <Editor url={latestUrl} initial={editor.snapshot} cancel={() => setEditor(null)} saved={(report) => {
      setRevision(report); setEditor(null); setHistorical(null); setPreview(null); setError(null);
    }} /> : <>
      {!latest.loading && !latest.error && !shown && <p>该范围还没有已保存的周报。</p>}
      {shown && <ReportView key={shown.version} report={shown} zone={period.timezone} canWrite={canWrite} versionUrl={`${latestUrl}&version=${shown.version}`} projectId={projectId} fileUrl={`${base}/file?${query}&version=${shown.version}`} />}
      <div className="row">
        <button type="button" disabled={busy} onClick={() => { setRevision(null); setHistorical(null); setError(null); void latest.reload(); }}>刷新已保存版</button>
        {canWrite && !latest.loading && !latest.error && !historical && <button type="button" onClick={() => setEditor({ snapshot: current })}>{current ? "编辑当前周报" : "新建周报"}</button>}
        {canWrite && <button type="button" disabled={busy} onClick={() => void lookup("preview")}>预览实时事件</button>}
      </div>
      {current && current.version > 1 && <form className="row" onSubmit={(e) => { e.preventDefault(); void lookup("history"); }}>
        <label>历史版号<input type="number" required min={1} max={current.version} value={history} onChange={(e) => setHistory(e.target.value)} /></label>
        <button type="submit" disabled={busy}>打开历史周报</button>
        {historical && <button type="button" onClick={() => setHistorical(null)}>返回当前版</button>}
      </form>}
    </>}
    {preview && <section aria-label="实时事件预览"><h3>实时预览（未保存）</h3><Sources snapshot={preview} zone={period.timezone} /></section>}
  </div>;
}

export function WeeklyReport({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const [input, setInput] = useState<Period>(dates);
  const [period, setPeriod] = useState<Period | null>(null);
  const base = `/projects/${projectId}/weekly-report`;
  return <section className="panel stack" id="project-reports" aria-label="项目周报">
    <h2>项目周报</h2>
    <form className="row" onSubmit={(e) => { e.preventDefault(); setPeriod(input); }}>
      <label>起始日期<input type="date" required min="1970-01-01" max="2099-12-31" value={input.start} onChange={(e) => setInput({ ...input, start: e.target.value })} /></label>
      <label>结束日期<input type="date" required min={input.start || "1970-01-01"} max="2099-12-31" value={input.end} onChange={(e) => setInput({ ...input, end: e.target.value })} /></label>
      <label>日期时区<select value={input.timezone} onChange={(e) => setInput({ ...input, timezone: e.target.value as Zone })}>
        <option value="Asia/Shanghai">北京时间</option><option value="UTC">UTC</option>
      </select></label>
      <button type="submit">加载周报范围</button>
    </form>
    {!period && <p>请选择 1 至 7 个连续自然日。</p>}
    {period && <LoadedPeriod key={new URLSearchParams(period).toString()} base={base} period={period} canWrite={canWrite} projectId={projectId} />}
  </section>;
}
