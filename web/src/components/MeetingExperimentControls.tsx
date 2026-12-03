"use client";

import { ErrorNotice, Loading } from "@/components/ui";
import {
  listLossArtifacts, listMeetingRuns, LOSS_FILE_EXAMPLE, type MeetingExperimentSelection,
} from "@/lib/meetingExperiments";
import { useResource } from "@/lib/useResource";

function LossPicker({ projectId, candidate, selected, select }: {
  projectId: string; candidate: string; selected: string; select: (id: string) => void;
}) {
  const artifacts = useResource(() => listLossArtifacts(projectId, candidate), `${projectId}/${candidate}`);
  return <>
    {artifacts.loading && <Loading label="正在查找 Loss 附件…" />}
    {artifacts.error && <ErrorNotice error={artifacts.error} onRetry={artifacts.reload} />}
    {!!artifacts.data?.length && <label className="row">
      Loss 附件
      <select value={selected} onChange={(event) => select(event.target.value)}>
        <option value="">省略 Loss 曲线</option>
        {artifacts.data.map(({ id, filename, sha256 }) => <option key={id} value={id}>
          {filename} · {sha256.slice(0, 10)}
        </option>)}
      </select>
    </label>}
    {artifacts.data?.length === 0 && <p>该次运行还没有 .loss.json 附件。可在实验运行记录中上传。</p>}
    <details>
      <summary>查看 Loss 附件格式</summary>
      <p>文件名以 .loss.json 结尾。提供 2 至 200 个按步数或轮次严格递增的实际记录。</p>
      <code style={{ overflowWrap: "anywhere" }}>{LOSS_FILE_EXAMPLE}</code>
    </details>
  </>;
}

export function MeetingExperimentControls({ projectId, selection, onChange, disabled }: {
  projectId: string;
  selection: MeetingExperimentSelection;
  onChange: (selection: MeetingExperimentSelection) => void;
  disabled: boolean;
}) {
  const runs = useResource(() => listMeetingRuns(projectId), projectId);
  const completed = runs.data?.items.filter((item) => item.outcome === "completed") ?? [];
  const formatRun = (item: (typeof completed)[number]) => `${item.title} · ${item.created_at.slice(0, 10)} · ${item.id.slice(0, 8)}`;

  return <fieldset className="stack" disabled={disabled}>
    <legend>实验图表数据</legend>
    {runs.loading && <Loading label="正在加载项目实验…" />}
    {runs.error && <ErrorNotice error={runs.error} onRetry={runs.reload} />}
    {runs.data?.has_more && <p>显示最近 50 次运行中已完成的记录。</p>}
    {runs.data && completed.length === 0 && <p>当前列表没有已完成的实验运行。</p>}
    {completed.length > 0 && <>
      <label className="row">
        对比实验
        <select value={selection.candidate} onChange={(event) => {
          const candidate = event.target.value;
          onChange({ candidate, baseline: candidate === selection.baseline ? "" : selection.baseline, loss: "" });
        }}>
          <option value="">选择已完成的运行</option>
          {completed.map((item) => <option key={item.id} value={item.id}>{formatRun(item)}</option>)}
        </select>
      </label>
      <label className="row">
        基线实验
        <select value={selection.baseline} onChange={(event) => onChange({ ...selection, baseline: event.target.value })}>
          <option value="">省略性能对比</option>
          {completed.filter(({ id }) => id !== selection.candidate).map((item) => (
            <option key={item.id} value={item.id}>{formatRun(item)}</option>
          ))}
        </select>
      </label>
      {selection.candidate && <LossPicker key={selection.candidate} projectId={projectId} candidate={selection.candidate}
        selected={selection.loss} select={(loss) => onChange({ ...selection, loss })} />}
    </>}
  </fieldset>;
}
