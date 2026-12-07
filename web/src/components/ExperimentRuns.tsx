"use client";

import { type FormEvent, useEffect, useState } from "react";
import { ExperimentMetricCharts } from "@/components/ExperimentMetricCharts";
import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { useResource } from "@/lib/useResource";

type Summary = {
  id: string;
  title: string;
  outcome: "pending" | "completed" | "failed";
  created_at: string;
};
type Input = { id: string; name: string; version: string; source: string; sha256: string | null };
type Kind = "dataset" | "environment";
type Metric = { name: string; unit: string; value: number };
type Execution = {
  job_id: string | null;
  backend: string;
  status: string;
  submitted_at: string | null;
  logs: string;
  output: string | null;
  error: string | null;
  duration_ms: number | null;
  updated_at: string | null;
};
type Run = Summary & {
  metrics: Metric[]; dataset_input: Input | null; environment_input: Input | null;
  commit: string; dataset_version: string; environment: string; seed: number;
  parameters: string; result: string; execution?: Execution | null;
};
type Page = { items: Summary[]; has_more: boolean };
const EXECUTION_LABEL: Record<string, string> = {
  submitted: "已提交", running: "运行中", succeeded: "成功", failed: "失败", unavailable: "不可用",
};
function executionActive(execution: Execution | null): boolean {
  return execution?.status === "submitted" || execution?.status === "running";
}
const OUTCOME = { pending: "待观察", completed: "已完成", failed: "失败" };
const LABELS = { commit: "Git 提交", dataset_version: "数据版本", environment: "环境", seed: "随机种子", parameters: "参数", result: "结果或失败说明" } as const;
const LIMIT = 10;


type Comparison = {
  baseline: Run; candidate: Run; changed_inputs: string[]; unverified_inputs: string[];
  metrics: { name: string; unit: string; baseline: number | null; candidate: number | null; delta: number | null }[];
};
const COMPARE_LABEL: Record<string, string> = {
  commit: "Git 提交", seed: "随机种子", parameters: "参数", dataset: "数据集", environment: "环境",
};

type StatisticsGroup = {
  run_ids: string[]; values: number[]; n: number;
  mean: number | null; sd: number | null; status: string;
};
type MetricStatistics = {
  name: string; unit: string; baseline: StatisticsGroup; candidate: StatisticsGroup;
  difference: number | null; ci_low: number | null; ci_high: number | null;
  statistic: number | null; df: number | null; p_value: number | null;
  adjusted_p_value?: number | null;
  method: string; method_label: string; effect_size: number | null; status: string; warnings: string[];
};
type Statistics = {
  baseline_ids: string[]; candidate_ids: string[]; excluded_failed_ids: string[];
  method: string; method_label: string; seed: number; warnings: string[]; metrics: MetricStatistics[];
};
const STATS_METHODS = { welch: "Welch t 检验", mann_whitney: "Mann–Whitney U 检验（正态近似）" } as const;
type StatsMethod = keyof typeof STATS_METHODS;

function formatNumber(value: number | null, digits = 6): string {
  if (value === null || !Number.isFinite(value)) return "—";
  if (value === 0) return "0";
  return String(Number(value.toPrecision(digits)));
}

function formatP(value: number | null): string {
  if (value === null) return "—";
  if (value < 0.001) return "< 0.001";
  return formatNumber(value, 4);
}

function formatMeanSd(group: StatisticsGroup): string {
  if (group.mean === null) return "—";
  return group.sd === null
    ? formatNumber(group.mean)
    : `${formatNumber(group.mean)} ± ${formatNumber(group.sd)}`;
}

function formatCi(low: number | null, high: number | null): string {
  return low === null || high === null ? "—" : `${formatNumber(low)} ~ ${formatNumber(high)}`;
}

function ExperimentStatistics({ url, baselineId, candidateId }: {
  url: string; baselineId: string; candidateId: string;
}) {
  const [method, setMethod] = useState<StatsMethod>("welch");
  const query = new URLSearchParams({ baseline_id: baselineId, candidate_id: candidateId, method });
  const key = `${url}/statistics:${baselineId}:${candidateId}:${method}`;
  const stats = useResource(() => api<Statistics>(`${url}/statistics?${query}`), key);
  return <section aria-label="统计检验" className="stack">
    <h3>统计检验</h3>
    <div className="row">
      <label>检验方法<select value={method} disabled={stats.loading} onChange={(event) => setMethod(event.target.value as StatsMethod)}>
        {Object.entries(STATS_METHODS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select></label>
      <span className="muted small">按名称和单位分组；样本不足或方差为零时不计算 p 值。</span>
    </div>
    {stats.loading && <Loading />}
    {stats.error && <ErrorNotice error={stats.error} onRetry={stats.reload} />}
    {stats.data && <>
      <div style={{ overflowX: "auto" }}>
        <table data-testid="experiment-stats">
          <thead><tr>
            <th scope="col">指标</th><th scope="col">基线 n</th><th scope="col">对比 n</th>
            <th scope="col">基线 均值 ± 标准差</th><th scope="col">对比 均值 ± 标准差</th>
            <th scope="col">差值</th><th scope="col">95% 置信区间</th>
            <th scope="col">p 值（{stats.data.method_label}）</th>
            <th scope="col">校正后 p（Holm）</th>
            <th scope="col">效应量（Cohen&apos;s d）</th><th scope="col">警告</th>
          </tr></thead>
          <tbody>{stats.data.metrics.length ? stats.data.metrics.map((metric) => <tr
            key={JSON.stringify([metric.name, metric.unit])} data-testid="experiment-stats-row"
          >
            <th scope="row">{metric.name}{metric.unit && `（${metric.unit}）`}</th>
            <td>{metric.baseline.n}</td><td>{metric.candidate.n}</td>
            <td>{formatMeanSd(metric.baseline)}</td><td>{formatMeanSd(metric.candidate)}</td>
            <td>{formatNumber(metric.difference)}</td>
            <td>{formatCi(metric.ci_low, metric.ci_high)}</td>
            <td>{formatP(metric.p_value)}</td>
            <td>{formatP(metric.adjusted_p_value ?? null)}</td>
            <td>{formatNumber(metric.effect_size)}</td>
            <td>{metric.warnings.join("；") || "—"}</td>
          </tr>) : <tr><td colSpan={11}>所选记录没有可比较的指标。</td></tr>}</tbody>
        </table>
      </div>
      <p className="muted small" data-testid="experiment-stats-warnings">警告：{stats.data.warnings.join("；")}</p>
      <details><summary>每条样本使用的记录和值</summary>
        <ul>{stats.data.metrics.map((metric) => <li key={JSON.stringify([metric.name, metric.unit])}>
          {metric.name}{metric.unit && `（${metric.unit}）`}：基线 {metric.baseline.values.join("、") || "无"}
          （{metric.baseline.run_ids.map((id) => id.slice(0, 8)).join("、") || "无记录"}）；
          对比 {metric.candidate.values.join("、") || "无"}
          （{metric.candidate.run_ids.map((id) => id.slice(0, 8)).join("、") || "无记录"}）。
        </li>)}</ul>
        <p className="muted small">差值 = 对比均值 − 基线均值；置信区间由固定种子 {stats.data.seed} 的 bootstrap 生成。每组只有一条记录时仅显示描述性差值。</p>
      </details>
    </>}
  </section>;
}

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
      <ExperimentStatistics
        key={`${baseline}:${candidate}`}
        url={url}
        baselineId={baseline}
        candidateId={candidate}
      />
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

function ExecutionPanel({ url, canWrite }: { url: string; canWrite: boolean }) {
  const executionUrl = `${url}/execution`;
  const [execution, setExecution] = useState<Execution | null>(null);
  const [checked, setChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  useEffect(() => {
    let cancelled = false;
    api<Execution>(executionUrl)
      .then((data) => { if (!cancelled) setExecution(data); })
      .catch((failure) => {
        // A run that was never submitted has no execution yet; that is not an error.
        if (failure instanceof ApiFailure && failure.status === 404) return;
        if (!cancelled) setError(failure as ApiFailure);
      })
      .finally(() => { if (!cancelled) setChecked(true); });
    return () => { cancelled = true; };
  }, [executionUrl]);

  useEffect(() => {
    if (!executionActive(execution)) return;
    const timer = setTimeout(() => {
      api<Execution>(executionUrl)
        .then(setExecution)
        .catch((failure) => setError(failure as ApiFailure));
    }, 2000);
    return () => clearTimeout(timer);
  }, [execution, executionUrl]);

  async function execute() {
    if (busy || executionActive(execution)) return;
    setBusy(true);
    setError(null);
    try {
      setExecution(await sendJson<Execution>(`${url}/execute`, "POST"));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const unavailable = error?.code === "runner_unavailable";
  return <section aria-label="实验执行与日志">
    <h3>执行与日志</h3>
    <p className="muted small">平台不会执行任意 shell；只有部署配置了执行桥接（NOTEBOOK_RUNNER_URL）时，才会提交这份编译后的任务并轮询真实状态。</p>
    {canWrite && <button type="button" disabled={busy || executionActive(execution)} onClick={() => void execute()}>
      {busy ? "提交中…" : executionActive(execution) ? "运行中…" : "运行"}
    </button>}
    {unavailable && <div className="notice info" data-testid="execution-unavailable">
      当前部署未配置实验执行桥接，无法提交任务；实验记录与结果说明仍然保留。
    </div>}
    {error && !unavailable && <ErrorNotice error={error} />}
    {checked && !execution && !error && <p className="muted small">尚未提交执行。</p>}
    {execution && <div className="stack" data-testid="execution-panel">
      <div className="row">
        <span>状态：{EXECUTION_LABEL[execution.status] ?? execution.status}</span>
        <span className="muted small">后端：{execution.backend}</span>
        {execution.job_id && <span className="muted small">任务 ID：{execution.job_id}</span>}
        {execution.duration_ms !== null && <span className="muted small">耗时 {execution.duration_ms} ms</span>}
      </div>
      {execution.error && <p className="notice warn">{execution.error}</p>}
      {execution.output && <div>
        <strong>输出</strong>
        <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: 240, overflow: "auto" }}>{execution.output}</pre>
      </div>}
      <div>
        <strong>日志</strong>
        <pre data-testid="execution-logs" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: 240, overflow: "auto" }}>{execution.logs || "（暂无日志）"}</pre>
      </div>
    </div>}
  </section>;
}

type ReproduceItem = {
  kind: "dataset" | "environment" | "artifact";
  id: string | null;
  label: string;
  status: "present" | "missing" | "changed";
  detail: string | null;
};
type Reproduction = {
  schema_version: number;
  run_id: string;
  status: "reproducible" | "drift" | "incomplete";
  execution_claimed: boolean;
  items: ReproduceItem[];
  rerun: { performed: boolean; run_id?: string; reason?: string } | null;
};
const REPRODUCTION_LABEL = { reproducible: "可复现", drift: "有漂移", incomplete: "不完整" } as const;
const ITEM_LABEL = { present: "存在", missing: "缺失", changed: "已变化" } as const;

function ReproductionPanel({ url, canWrite }: { url: string; canWrite: boolean }) {
  const [result, setResult] = useState<Reproduction | null>(null);
  const [rerun, setRerun] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function check() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const query = rerun ? "?rerun=true" : "";
      setResult(await sendJson<Reproduction>(`${url}/reproduce${query}`, "POST"));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return <section aria-label="复现检查">
    <h3>复现检查</h3>
    <p className="muted small">只核对所引用的数据集、环境与已存附件是否仍与记录一致；不会执行实验，也不代表结果已被复现。</p>
    <div className="row">
      <button type="button" disabled={busy} onClick={() => void check()}>
        {busy ? "检查中…" : "复现检查"}
      </button>
      {canWrite && <label className="row">
        <input type="checkbox" checked={rerun} disabled={busy} onChange={(event) => setRerun(event.target.checked)} />
        检查通过时创建复跑记录
      </label>}
    </div>
    {error && <ErrorNotice error={error} />}
    {result && <div className="stack" data-testid="reproduction-result">
      <p>状态：<strong>{REPRODUCTION_LABEL[result.status]}</strong>{!result.execution_claimed && <span className="muted small">（未执行实验）</span>}</p>
      <ul className="list">
        {result.items.map((item, index) => <li className="list-item" key={`${item.kind}:${item.id ?? index}`}>
          <div className="row-between">
            <span>{item.kind === "artifact" ? "附件" : item.kind === "dataset" ? "数据集" : "环境"} · {item.label || "未命名"}</span>
            <span className={`badge ${item.status === "present" ? "succeeded" : "queued"}`}>{ITEM_LABEL[item.status]}</span>
          </div>
          {item.id && <span className="muted small" style={{ overflowWrap: "anywhere" }}>{item.id}</span>}
          {item.detail && <span className="muted small">{item.detail}</span>}
        </li>)}
      </ul>
      {result.rerun && (result.rerun.performed
        ? <p>已创建复跑记录：<code>{result.rerun.run_id}</code>（原记录未修改）</p>
        : <p className="muted small">未创建复跑记录：{result.rerun.reason}</p>)}
    </div>}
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
    {item.data && <ExecutionPanel key={`${url}:execution`} url={url} canWrite={canWrite} />}
    {item.data && <ReproductionPanel key={`${url}:reproduce`} url={url} canWrite={canWrite} />}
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
