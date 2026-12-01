"use client";

import { type FormEvent, useState } from "react";
import { ExperimentMetricCharts } from "@/components/ExperimentMetricCharts";
import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { useResource } from "@/lib/useResource";

type Summary = { id: string; title: string; outcome: "completed" | "failed"; created_at: string };
type Input = { id: string; name: string; version: string; source: string; sha256: string | null };
type Kind = "dataset" | "environment";
type Metric = { name: string; unit: string; value: number };
type Run = Summary & { metrics: Metric[]; dataset_input: Input | null; environment_input: Input | null; commit: string; dataset_version: string; environment: string; seed: number; parameters: string; result: string };
type Page = { items: Summary[]; has_more: boolean };
const OUTCOME = { completed: "已完成", failed: "失败" };
const LABELS = { commit: "Git 提交", dataset_version: "数据版本", environment: "环境", seed: "随机种子", parameters: "参数", result: "结果或失败说明" } as const;
const LIMIT = 10;


type Comparison = {
  baseline: Run; candidate: Run; changed_inputs: string[]; unverified_inputs: string[];
  metrics: { name: string; unit: string; baseline: number | null; candidate: number | null; delta: number | null }[];
};
const COMPARE_LABEL: Record<string, string> = {
  commit: "Git 提交", seed: "随机种子", parameters: "参数", dataset: "数据集", environment: "环境",
};

function ComparisonInputs({ baseline, candidate }: Pick<Comparison, "baseline" | "candidate">) {
  const inputs = (run: Run) => [
    run.commit, run.seed, run.parameters || "未填写",
    run.dataset_input ? `${run.dataset_version}（${run.dataset_input.id}）` : `${run.dataset_version}（手填，未绑定）`,
    run.environment_input ? `${run.environment}（${run.environment_input.id}）` : `${run.environment}（手填，未绑定）`,
    run.result,
  ];
  const fields = ["Git 提交", "随机种子", "参数", "数据集", "环境", "外部结果说明"];
  const left = inputs(baseline);
  const right = inputs(candidate);
  return <details>
    <summary>查看两次运行的输入和结果说明</summary>
    <div style={{ overflowX: "auto" }}>
      <table style={{ tableLayout: "fixed", width: "100%", overflowWrap: "anywhere", whiteSpace: "pre-wrap" }}>
        <thead><tr><th scope="col">记录</th><th scope="col">基线</th><th scope="col">对比</th></tr></thead>
        <tbody>{fields.map((field, i) => <tr key={field}>
          <th scope="row">{field}</th><td>{left[i]}</td><td>{right[i]}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </details>;
}

function ComparisonPanel({ url, runs }: { url: string; runs: Summary[] }) {
  const [baseline, setBaseline] = useState("");
  const [candidate, setCandidate] = useState("");
  const [result, setResult] = useState<Comparison | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  async function compare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!baseline || !candidate || baseline === candidate || busy) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const query = new URLSearchParams({ baseline_id: baseline, candidate_id: candidate });
      setResult(await api<Comparison>(`${url}/compare?${query}`));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }
  const options = runs.map((run) => <option key={run.id} value={run.id}>{run.title} · {formatTime(run.created_at)} · {run.id.slice(0, 8)}</option>);
  return <section aria-label="实验对比" className="stack">
    <h3>实验对比</h3>
    <form onSubmit={compare} className="row">
      <label>基线实验<select value={baseline} required disabled={busy} onChange={(e) => { setBaseline(e.target.value); setResult(null); }}><option value="">选择基线</option>{options}</select></label>
      <label>对比实验<select value={candidate} required disabled={busy} onChange={(e) => { setCandidate(e.target.value); setResult(null); }}><option value="">选择对比</option>{options}</select></label>
      <button type="submit" disabled={busy || !baseline || !candidate || baseline === candidate}>比较指标</button>
    </form>
    {error && <ErrorNotice error={error} />}
    {result && <>
      <p>{result.baseline.title}（{OUTCOME[result.baseline.outcome]}） → {result.candidate.title}（{OUTCOME[result.candidate.outcome]}）</p>
      <p>已登记输入差异：{result.changed_inputs.map((field) => COMPARE_LABEL[field]).join("、") || "未发现"}。</p>
      {!!result.unverified_inputs.length && <p>未绑定固定版本，不能确认一致：{result.unverified_inputs.map((field) => COMPARE_LABEL[field]).join("、")}。</p>}
      <p>差值是对比减基线，仅比较同名同单位且两次均完成的记录，不代表复现成功。</p>
      {result.metrics.length ? <table><thead><tr><th>指标</th><th>单位</th><th>基线</th><th>对比</th><th>差值</th></tr></thead><tbody>
        {result.metrics.map((metric) => <tr key={JSON.stringify([metric.name, metric.unit])}>
          <th scope="row">{metric.name}</th><td>{metric.unit || "—"}</td><td>{metric.baseline ?? "—"}</td><td>{metric.candidate ?? "—"}</td>
          <td>{metric.delta === null ? "—" : Number(metric.delta.toPrecision(12))}</td>
        </tr>)}
      </tbody></table> : <p>两次运行均未登记指标。</p>}
      <ExperimentMetricCharts metrics={result.metrics} />
      <ComparisonInputs baseline={result.baseline} candidate={result.candidate} />
    </>}
  </section>;
}

type Attachment = { id: string; filename: string; sha256: string; size_bytes: number };

function Attachments({ url, canWrite }: { url: string; canWrite: boolean }) {
  const endpoint = `${url}/artifacts`;
  const items = useResource(() => api<Attachment[]>(endpoint), endpoint);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<ApiFailure | null>(null);

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const file = new FormData(form).get("attachment");
    if (!(file instanceof File) || !file.size || file.size > 1048576) {
      setFailure(new ApiFailure(422, "experiment_attachment_size", "Choose a file from 1 byte to 1 MiB"));
      return;
    }
    setBusy(true);
    setFailure(null);
    try {
      await api(`${endpoint}?${new URLSearchParams({ filename: file.name })}`, {
        method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" },
      });
      form.reset();
      await items.reload();
    } catch (error) {
      setFailure(error as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return <section aria-label="实验结果附件">
    <h3>实验结果附件</h3>
    {items.loading && <Loading />}
    {items.error && <ErrorNotice error={items.error} onRetry={items.reload} />}
    {items.data?.length === 0 && <p>还没有结果附件。</p>}
    {!!items.data?.length && <ul>{items.data.map((item) => <li key={item.id}>
      <a href={`/api/v1${endpoint}/${item.id}/file`}>{item.filename}</a> · {item.size_bytes} 字节
      <div style={{ overflowWrap: "anywhere" }}>SHA-256 <code>{item.sha256}</code></div>
    </li>)}</ul>}
    {canWrite && !items.error && (items.data?.length ?? 0) < 10 && <form onSubmit={upload} className="stack">
      <label>选择结果文件<input type="file" name="attachment" required disabled={busy} /></label>
      {failure && <ErrorNotice error={failure} />}
      <button type="submit" disabled={busy}>上传结果附件</button>
      <p>每份最多 1 MiB，每个实验最多 10 份；上传不会替换已有文件。</p>
    </form>}
  </section>;
}

function Detail({ url, canWrite }: { url: string; canWrite: boolean }) {
  const item = useResource(() => api<Run>(url), url);
  return <div>
    {item.loading && <Loading />}
    {item.error && <ErrorNotice error={item.error} onRetry={item.reload} />}
    {item.data && <dl>{Object.entries(LABELS).map(([key, label]) => <div key={key}>
      <dt>{label}</dt><dd style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{item.data?.[key as keyof typeof LABELS] || (key === "seed" ? 0 : "未填写")}</dd>
    </div>)}{[item.data.dataset_input, item.data.environment_input].map((input) => input && <div key={input.id}>
      <dt>{input.name} · {input.version}</dt>
      <dd style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{input.source || "未登记来源"}{input.sha256 && ` · SHA-256 ${input.sha256}`}</dd>
    </div>)}</dl>}
    {!!item.data?.metrics.length && <ul aria-label="已登记指标">{item.data.metrics.map((metric) => <li key={JSON.stringify([metric.name, metric.unit])}>{metric.name}：{metric.value} {metric.unit}</li>)}</ul>}
    {item.data && <a href={`/api/v1${url}/manifest`}>下载实验记录清单</a>}
    {item.data && <Attachments url={url} canWrite={canWrite} />}
  </div>;
}

function InputRegistry({ endpoint, kind, versions, canWrite, reload, error, loading }: {
  endpoint: string; kind: Kind; versions: Input[] | null; canWrite: boolean;
  reload: () => Promise<void>; error: ApiFailure | null; loading: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<ApiFailure | null>(null);
  const label = kind === "dataset" ? "数据集" : "环境";
  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setFailure(null);
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    try {
      await sendJson(endpoint, "POST", { ...values, kind, sha256: String(values.sha256).trim() || null });
      form.reset();
      await reload();
    } catch (error) {
      setFailure(error as ApiFailure);
    } finally {
      setBusy(false);
    }
  }
  async function remove(item: Input) {
    if (busy) return;
    setBusy(true);
    setFailure(null);
    try {
      await sendJson(`${endpoint}/${item.id}`, "DELETE");
      await reload();
    } catch (error) {
      setFailure(error as ApiFailure);
    } finally {
      setBusy(false);
    }
  }
  return <section aria-label={`${label}版本目录`}>
    <h3>{label}版本目录（最近 50 条）</h3>
    {loading && <Loading />}
    {error && <ErrorNotice error={error} onRetry={reload} />}
    {versions?.length === 0 && <p>还没有已登记版本。</p>}
    {!!versions?.length && <ul>{versions.map((item) => <li key={item.id}>
      {item.name} · {item.version}{item.source && ` · ${item.source}`}
      {item.sha256 && <code style={{ overflowWrap: "anywhere" }}> · {item.sha256}</code>}
      {canWrite && (
        <button
          type="button"
          disabled={busy}
          aria-label={`删除${label}版本 ${item.name} · ${item.version}`}
          onClick={() => void remove(item)}
        >
          删除
        </button>
      )}
    </li>)}</ul>}
    {canWrite && <form onSubmit={add} className="stack">
      <label>{label}名称<input name="name" required maxLength={200} /></label>
      <label>版本标签<input name="version" required maxLength={100} /></label>
      <label>来源说明<textarea name="source" maxLength={2000} /></label>
      <label>SHA-256（可选）<input name="sha256" pattern="[a-fA-F0-9]{64}" maxLength={64} /></label>
      {failure && <ErrorNotice error={failure} />}
      <button type="submit" disabled={busy}>登记{label}版本</button>
    </form>}
  </section>;
}

export function ExperimentRuns({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const url = `/projects/${projectId}/experiment-runs`;
  const inputs = `/projects/${projectId}/experiment-input-versions`;
  const datasets = useResource(() => api<Input[]>(`${inputs}?kind=dataset`), `${inputs}:dataset`);
  const environments = useResource(() => api<Input[]>(`${inputs}?kind=environment`), `${inputs}:environment`);
  const [dataset, setDataset] = useState("");
  const [environment, setEnvironment] = useState("");
  const [metricRows, setMetricRows] = useState<number[]>([]);
  const [nextMetric, setNextMetric] = useState(0);
  const [offset, setOffset] = useState(0);
  const list = useResource(() => api<Page>(`${url}?offset=${offset}&limit=${LIMIT}`), `${url}:${offset}`);
  const [open, setOpen] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function record(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const data = new FormData(event.currentTarget);
      const form = Object.fromEntries([...data].filter(([key]) => !key.startsWith("metric_")));
      const metrics = metricRows.map((id) => ({
        name: String(data.get(`metric_name_${id}`)), unit: String(data.get(`metric_unit_${id}`)), value: Number(data.get(`metric_value_${id}`)),
      }));
      const item = await sendJson<Run>(url, "POST", { ...form, metrics, seed: Number(form.seed), dataset_input_id: dataset || null, environment_input_id: environment || null });
      setOpen(item.id);
      setMetricRows([]);
      setEditing(false);
      if (offset) setOffset(0);
      else await list.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return <section className="panel stack" id="project-experiments" aria-label="实验运行记录">
    <h2>实验运行记录</h2>
    <p>仅登记外部已经运行的实验；平台不执行代码，也不验证结果是否可复现。</p>
    <details><summary>数据集与环境版本目录</summary>
      <InputRegistry endpoint={inputs} kind="dataset" versions={datasets.data} canWrite={canWrite} reload={datasets.reload} error={datasets.error} loading={datasets.loading} />
      <InputRegistry endpoint={inputs} kind="environment" versions={environments.data} canWrite={canWrite} reload={environments.reload} error={environments.error} loading={environments.loading} />
    </details>
    {canWrite && !editing && <button type="button" onClick={() => setEditing(true)}>登记外部实验</button>}
    {canWrite && editing && <form className="stack" onSubmit={record}>
      <label>实验名称<input name="title" required maxLength={200} /></label>
      <label>Git 提交<input name="commit" required pattern="(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})" maxLength={64} /></label>
      <label>已登记数据版本<select aria-label="已登记数据版本" value={dataset} onChange={(e) => setDataset(e.target.value)}>
        <option value="">手填数据版本</option>{datasets.data?.map((row) => <option key={row.id} value={row.id}>{row.name} · {row.version}</option>)}
      </select></label>
      {!dataset && <label>数据版本<input name="dataset_version" required maxLength={300} /></label>}
      <label>已登记环境版本<select aria-label="已登记环境版本" value={environment} onChange={(e) => setEnvironment(e.target.value)}>
        <option value="">手填环境</option>{environments.data?.map((row) => <option key={row.id} value={row.id}>{row.name} · {row.version}</option>)}
      </select></label>
      {!environment && <label>环境<textarea name="environment" required maxLength={4000} /></label>}
      <label>随机种子<input name="seed" type="number" min={-2147483648} max={2147483647} required /></label>
      <label>参数<textarea name="parameters" maxLength={4000} /></label>
      <label>结果或失败说明<textarea name="result" required maxLength={4000} /></label>
      <label>外部运行状态<select name="outcome"><option value="completed">已完成</option><option value="failed">失败</option></select></label>
      <fieldset><legend>结构化指标（可选）</legend>
        {metricRows.map((id, index) => <div className="row" key={id}>
          <label>指标名称 {index + 1}<input name={`metric_name_${id}`} required maxLength={80} /></label>
          <label>指标单位 {index + 1}<input name={`metric_unit_${id}`} maxLength={40} /></label>
          <label>指标数值 {index + 1}<input name={`metric_value_${id}`} type="number" step="any" required min={-1e100} max={1e100} /></label>
          <button type="button" disabled={busy} onClick={() => setMetricRows((rows) => rows.filter((row) => row !== id))}>移除此指标</button>
        </div>)}
        <button type="button" disabled={busy || metricRows.length >= 20} onClick={() => { setMetricRows([...metricRows, nextMetric]); setNextMetric(nextMetric + 1); }}>添加指标</button>
      </fieldset>
      {error && <ErrorNotice error={error} />}
      <div className="row"><button type="submit" disabled={busy}>保存实验记录</button>
        <button type="button" disabled={busy} onClick={() => { setEditing(false); setMetricRows([]); setError(null); }}>取消登记</button></div>
    </form>}
    {list.loading && <Loading />}
    {list.error && <ErrorNotice error={list.error} onRetry={list.reload} />}
    {list.data?.items.length === 0 && <p>还没有实验记录。</p>}
    {!!list.data?.items.length && <ul className="list">{list.data.items.map((item) => <li className="list-item" key={item.id}>
      <button type="button" aria-expanded={open === item.id} onClick={() => setOpen(open === item.id ? null : item.id)}>{item.title}</button>
      <span className="muted small">外部登记：{OUTCOME[item.outcome]} · {formatTime(item.created_at)}</span>
      {open === item.id && <Detail key={item.id} url={`${url}/${item.id}`} canWrite={canWrite} />}
    </li>)}</ul>}
    {(list.data?.items.length ?? 0) >= 2 && <ComparisonPanel key={offset} url={url} runs={list.data!.items} />}
    <div className="row">
      {offset > 0 && <button type="button" onClick={() => setOffset(offset - LIMIT)}>上一页实验</button>}
      {list.data?.has_more && <button type="button" onClick={() => setOffset(offset + LIMIT)}>下一页实验</button>}
    </div>
  </section>;
}
