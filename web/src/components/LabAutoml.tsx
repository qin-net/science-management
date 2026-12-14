"use client";

import * as echarts from "echarts";
import { type FormEvent, useEffect, useRef, useState } from "react";

import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { useResource } from "@/lib/useResource";

type ParamKind = "numeric" | "enum" | "categorical";
type Direction = "minimize" | "maximize";

type Space = {
  name: string;
  kind: ParamKind;
  low: number | null;
  high: number | null;
  step: number | null;
  log: boolean;
  values: string[] | null;
};

type Objective = {
  name: string;
  metric_name: string;
  unit: string;
  direction: Direction;
};

type Trial = {
  id: string;
  number: number;
  params: Record<string, number | string>;
  readings: Record<string, number>;
  run_id: string | null;
  source: "injected" | "experiment_run";
  status: "completed" | "failed";
  failure_reason: string;
  duration_seconds: number;
  tokens: number;
  gpu_seconds: number;
  created_at: string;
  created_by: string;
};

type BudgetState = {
  max_trials: number;
  max_seconds: number | null;
  max_tokens: number | null;
  max_gpu_seconds: number | null;
  warning_ratio: number;
  used: Record<string, number>;
  ratios: Record<string, number | null>;
};

type Alert = {
  id: string;
  resource: "trials" | "seconds" | "tokens" | "gpu_seconds";
  severity: "warning" | "critical";
  measured: number;
  limit_value: number;
  ratio: number;
  threshold: number;
  message: string;
  created_at: string;
};

type Study = {
  id: string;
  name: string;
  engine: "optuna" | "fallback";
  status: "ready" | "completed";
  seed: number;
  created_at: string;
  created_by: string;
  space: Space[];
  objectives: Objective[];
  budget: BudgetState;
  trials: Trial[];
  alerts: Alert[];
  best_trial_number: number | null;
  pareto_trial_numbers: number[];
  note: string;
};

type Analysis = {
  engine: "optuna" | "fallback";
  sampler: string;
  suggested_params: Record<string, number | string> | null;
  best_trial_number: number | null;
  pareto_trial_numbers: number[];
  evaluated_trials: number;
  fallback_reason: string | null;
  optuna_version: string | null;
};

type StudyAnalysis = Study & { analysis: Analysis };

type StudySummary = {
  id: string;
  name: string;
  engine: "optuna" | "fallback";
  status: "ready" | "completed";
  created_at: string;
  trial_count: number;
  best_trial_number: number | null;
};

type Candidate = {
  rank: number;
  algorithm: string;
  display_name: string;
  params: Record<string, number | string>;
  pipeline: { name: string; executed: boolean }[];
  score: number;
  selected: boolean;
};

type AutomlResult = {
  study_id: string;
  generated_at: string;
  selection_rule: string;
  training_started: boolean;
  candidates: Candidate[];
  note: string;
};

type ActiveItem = {
  key: string;
  rank: number;
  score: number;
  uncertainty: number;
  tags: string[];
  heuristic_label: string;
  label_source: "heuristic";
};

type ActiveResult = {
  study_id: string;
  strategy: "uncertainty" | "coverage";
  generated_at: string;
  model_training: boolean;
  rule: string;
  selected: ActiveItem[];
  note: string;
};

const ENGINE_LABELS = {
  optuna: "Optuna（TPE / NSGA-II）",
  fallback: "确定性回退（网格）",
} as const;
const KIND_LABELS = { numeric: "数值", enum: "枚举", categorical: "分类" } as const;
const DIRECTION_LABELS = { minimize: "最小化", maximize: "最大化" } as const;
const RESOURCE_LABELS = {
  trials: "试验次数",
  seconds: "运行时长（秒）",
  tokens: "Token",
  gpu_seconds: "GPU 秒",
} as const;
const STATUS_LABELS = { ready: "待登记", completed: "已登记" } as const;
const TRIAL_STATUS = { completed: "完成", failed: "失败" } as const;
const SOURCE_LABELS = { injected: "请求读数", experiment_run: "实验运行" } as const;
const HEURISTIC_LABELS: Record<string, string> = {
  high_uncertainty: "高不确定性",
  low_uncertainty: "低不确定性",
  representative: "代表样本",
  low_coverage_gain: "覆盖增益低",
};

type SpaceRow = {
  kind: ParamKind;
  name: string;
  low: string;
  high: string;
  step: string;
  values: string;
};
type ObjectiveRow = {
  name: string;
  metric_name: string;
  unit: string;
  direction: Direction;
};

const NEW_SPACE: SpaceRow = {
  kind: "numeric",
  name: "lr",
  low: "0.1",
  high: "0.5",
  step: "0.1",
  values: "adam, sgd",
};
const NEW_OBJECTIVE: ObjectiveRow = {
  name: "accuracy",
  metric_name: "Accuracy",
  unit: "%",
  direction: "maximize",
};

function numberText(value: number | null | undefined): string {
  return value === null || value === undefined ? "" : String(value);
}

function StudyForm({
  projectId,
  onCreated,
}: {
  projectId: string;
  onCreated: (study: Study) => void;
}) {
  const [name, setName] = useState("超参搜索");
  const [seed, setSeed] = useState("0");
  const [engineChoice, setEngineChoice] = useState<"auto" | "fallback">("auto");
  const [space, setSpace] = useState<SpaceRow[]>([{ ...NEW_SPACE }]);
  const [objectives, setObjectives] = useState<ObjectiveRow[]>([{ ...NEW_OBJECTIVE }]);
  const [maxTrials, setMaxTrials] = useState("2");
  const [maxSeconds, setMaxSeconds] = useState("10");
  const [maxTokens, setMaxTokens] = useState("100");
  const [maxGpu, setMaxGpu] = useState("5");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  function updateSpace(index: number, patch: Partial<SpaceRow>) {
    setSpace((rows) => rows.map((row, at) => (at === index ? { ...row, ...patch } : row)));
  }

  function updateObjective(index: number, patch: Partial<ObjectiveRow>) {
    setObjectives((rows) =>
      rows.map((row, at) => (at === index ? { ...row, ...patch } : row)),
    );
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const payload = {
        name,
        seed: Number(seed) || 0,
        engine: engineChoice,
        space: space.map((row) =>
          row.kind === "numeric"
            ? {
                kind: row.kind,
                name: row.name,
                low: Number(row.low),
                high: Number(row.high),
                step: row.step.trim() ? Number(row.step) : null,
              }
            : {
                kind: row.kind,
                name: row.name,
                values: row.values
                  .split(/[,，]/)
                  .map((value) => value.trim())
                  .filter(Boolean),
              },
        ),
        objectives: objectives.map((row) => ({
          name: row.name,
          metric_name: row.metric_name,
          unit: row.unit,
          direction: row.direction,
        })),
        budget: {
          max_trials: Number(maxTrials) || 1,
          max_seconds: maxSeconds.trim() ? Number(maxSeconds) : null,
          max_tokens: maxTokens.trim() ? Number(maxTokens) : null,
          max_gpu_seconds: maxGpu.trim() ? Number(maxGpu) : null,
        },
      };
      const created = await sendJson<Study>(
        `/projects/${projectId}/lab/search-studies`,
        "POST",
        payload,
      );
      onCreated(created);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="panel" aria-label="新建搜索研究">
      <h3>新建搜索研究</h3>
      <form className="stack" data-testid="lab-study-form" onSubmit={submit}>
        <div className="row">
          <label>
            研究名称
            <input
              required
              maxLength={200}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
          <label>
            随机种子
            <input
              type="number"
              min={0}
              max={2147483647}
              value={seed}
              onChange={(event) => setSeed(event.target.value)}
            />
          </label>
          <label>
            搜索引擎
            <select
              value={engineChoice}
              onChange={(event) => setEngineChoice(event.target.value as "auto" | "fallback")}
            >
              <option value="auto">自动（有 Optuna 时使用）</option>
              <option value="fallback">确定性回退</option>
            </select>
          </label>
        </div>

        <fieldset className="stack">
          <legend>搜索空间（最多 20 个参数）</legend>
          {space.map((row, index) => (
            <div className="row" key={`space-${index}`}>
              <label>
                类型 {index + 1}
                <select
                  value={row.kind}
                  onChange={(event) =>
                    updateSpace(index, { kind: event.target.value as ParamKind })
                  }
                >
                  {Object.entries(KIND_LABELS).map(([value, label]) => (
                    <option key={value} value={value}>{label}</option>
                  ))}
                </select>
              </label>
              <label>
                参数名称 {index + 1}
                <input
                  required
                  maxLength={80}
                  value={row.name}
                  onChange={(event) => updateSpace(index, { name: event.target.value })}
                />
              </label>
              {row.kind === "numeric" ? (
                <>
                  <label>
                    下界 {index + 1}
                    <input
                      required
                      type="number"
                      step="any"
                      value={row.low}
                      onChange={(event) => updateSpace(index, { low: event.target.value })}
                    />
                  </label>
                  <label>
                    上界 {index + 1}
                    <input
                      required
                      type="number"
                      step="any"
                      value={row.high}
                      onChange={(event) => updateSpace(index, { high: event.target.value })}
                    />
                  </label>
                  <label>
                    步长 {index + 1}
                    <input
                      type="number"
                      step="any"
                      value={row.step}
                      onChange={(event) => updateSpace(index, { step: event.target.value })}
                    />
                  </label>
                </>
              ) : (
                <label>
                  候选值 {index + 1}（逗号分隔）
                  <input
                    required
                    value={row.values}
                    onChange={(event) => updateSpace(index, { values: event.target.value })}
                  />
                </label>
              )}
              {space.length > 1 && (
                <button
                  type="button"
                  aria-label={`删除参数 ${index + 1}`}
                  onClick={() => setSpace((rows) => rows.filter((_, at) => at !== index))}
                >
                  删除
                </button>
              )}
            </div>
          ))}
          {space.length < 20 && (
            <div>
              <button type="button" onClick={() => setSpace((rows) => [...rows, { ...NEW_SPACE, name: "" }])}>
                添加参数
              </button>
            </div>
          )}
        </fieldset>

        <fieldset className="stack">
          <legend>目标（最多 4 个，多目标使用 Pareto 前沿）</legend>
          {objectives.map((row, index) => (
            <div className="row" key={`objective-${index}`}>
              <label>
                目标名称 {index + 1}
                <input
                  required
                  maxLength={80}
                  value={row.name}
                  onChange={(event) => updateObjective(index, { name: event.target.value })}
                />
              </label>
              <label>
                指标名称 {index + 1}
                <input
                  required
                  maxLength={80}
                  value={row.metric_name}
                  onChange={(event) =>
                    updateObjective(index, { metric_name: event.target.value })
                  }
                />
              </label>
              <label>
                指标单位 {index + 1}
                <input
                  maxLength={40}
                  value={row.unit}
                  onChange={(event) => updateObjective(index, { unit: event.target.value })}
                />
              </label>
              <label>
                目标方向 {index + 1}
                <select
                  value={row.direction}
                  onChange={(event) =>
                    updateObjective(index, { direction: event.target.value as Direction })
                  }
                >
                  {Object.entries(DIRECTION_LABELS).map(([value, label]) => (
                    <option key={value} value={value}>{label}</option>
                  ))}
                </select>
              </label>
              {objectives.length > 1 && (
                <button
                  type="button"
                  aria-label={`删除目标 ${index + 1}`}
                  onClick={() => setObjectives((rows) => rows.filter((_, at) => at !== index))}
                >
                  删除
                </button>
              )}
            </div>
          ))}
          {objectives.length < 4 && (
            <div>
              <button
                type="button"
                onClick={() =>
                  setObjectives((rows) => [
                    ...rows,
                    { ...NEW_OBJECTIVE, name: "", metric_name: "", unit: "" },
                  ])
                }
              >
                添加目标
              </button>
            </div>
          )}
        </fieldset>

        <fieldset className="stack">
          <legend>预算上限（按已登记试验的真实计量求和）</legend>
          <div className="row">
            <label>
              最大试验次数
              <input
                required
                type="number"
                min={1}
                max={1000}
                value={maxTrials}
                onChange={(event) => setMaxTrials(event.target.value)}
              />
            </label>
            <label>
              最大运行时长（秒，可空）
              <input
                type="number"
                min={0}
                step="any"
                value={maxSeconds}
                onChange={(event) => setMaxSeconds(event.target.value)}
              />
            </label>
            <label>
              最大 Token（可空）
              <input
                type="number"
                min={0}
                value={maxTokens}
                onChange={(event) => setMaxTokens(event.target.value)}
              />
            </label>
            <label>
              最大 GPU 秒（可空）
              <input
                type="number"
                min={0}
                step="any"
                value={maxGpu}
                onChange={(event) => setMaxGpu(event.target.value)}
              />
            </label>
          </div>
        </fieldset>

        {error && <ErrorNotice error={error} />}
        <p className="muted small">
          只登记已经发生的试验读数；系统不会训练模型，也不会估算未提供的耗时或费用。
        </p>
        <div>
          <button type="submit" disabled={saving} data-testid="lab-create-study">
            {saving ? "创建中…" : "创建搜索研究"}
          </button>
        </div>
      </form>
    </section>
  );
}

function ParetoChart({ study }: { study: Study }) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [dark, setDark] = useState(false);
  const objectives = study.objectives;
  useEffect(() => {
    const root = document.documentElement;
    const sync = () => setDark(root.dataset.theme === "dark");
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(root, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);
  const ink = dark ? "#e9e8e1" : "#1b1e1a";
  const muted = dark ? "#9b9d92" : "#64675e";
  const rule = dark ? "#3a3d35" : "#d2d1c8";
  const accent = dark ? "#8cb4d8" : "#235789";
  const completed = study.trials.filter(
    (trial) =>
      trial.status === "completed" &&
      objectives.every((objective) => Number.isFinite(trial.readings[objective.name])),
  );
  const front = new Set(study.pareto_trial_numbers);

  useEffect(() => {
    if (!ref.current || objectives.length < 2 || completed.length === 0) return;
    const chart = echarts.init(ref.current, undefined, { renderer: "svg" });
    const axis = (trial: Trial) => [
      trial.readings[objectives[0].name],
      trial.readings[objectives[1].name],
    ];
    const option: echarts.EChartsOption = {
      backgroundColor: "transparent",
      grid: { left: 56, right: 16, top: 40, bottom: 44 },
      legend: {
        data: ["Pareto 前沿", "其他已完成试验"],
        textStyle: { color: ink },
      },
      tooltip: { trigger: "item" },
      xAxis: {
        type: "value",
        name: objectives[0].name,
        scale: true,
        axisLabel: { color: muted },
        nameTextStyle: { color: muted },
        splitLine: { lineStyle: { color: rule } },
      },
      yAxis: {
        type: "value",
        name: objectives[1].name,
        scale: true,
        axisLabel: { color: muted },
        nameTextStyle: { color: muted },
        splitLine: { lineStyle: { color: rule } },
      },
      series: [
        {
          name: "其他已完成试验",
          type: "scatter",
          symbolSize: 9,
          itemStyle: { color: muted },
          data: completed
            .filter((trial) => !front.has(trial.number))
            .map((trial) => ({ name: `试验 ${trial.number}`, value: axis(trial) })),
        },
        {
          name: "Pareto 前沿",
          type: "scatter",
          symbolSize: 14,
          itemStyle: { color: accent },
          data: completed
            .filter((trial) => front.has(trial.number))
            .map((trial) => ({ name: `试验 ${trial.number}`, value: axis(trial) })),
        },
      ],
    };
    chart.setOption(option);
    const resize = () => chart.resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      chart.dispose();
    };
  }, [study, objectives, completed, front, ink, muted, rule, accent]);

  if (objectives.length < 2) {
    return (
      <p className="muted small" data-testid="lab-pareto-empty">
        单目标研究不绘制 Pareto 图；按目标方向取最优已测试验。
      </p>
    );
  }
  if (completed.length === 0) {
    return (
      <p className="empty" role="status" data-testid="lab-pareto-empty">
        还没有带完整目标读数的已完成试验。
      </p>
    );
  }
  return (
    <div
      ref={ref}
      style={{ width: "100%", height: 320 }}
      role="img"
      aria-label={`Pareto 前沿图：横轴 ${objectives[0].name}，纵轴 ${objectives[1].name}，前沿试验 ${study.pareto_trial_numbers.join("、") || "无"}`}
      data-testid="lab-pareto-chart"
    />
  );
}

function BudgetPanel({ study }: { study: Study }) {
  const limitFor = (resource: "trials" | "seconds" | "tokens" | "gpu_seconds") => {
    if (resource === "trials") return study.budget.max_trials;
    if (resource === "seconds") return study.budget.max_seconds;
    if (resource === "tokens") return study.budget.max_tokens;
    return study.budget.max_gpu_seconds;
  };
  const entries = (["trials", "seconds", "tokens", "gpu_seconds"] as const).map((resource) => ({
    resource,
    used: study.budget.used[resource] ?? 0,
    limit: limitFor(resource),
    ratio: study.budget.ratios[resource],
  }));
  return (
    <section className="stack" aria-label="预算与预警" data-testid="lab-budget">
      <h4>预算与预警</h4>
      <div style={{ overflowX: "auto" }}>
        <table>
          <caption className="muted small">按已登记试验的真实计量求和，缺失字段按 0 计。</caption>
          <thead>
            <tr>
              <th scope="col">资源</th>
              <th scope="col">已用</th>
              <th scope="col">上限</th>
              <th scope="col">使用率</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((entry) => (
              <tr key={entry.resource}>
                <th scope="row">{RESOURCE_LABELS[entry.resource]}</th>
                <td>{entry.used}</td>
                <td>{entry.limit ?? "未设上限"}</td>
                <td>{entry.ratio == null ? "—" : `${(entry.ratio * 100).toFixed(0)}%`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {study.alerts.length === 0 ? (
        <p className="muted small" data-testid="lab-alerts">尚未触发预警阈值。</p>
      ) : (
        <ul className="list" data-testid="lab-alerts" aria-live="polite">
          {study.alerts.map((alert) => (
            <li className="list-item" key={alert.id}>
              <span className={`badge ${alert.severity === "critical" ? "failed" : "queued"}`}>
                {alert.severity === "critical" ? "已达上限" : "预警"}
              </span>
              <span>{alert.message}</span>
              <span className="muted small">
                {RESOURCE_LABELS[alert.resource]}：{alert.measured} / {alert.limit_value}（
                {(alert.ratio * 100).toFixed(0)}%），阈值 {(alert.threshold * 100).toFixed(0)}%
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function TrialTable({ study }: { study: Study }) {
  return (
    <div style={{ overflowX: "auto" }}>
      <table data-testid="lab-trial-table">
        <caption className="muted small">每条记录都来自请求中提供的读数或本项目已登记的实验运行。</caption>
        <thead>
          <tr>
            <th scope="col">编号</th>
            <th scope="col">状态</th>
            <th scope="col">参数</th>
            <th scope="col">目标读数</th>
            <th scope="col">来源</th>
            <th scope="col">运行 <br />时长</th>
            <th scope="col">Token</th>
            <th scope="col">GPU 秒</th>
            <th scope="col">登记时间</th>
          </tr>
        </thead>
        <tbody>
          {study.trials.map((trial) => (
            <tr key={trial.id} data-testid="lab-trial-row">
              <th scope="row">{trial.number}</th>
              <td>{TRIAL_STATUS[trial.status]}{trial.failure_reason ? `：${trial.failure_reason}` : ""}</td>
              <td>{Object.entries(trial.params).map(([key, value]) => `${key}=${value}`).join("，")}</td>
              <td>
                {Object.entries(trial.readings).length
                  ? Object.entries(trial.readings).map(([key, value]) => `${key}=${value}`).join("，")
                  : "—"}
              </td>
              <td>{SOURCE_LABELS[trial.source]}{trial.run_id ? `（${trial.run_id.slice(0, 8)}）` : ""}</td>
              <td>{trial.duration_seconds}</td>
              <td>{trial.tokens}</td>
              <td>{trial.gpu_seconds}</td>
              <td>{formatTime(trial.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function TrialForm({
  projectId,
  study,
  onRecorded,
}: {
  projectId: string;
  study: Study;
  onRecorded: (result: StudyAnalysis) => void;
}) {
  const [params, setParams] = useState<Record<string, string>>({});
  const [readings, setReadings] = useState<Record<string, string>>({});
  const [status, setStatus] = useState<"completed" | "failed">("completed");
  const [failureReason, setFailureReason] = useState("");
  const [seconds, setSeconds] = useState("0");
  const [tokens, setTokens] = useState("0");
  const [gpu, setGpu] = useState("0");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  useEffect(() => {
    const nextParams: Record<string, string> = {};
    for (const spec of study.space) {
      nextParams[spec.name] =
        spec.kind === "numeric" ? numberText(spec.low) : spec.values?.[0] ?? "";
    }
    setParams(nextParams);
    const nextReadings: Record<string, string> = {};
    for (const objective of study.objectives) nextReadings[objective.name] = "";
    setReadings(nextReadings);
  }, [study.id]); // eslint-disable-line react-hooks/exhaustive-deps

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const evaluation = {
        params: Object.fromEntries(
          study.space.map((spec) => [
            spec.name,
            spec.kind === "numeric" ? Number(params[spec.name]) : params[spec.name],
          ]),
        ),
        readings:
          status === "completed"
            ? Object.fromEntries(
                study.objectives.map((objective) => [
                  objective.name,
                  Number(readings[objective.name]),
                ]),
              )
            : {},
        status,
        failure_reason: status === "failed" ? failureReason : "",
        duration_seconds: Number(seconds) || 0,
        tokens: Number(tokens) || 0,
        gpu_seconds: Number(gpu) || 0,
      };
      const result = await sendJson<StudyAnalysis>(
        `/projects/${projectId}/lab/search-studies/${study.id}/trials`,
        "POST",
        { evaluations: [evaluation] },
      );
      onRecorded(result);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="stack" aria-label="登记已测试验" data-testid="lab-trial-form" onSubmit={submit}>
      <h4>登记已测试验</h4>
      <div className="row">
        {study.space.map((spec) =>
          spec.kind === "numeric" ? (
            <label key={spec.name}>
              参数 {spec.name}
              <input
                type="number"
                step="any"
                required
                value={params[spec.name] ?? ""}
                onChange={(event) =>
                  setParams((current) => ({ ...current, [spec.name]: event.target.value }))
                }
              />
            </label>
          ) : (
            <label key={spec.name}>
              参数 {spec.name}
              <select
                value={params[spec.name] ?? ""}
                onChange={(event) =>
                  setParams((current) => ({ ...current, [spec.name]: event.target.value }))
                }
              >
                {(spec.values ?? []).map((value) => (
                  <option key={value} value={value}>{value}</option>
                ))}
              </select>
            </label>
          ),
        )}
        <label>
          试验状态
          <select
            value={status}
            onChange={(event) => setStatus(event.target.value as "completed" | "failed")}
          >
            <option value="completed">完成</option>
            <option value="failed">失败</option>
          </select>
        </label>
      </div>
      {status === "completed" ? (
        <div className="row">
          {study.objectives.map((objective) => (
            <label key={objective.name}>
              目标 {objective.name}{objective.unit ? `（${objective.unit}）` : ""}
              <input
                type="number"
                step="any"
                required
                value={readings[objective.name] ?? ""}
                onChange={(event) =>
                  setReadings((current) => ({ ...current, [objective.name]: event.target.value }))
                }
              />
            </label>
          ))}
        </div>
      ) : (
        <label>
          失败原因
          <input
            maxLength={500}
            value={failureReason}
            onChange={(event) => setFailureReason(event.target.value)}
          />
        </label>
      )}
      <div className="row">
        <label>
          本次运行时长（秒）
          <input type="number" min={0} step="any" value={seconds} onChange={(event) => setSeconds(event.target.value)} />
        </label>
        <label>
          本次 Token
          <input type="number" min={0} value={tokens} onChange={(event) => setTokens(event.target.value)} />
        </label>
        <label>
          本次 GPU 秒
          <input type="number" min={0} step="any" value={gpu} onChange={(event) => setGpu(event.target.value)} />
        </label>
      </div>
      {error && <ErrorNotice error={error} />}
      <div>
        <button type="submit" disabled={saving}>
          {saving ? "登记中…" : "登记已测试验"}
        </button>
      </div>
    </form>
  );
}

function AutomlPanel({ projectId, study, canWrite }: { projectId: string; study: Study; canWrite: boolean }) {
  const [result, setResult] = useState<AutomlResult | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [loading, setLoading] = useState(false);

  async function generate() {
    setLoading(true);
    setError(null);
    try {
      setResult(
        await sendJson<AutomlResult>(
          `/projects/${projectId}/lab/search-studies/${study.id}/automl/candidates`,
          "POST",
          { max_candidates: 5 },
        ),
      );
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="stack" aria-label="AutoML 候选配置" data-testid="lab-automl-candidates">
      <h4>AutoML 候选配置</h4>
      <p className="muted small">按固定优先级生成候选，只组装配置，不训练、不评测，也不生成指标。</p>
      <div>
        <button type="button" onClick={generate} disabled={!canWrite || loading}>
          {loading ? "生成中…" : "生成候选配置"}
        </button>
      </div>
      {error && <ErrorNotice error={error} onRetry={generate} />}
      {result && (
        <div className="stack">
          <p className="muted small" role="status">
            选择规则：{result.selection_rule}。已训练：{result.training_started ? "是" : "否"}。
          </p>
          <div style={{ overflowX: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th scope="col">优先级</th>
                  <th scope="col">算法</th>
                  <th scope="col">参数</th>
                  <th scope="col">流水线</th>
                </tr>
              </thead>
              <tbody>
                {result.candidates.map((candidate) => (
                  <tr key={candidate.algorithm}>
                    <th scope="row">{candidate.rank}</th>
                    <td>{candidate.display_name}（{candidate.algorithm}）</td>
                    <td>{Object.entries(candidate.params).map(([key, value]) => `${key}=${value}`).join("，")}</td>
                    <td>{candidate.pipeline.map((step) => `${step.name}：${step.executed ? "已执行" : "未执行"}`).join("；")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}

function ActiveLearningPanel({ projectId, study, canWrite }: { projectId: string; study: Study; canWrite: boolean }) {
  const [strategy, setStrategy] = useState<"uncertainty" | "coverage">("uncertainty");
  const [rawItems, setRawItems] = useState("a,0.9,x|y\nb,0.2,z\nc,0.5,x");
  const [limit, setLimit] = useState("5");
  const [result, setResult] = useState<ActiveResult | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [loading, setLoading] = useState(false);

  async function generate() {
    setLoading(true);
    setError(null);
    try {
      const items = rawItems
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean)
        .map((line) => {
          const [key, uncertainty, tags] = line.split(",");
          return {
            key: key?.trim() ?? "",
            uncertainty: Number(uncertainty) || 0,
            tags: (tags ?? "")
              .split("|")
              .map((tag) => tag.trim())
              .filter(Boolean),
          };
        });
      setResult(
        await sendJson<ActiveResult>(
          `/projects/${projectId}/lab/search-studies/${study.id}/active-learning/queue`,
          "POST",
          { strategy, items, limit: Number(limit) || 1 },
        ),
      );
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="stack" aria-label="主动学习队列" data-testid="lab-active-queue">
      <h4>主动学习队列</h4>
      <p className="muted small">
        每行一个未标注条目：<code>key,不确定性(0–1),标签1|标签2</code>。只按启发式排序和打标签，不训练模型。
      </p>
      <div className="row">
        <label>
          采样策略
          <select value={strategy} onChange={(event) => setStrategy(event.target.value as "uncertainty" | "coverage")}>
            <option value="uncertainty">不确定性</option>
            <option value="coverage">覆盖度</option>
          </select>
        </label>
        <label>
          选择数量
          <input type="number" min={1} max={50} value={limit} onChange={(event) => setLimit(event.target.value)} />
        </label>
      </div>
      <label>
        未标注条目
        <textarea rows={4} value={rawItems} onChange={(event) => setRawItems(event.target.value)} />
      </label>
      <div>
        <button type="button" onClick={generate} disabled={!canWrite || loading}>
          {loading ? "排序中…" : "生成队列"}
        </button>
      </div>
      {error && <ErrorNotice error={error} onRetry={generate} />}
      {result && (
        <div className="stack">
          <p className="muted small" role="status">
            规则：{result.rule}。模型训练：{result.model_training ? "有" : "无"}。
          </p>
          {result.selected.length === 0 ? (
            <p className="empty">没有可选择的条目。</p>
          ) : (
            <div style={{ overflowX: "auto" }}>
              <table>
                <thead>
                  <tr>
                    <th scope="col">顺序</th>
                    <th scope="col">条目</th>
                    <th scope="col">不确定性</th>
                    <th scope="col">标签覆盖</th>
                    <th scope="col">启发式标签</th>
                  </tr>
                </thead>
                <tbody>
                  {result.selected.map((item) => (
                    <tr key={item.key} data-testid="lab-active-row">
                      <th scope="row">{item.rank}</th>
                      <td>{item.key}</td>
                      <td>{item.uncertainty}</td>
                      <td>{item.tags.join("、") || "—"}</td>
                      <td>
                        {HEURISTIC_LABELS[item.heuristic_label] ?? item.heuristic_label}
                        <span className="muted small">（启发式，非真实类别）</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function StudyDetail({
  projectId,
  studyId,
  canWrite,
  onChanged,
}: {
  projectId: string;
  studyId: string;
  canWrite: boolean;
  onChanged: () => void;
}) {
  const [refresh, setRefresh] = useState(0);
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const detail = useResource(
    () => api<Study>(`/projects/${projectId}/lab/search-studies/${studyId}`),
    `${projectId}:${studyId}:${refresh}`,
  );
  const study = detail.data;

  function changed() {
    setRefresh((value) => value + 1);
    onChanged();
  }

  if (detail.loading && !study) return <Loading />;
  if (detail.error) return <ErrorNotice error={detail.error} onRetry={detail.reload} />;
  if (!study) return null;

  return (
    <section className="panel stack" aria-label="搜索研究详情" data-testid="lab-study-detail">
      <div className="row-between">
        <h3>{study.name}</h3>
        <span className="badge queued" data-testid="lab-engine">
          {ENGINE_LABELS[study.engine]}
        </span>
      </div>
      <p className="muted small">
        状态：{STATUS_LABELS[study.status]} · 种子 {study.seed} · 创建于 {formatTime(study.created_at)}
      </p>
      <div className="grid-2">
        <div className="stack">
          <section aria-label="搜索空间">
            <h4>搜索空间</h4>
            <ul className="list">
              {study.space.map((spec) => (
                <li className="list-item" key={spec.name}>
                  <strong>{spec.name}</strong>
                  <span className="muted small">
                    {KIND_LABELS[spec.kind]}
                    {spec.kind === "numeric"
                      ? `：[${spec.low}, ${spec.high}]${spec.step ? `，步长 ${spec.step}` : ""}`
                      : `：${(spec.values ?? []).join("、")}`}
                  </span>
                </li>
              ))}
            </ul>
          </section>
          <section aria-label="目标">
            <h4>目标</h4>
            <ul className="list">
              {study.objectives.map((objective) => (
                <li className="list-item" key={objective.name}>
                  <strong>{objective.name}</strong>
                  <span className="muted small">
                    {DIRECTION_LABELS[objective.direction]} · 读取指标 {objective.metric_name}
                    {objective.unit ? `（${objective.unit}）` : ""}
                  </span>
                </li>
              ))}
            </ul>
          </section>
          <BudgetPanel study={study} />
        </div>
        <div className="stack">
          <section aria-label="Pareto 前沿">
            <h4>Pareto 前沿</h4>
            <p className="muted small">
              前沿试验：{study.pareto_trial_numbers.join("、") || "无"}；最优试验：
              {study.best_trial_number ?? "无"}。
            </p>
            <ParetoChart study={study} />
          </section>
        </div>
      </div>

      {!canWrite && (
        <p className="notice info" role="status">只读成员可以查看研究，不能新增或登记试验。</p>
      )}
      {canWrite && <TrialForm projectId={projectId} study={study} onRecorded={(result) => { setAnalysis(result.analysis); changed(); }} />}
      {analysis && (
        <div className="notice info" role="status" data-testid="lab-analysis">
          <strong>本轮分析：{ENGINE_LABELS[analysis.engine]}</strong>
          <span>采样器：{analysis.sampler}；已评估 {analysis.evaluated_trials} 条。</span>
          <span>
            建议下一组参数：
            {analysis.suggested_params
              ? ` ${Object.entries(analysis.suggested_params).map(([key, value]) => `${key}=${value}`).join("，")}`
              : " 无（网格已全部登记）"}
          </span>
          {analysis.fallback_reason && <span className="muted small">回退原因：{analysis.fallback_reason}</span>}
        </div>
      )}

      <section aria-label="试验记录">
        <h4>试验记录</h4>
        {study.trials.length === 0 ? (
          <p className="empty" role="status">还没有登记已测试验。</p>
        ) : (
          <TrialTable study={study} />
        )}
      </section>

      <AutomlPanel projectId={projectId} study={study} canWrite={canWrite} />
      <ActiveLearningPanel projectId={projectId} study={study} canWrite={canWrite} />
      <p className="muted small">{study.note}</p>
    </section>
  );
}

export function LabAutoml({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const base = `/projects/${projectId}/lab/search-studies`;
  const [refresh, setRefresh] = useState(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const studies = useResource(
    () => api<{ items: StudySummary[] }>(base),
    `${projectId}:${refresh}`,
  );

  useEffect(() => {
    if (selectedId !== null || !studies.data?.items.length) return;
    setSelectedId(studies.data.items[0].id);
  }, [selectedId, studies.data]);

  return (
    <section className="panel stack" aria-label="AutoML 与超参搜索" data-testid="lab-automl">
      <div className="row-between">
        <h2>AutoML 与超参搜索</h2>
        <span className="muted small">LAB-14 / 15 / 16 / 17</span>
      </div>
      {studies.loading && <Loading />}
      {studies.error && <ErrorNotice error={studies.error} onRetry={studies.reload} />}
      {canWrite && (
        <StudyForm
          projectId={projectId}
          onCreated={(study) => {
            setSelectedId(study.id);
            setRefresh((value) => value + 1);
          }}
        />
      )}
      {studies.data && (
        <nav aria-label="搜索研究列表" data-testid="lab-study-list">
          {studies.data.items.length === 0 ? (
            <p className="empty" role="status">还没有搜索研究。</p>
          ) : (
            <ul className="list">
              {studies.data.items.map((study) => (
                <li key={study.id}>
                  <button
                    type="button"
                    aria-pressed={selectedId === study.id}
                    onClick={() => setSelectedId(study.id)}
                  >
                    {study.name}
                    <span className="muted small">
                      {" "}· {ENGINE_LABELS[study.engine]} · {STATUS_LABELS[study.status]} ·{" "}
                      {study.trial_count} 条试验
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </nav>
      )}
      {selectedId && (
        <StudyDetail
          key={selectedId}
          projectId={projectId}
          studyId={selectedId}
          canWrite={canWrite}
          onChanged={() => setRefresh((value) => value + 1)}
        />
      )}
    </section>
  );
}
