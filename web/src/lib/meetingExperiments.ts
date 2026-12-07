import { api, ApiFailure, fetchFile } from "./api";
import { metricPlot, type MetricValues } from "./experimentMetricPlot";

type RunOption = {
  id: string; title: string; created_at: string; outcome: "pending" | "completed" | "failed";
};

type InputVersion = { id: string; name: string; version: string; sha256: string | null };
type Run = RunOption & {
  commit: string;
  dataset_input: InputVersion | null;
  environment_input: InputVersion | null;
};
type Measurement = { name: string; unit: string; baseline: number; candidate: number };
type Artifact = { id: string; filename: string; sha256: string; size_bytes: number; created_at: string };
type Point = { step: number; value: number };
type Loss = { unit: string; stepUnit: "step" | "epoch"; points: Point[] };

export type MeetingExperimentSelection = { baseline: string; candidate: string; loss: string };
export type MeetingExperimentSnapshot = {
  projectId: string;
  baseline: Run | null;
  candidate: Run;
  measurements: Measurement[];
  loss: (Loss & { artifact: Artifact }) | null;
};

export const EMPTY_EXPERIMENT_SELECTION: MeetingExperimentSelection = { baseline: "", candidate: "", loss: "" };
export const LOSS_FILE_EXAMPLE = '{"schema_version":1,"metric":"loss","unit":"","step_unit":"step","points":[{"step":0,"value":0.92},{"step":3,"value":0.61}]}';
const INVALID_LOSS = "Loss 附件格式无效。请使用 UTF-8 JSON，并提供 2 至 200 个严格递增的实际数据点。";
const MAX_ARTIFACT_BYTES = 1024 * 1024;

export class MeetingExperimentError extends Error {}

function runsPath(projectId: string) {
  return `/projects/${projectId}/experiment-runs`;
}

export function listMeetingRuns(projectId: string) {
  return api<{ items: RunOption[]; has_more: boolean }>(`${runsPath(projectId)}?limit=50`);
}

function artifactPath(projectId: string, runId: string) {
  return `${runsPath(projectId)}/${encodeURIComponent(runId)}/artifacts`;
}

export async function listLossArtifacts(projectId: string, runId: string) {
  const items = await api<Artifact[]>(artifactPath(projectId, runId));
  return items.filter(({ filename }) => filename.toLowerCase().endsWith(".loss.json"));
}

function hasKeys(value: unknown, keys: string[]): value is Record<string, unknown> {
  return Boolean(value && typeof value === "object" &&
    Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key)));
}

function parseLoss(buffer: ArrayBuffer): Loss {
  let data: unknown;
  try {
    data = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(buffer));
  } catch {
    throw new MeetingExperimentError(INVALID_LOSS);
  }
  if (!hasKeys(data, ["schema_version", "metric", "unit", "step_unit", "points"]) ||
      data.schema_version !== 1 || data.metric !== "loss" ||
      typeof data.unit !== "string" || data.unit !== data.unit.trim() ||
      Array.from(data.unit).length > 40 || /[\u0000-\u001f\ud800-\udfff\ufffe\uffff]/u.test(data.unit) ||
      (data.step_unit !== "step" && data.step_unit !== "epoch") ||
      !Array.isArray(data.points) || data.points.length < 2 || data.points.length > 200) {
    throw new MeetingExperimentError(INVALID_LOSS);
  }
  const points: Point[] = [];
  for (const point of data.points) {
    if (!hasKeys(point, ["step", "value"]) ||
        typeof point.step !== "number" || !Number.isSafeInteger(point.step) ||
        point.step <= (points.at(-1)?.step ?? -1) ||
        typeof point.value !== "number" || !Number.isFinite(point.value) || Math.abs(point.value) > 1e100) {
      throw new MeetingExperimentError(INVALID_LOSS);
    }
    points.push({ step: point.step, value: point.value });
  }
  return { unit: data.unit, stepUnit: data.step_unit, points };
}

async function readLoss(projectId: string, runId: string, lossId: string) {
  const items = await listLossArtifacts(projectId, runId);
  const artifact = items.find(({ id }) => id === lossId);
  if (!artifact) throw new MeetingExperimentError("选定的 Loss 附件已不可用，请重新选择。");
  const { blob } = await fetchFile(`${artifactPath(projectId, runId)}/${encodeURIComponent(lossId)}/file`);
  if (blob.size !== artifact.size_bytes || blob.size === 0 || blob.size > MAX_ARTIFACT_BYTES) {
    throw new MeetingExperimentError("Loss 附件大小与已保存的记录不符。");
  }
  if (!globalThis.crypto?.subtle) {
    throw new MeetingExperimentError("请通过 HTTPS 或本机页面导出，以校验 Loss 附件。");
  }
  const buffer = await blob.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  const hex = Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
  if (hex !== artifact.sha256) throw new MeetingExperimentError("Loss 附件校验失败，请重新上传。");
  return { ...parseLoss(buffer), artifact };
}

async function readRuns(projectId: string, baselineId: string, candidateId: string) {
  if (!baselineId) {
    const candidate = await api<Run>(`${runsPath(projectId)}/${encodeURIComponent(candidateId)}`);
    return { baseline: null, candidate, metrics: [] };
  }
  const params = new URLSearchParams({ baseline_id: baselineId, candidate_id: candidateId });
  return api<{ baseline: Run; candidate: Run; metrics: (MetricValues & { name: string; unit: string })[] }>(
    `${runsPath(projectId)}/compare?${params}`,
  );
}

export async function readMeetingExperiments(
  projectId: string, selection: MeetingExperimentSelection,
): Promise<MeetingExperimentSnapshot> {
  if (!selection.candidate) throw new MeetingExperimentError("请选择已完成的对比实验。");
  if (!selection.baseline && !selection.loss) {
    throw new MeetingExperimentError("请选择基线实验或 Loss 附件。");
  }
  if (selection.baseline === selection.candidate) {
    throw new MeetingExperimentError("请选择两次不同的实验运行。");
  }

  try {
    const { baseline, candidate, metrics } = await readRuns(projectId, selection.baseline, selection.candidate);
    if (candidate.id !== selection.candidate || candidate.outcome !== "completed" ||
        (baseline && (baseline.id !== selection.baseline || baseline.outcome !== "completed"))) {
      throw new MeetingExperimentError("请选择当前项目中已完成的实验运行。");
    }
    const measurements = metrics.flatMap((metric) => {
      const { name, unit, baseline, candidate } = metric;
      return baseline !== null && candidate !== null && metricPlot(metric)
        ? [{ name, unit, baseline, candidate }] : [];
    });
    const loss = selection.loss ? await readLoss(projectId, candidate.id, selection.loss) : null;
    if (measurements.length === 0 && loss === null) {
      throw new MeetingExperimentError("两次实验没有同名同单位的可比较指标。请选择其他运行或附上 Loss 数据。");
    }
    return { projectId, baseline, candidate, measurements, loss };
  } catch (failure) {
    if (failure instanceof ApiFailure) {
      throw new MeetingExperimentError(failure.status === 404
        ? "选定实验或附件已不可用，请重新选择。"
        : "无法读取选定的实验数据，请重试。");
    }
    throw failure;
  }
}
