"use client";

import { type FormEvent, useState } from "react";

import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type {
  EvaluationTemplate,
  ExperimentProtocol,
  ExperimentProtocolContent,
  ExperimentProtocolsPage,
  ExperimentProtocolSummary,
  ProtocolAblationSpec,
  ProtocolEvaluation,
  ProtocolMetricSpec,
  ProtocolTemplateId,
  ProtocolUnknownSection,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const TEMPLATE_LABELS: Record<ProtocolTemplateId, string> = {
  accuracy: "准确率",
  macro_f1: "宏平均 F1",
  mse: "均方误差 MSE",
  mae: "平均绝对误差 MAE",
  r2: "决定系数 R²",
};

const TEMPLATE_IDS = Object.keys(TEMPLATE_LABELS) as ProtocolTemplateId[];

const UNKNOWN_OPTIONS: { key: ProtocolUnknownSection; label: string }[] = [
  { key: "objective", label: "研究目标" },
  { key: "hypothesis", label: "研究假设" },
  { key: "independent_variables", label: "自变量" },
  { key: "dependent_variables", label: "因变量" },
  { key: "controls", label: "对照或基线" },
  { key: "dataset", label: "数据集与划分" },
  { key: "metrics", label: "评价指标" },
  { key: "statistical_method", label: "统计方法" },
  { key: "seeds", label: "随机种子" },
  { key: "compute_resources", label: "计算资源" },
  { key: "stopping_conditions", label: "停止条件" },
  { key: "ablation_plan", label: "消融计划" },
];

type Direction = "higher_is_better" | "lower_is_better";

type MetricDraft = { name: string; definition: string; direction: Direction };
type AblationDraft = { name: string; change: string; expected_effect: string };

type Draft = {
  name: string;
  objective: string;
  hypothesis: string;
  independent: string;
  dependent: string;
  controls: string;
  datasetName: string;
  splitProtocol: string;
  splitMethod: "random" | "stratified" | "temporal";
  train: string;
  validation: string;
  test: string;
  futureFree: boolean;
  metrics: MetricDraft[];
  statisticalMethod: string;
  seeds: string;
  computeResources: string;
  stopping: string;
  ablations: AblationDraft[];
  unknowns: ProtocolUnknownSection[];
  templateId: ProtocolTemplateId;
  optimizer: "sgd" | "adam" | "adamw" | "rmsprop";
  epochs: string;
  batchSize: string;
  configSeed: string;
  hyperparameters: string;
};

const BLANK_METRIC: MetricDraft = {
  name: "",
  definition: "",
  direction: "higher_is_better",
};
const BLANK_ABLATION: AblationDraft = { name: "", change: "", expected_effect: "" };

const EMPTY: Draft = {
  name: "",
  objective: "",
  hypothesis: "",
  independent: "",
  dependent: "",
  controls: "",
  datasetName: "",
  splitProtocol: "",
  splitMethod: "random",
  train: "70",
  validation: "15",
  test: "15",
  futureFree: true,
  metrics: [{ ...BLANK_METRIC }],
  statisticalMethod: "",
  seeds: "",
  computeResources: "",
  stopping: "",
  ablations: [{ ...BLANK_ABLATION }],
  unknowns: [],
  templateId: "accuracy",
  optimizer: "adamw",
  epochs: "30",
  batchSize: "32",
  configSeed: "42",
  hyperparameters: "",
};

function lines(value: string): string[] {
  return value
    .split(/\r?\n/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function numberList(value: string): number[] {
  return value
    .split(/[\s,]+/)
    .map((item) => item.trim())
    .filter(Boolean)
    .map(Number);
}

function parseSamples(value: string): number[] | null {
  const numbers = numberList(value);
  return numbers.every((item) => Number.isFinite(item)) ? numbers : null;
}

function parseHyperparameters(value: string) {
  return lines(value).map((line) => {
    const [name = "", minimum = "", maximum = "", step = ""] = line
      .split("|")
      .map((part) => part.trim());
    return {
      name,
      minimum: Number(minimum),
      maximum: Number(maximum),
      ...(step ? { step: Number(step) } : {}),
    };
  });
}

function fromContent(
  content: ExperimentProtocolContent,
  name: string,
): Draft {
  const dataset = content.dataset;
  return {
    name,
    objective: content.objective,
    hypothesis: content.hypothesis,
    independent: content.independent_variables.join("\n"),
    dependent: content.dependent_variables.join("\n"),
    controls: content.controls.join("\n"),
    datasetName: dataset?.name ?? "",
    splitProtocol: dataset?.split_protocol ?? "",
    splitMethod: dataset?.split.method ?? "random",
    train: String(dataset?.split.ratios.train ?? 0),
    validation: String(dataset?.split.ratios.validation ?? 0),
    test: String(dataset?.split.ratios.test ?? 0),
    futureFree: dataset?.split.future_free ?? true,
    metrics: content.metrics?.length
      ? content.metrics.map((metric) => ({ ...metric }))
      : [{ ...BLANK_METRIC }],
    statisticalMethod: content.statistical_method,
    seeds: content.seeds.join(", "),
    computeResources: content.compute_resources,
    stopping: content.stopping_conditions.join("\n"),
    ablations: content.ablation_plan?.length
      ? content.ablation_plan.map((item) => ({ ...item }))
      : [{ ...BLANK_ABLATION }],
    unknowns: [...(content.unknowns ?? [])],
    templateId: content.evaluation_template_id,
    optimizer: content.config.optimizer,
    epochs: String(content.config.epochs),
    batchSize: String(content.config.batch_size),
    configSeed: String(content.config.seed),
    hyperparameters: (content.config.hyperparameters ?? [])
      .map((item) =>
        [item.name, item.minimum, item.maximum, item.step ?? ""].join(" | "),
      )
      .join("\n"),
  };
}

function toContent(draft: Draft): ExperimentProtocolContent {
  const metrics: ProtocolMetricSpec[] = draft.metrics
    .filter((metric) => metric.name || metric.definition)
    .map((metric) => ({
      name: metric.name,
      definition: metric.definition,
      direction: metric.direction,
    }));
  const ablations: ProtocolAblationSpec[] = draft.ablations
    .filter((item) => item.name || item.change || item.expected_effect)
    .map((item) => ({
      name: item.name,
      change: item.change,
      expected_effect: item.expected_effect,
    }));
  return {
    objective: draft.objective,
    hypothesis: draft.hypothesis,
    independent_variables: lines(draft.independent),
    dependent_variables: lines(draft.dependent),
    controls: lines(draft.controls),
    dataset: {
      name: draft.datasetName,
      split_protocol: draft.splitProtocol,
      split: {
        method: draft.splitMethod,
        future_free: draft.futureFree,
        ratios: {
          train: Number(draft.train) || 0,
          validation: Number(draft.validation) || 0,
          test: Number(draft.test) || 0,
        },
      },
    },
    metrics,
    statistical_method: draft.statisticalMethod,
    seeds: numberList(draft.seeds),
    compute_resources: draft.computeResources,
    stopping_conditions: lines(draft.stopping),
    ablation_plan: ablations,
    unknowns: draft.unknowns,
    evaluation_template_id: draft.templateId,
    config: {
      optimizer: draft.optimizer,
      epochs: Number(draft.epochs) || 0,
      batch_size: Number(draft.batchSize) || 0,
      seed: Number(draft.configSeed) || 0,
      hyperparameters: parseHyperparameters(draft.hyperparameters),
    },
  };
}

function showNumber(value: number | null): string {
  if (value === null || !Number.isFinite(value)) {
    return "无定义";
  }
  return String(Number(value.toPrecision(12)));
}

function Field({
  label,
  testId,
  value,
  onChange,
  disabled,
  multiline = false,
  rows = 3,
  maxLength,
}: {
  label: string;
  testId: string;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
  multiline?: boolean;
  rows?: number;
  maxLength?: number;
}) {
  return (
    <label>
      {label}
      {multiline ? (
        <textarea
          data-testid={testId}
          value={value}
          rows={rows}
          maxLength={maxLength}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
        />
      ) : (
        <input
          data-testid={testId}
          value={value}
          maxLength={maxLength}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </label>
  );
}

export function ExperimentProtocols({
  projectId,
  canWrite,
}: {
  projectId: string;
  canWrite: boolean;
}) {
  const base = `/projects/${projectId}/experiment-protocols`;
  const protocols = useResource(
    () => api<ExperimentProtocolsPage>(base),
    `protocols:${projectId}`,
  );
  const templates = useResource(
    () => api<EvaluationTemplate[]>(`${base}/evaluation-templates`),
    `protocol-templates:${projectId}`,
  );
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ExperimentProtocol | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [evalTemplate, setEvalTemplate] = useState<ProtocolTemplateId>("accuracy");
  const [evalTrue, setEvalTrue] = useState("");
  const [evalPred, setEvalPred] = useState("");
  const [evalResult, setEvalResult] = useState<ProtocolEvaluation | null>(null);
  const [evalError, setEvalError] = useState<string | null>(null);
  const [evalBusy, setEvalBusy] = useState(false);

  const set = <K extends keyof Draft>(key: K, value: Draft[K]) =>
    setDraft((current) => ({ ...current, [key]: value }));

  async function choose(summary: ExperimentProtocolSummary) {
    setError(null);
    setSelectedId(summary.id);
    try {
      const loaded = await api<ExperimentProtocol>(`${base}/${summary.id}`);
      setDetail(loaded);
      const latest = loaded.versions[0];
      if (latest) {
        setDraft(fromContent(latest.content, loaded.name));
      }
    } catch (failure) {
      setError(failure as ApiFailure);
    }
  }

  function reset() {
    setSelectedId(null);
    setDetail(null);
    setDraft(EMPTY);
    setError(null);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const content = toContent(draft);
      const saved =
        selectedId && detail
          ? await sendJson<ExperimentProtocol>(`${base}/${selectedId}/versions`, "POST", {
              expected_version: detail.latest_version,
              content,
            })
          : await sendJson<ExperimentProtocol>(base, "POST", {
              name: draft.name,
              content,
            });
      setSelectedId(saved.id);
      setDetail(saved);
      const latest = saved.versions[0];
      if (latest) {
        setDraft(fromContent(latest.content, saved.name));
      }
      await protocols.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function evaluate(event: FormEvent) {
    event.preventDefault();
    const yTrue = parseSamples(evalTrue);
    const yPred = parseSamples(evalPred);
    if (yTrue === null || yPred === null) {
      setEvalError("请输入用逗号或空格分隔的有限数值。");
      setEvalResult(null);
      return;
    }
    setEvalBusy(true);
    setEvalError(null);
    try {
      setEvalResult(
        await sendJson<ProtocolEvaluation>(`${base}/evaluate`, "POST", {
          template_id: evalTemplate,
          y_true: yTrue,
          y_pred: yPred,
        }),
      );
    } catch (failure) {
      setEvalError((failure as ApiFailure).message);
      setEvalResult(null);
    } finally {
      setEvalBusy(false);
    }
  }

  const items = protocols.data?.items ?? [];

  return (
    <section className="panel stack" aria-label="实验协议" data-testid="protocol-panel">
      <div className="row-between">
        <h2>实验协议</h2>
        {canWrite && (
          <button type="button" onClick={reset} data-testid="protocol-new">
            新建协议
          </button>
        )}
      </div>
      <p className="muted small">
        结构化记录目标、变量、对照、划分、指标、统计方法、种子、资源、停止条件和消融。保存后不可修改，编辑会创建新版本。
      </p>

      {protocols.loading && <Loading />}
      {protocols.error && (
        <ErrorNotice error={protocols.error} onRetry={() => void protocols.reload()} />
      )}
      {protocols.data && items.length === 0 && (
        <div className="empty" data-testid="protocol-empty">
          还没有实验协议。{canWrite ? "填写下方表单创建第一版。" : "成员尚未创建协议。"}
        </div>
      )}
      {items.length > 0 && (
        <div className="stack" data-testid="protocol-list">
          <h3>已有协议</h3>
          <ul>
            {items.map((item) => (
              <li key={item.id} className="list-item">
                <div className="row-between">
                  <button
                    type="button"
                    onClick={() => void choose(item)}
                    aria-pressed={selectedId === item.id}
                  >
                    {item.name}
                  </button>
                  <span className="muted small">
                    第 {item.latest_version} 版 · {formatTime(item.created_at)}
                  </span>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}

      {detail && (
        <section aria-label="版本历史" className="stack">
          <h3>版本历史</h3>
          <ul data-testid="protocol-versions">
            {detail.versions.map((version) => (
              <li key={version.id} data-testid="protocol-version">
                <strong>第 {version.version_no} 版</strong>
                <span className="muted small">
                  {" "}
                  · {TEMPLATE_LABELS[version.content.evaluation_template_id]} ·{" "}
                  {formatTime(version.created_at)}
                </span>
                <p className="muted small">
                  假设：{version.content.hypothesis || "（显式未知）"}
                </p>
              </li>
            ))}
          </ul>
          {detail.versions_truncated && (
            <p className="muted small">只显示最近 50 个版本。</p>
          )}
        </section>
      )}

      {error && <ErrorNotice error={error} />}

      {canWrite ? (
        <form className="stack" onSubmit={(event) => void save(event)} data-testid="protocol-form">
          <h3>{selectedId ? "保存为新版本" : "创建第一版"}</h3>
          <Field
            label="协议名称"
            testId="protocol-name"
            value={draft.name}
            onChange={(value) => set("name", value)}
            disabled={busy || selectedId !== null}
            maxLength={200}
          />
          <Field
            label="研究目标"
            testId="protocol-objective"
            value={draft.objective}
            onChange={(value) => set("objective", value)}
            disabled={busy}
            multiline
            maxLength={2000}
          />
          <Field
            label="研究假设"
            testId="protocol-hypothesis"
            value={draft.hypothesis}
            onChange={(value) => set("hypothesis", value)}
            disabled={busy}
            multiline
            maxLength={2000}
          />
          <Field
            label="自变量（每行一个）"
            testId="protocol-independent"
            value={draft.independent}
            onChange={(value) => set("independent", value)}
            disabled={busy}
            multiline
          />
          <Field
            label="因变量（每行一个）"
            testId="protocol-dependent"
            value={draft.dependent}
            onChange={(value) => set("dependent", value)}
            disabled={busy}
            multiline
          />
          <Field
            label="对照或基线（每行一个）"
            testId="protocol-controls"
            value={draft.controls}
            onChange={(value) => set("controls", value)}
            disabled={busy}
            multiline
          />
          <Field
            label="数据集名称"
            testId="protocol-dataset-name"
            value={draft.datasetName}
            onChange={(value) => set("datasetName", value)}
            disabled={busy}
            maxLength={300}
          />
          <Field
            label="数据划分说明"
            testId="protocol-split-protocol"
            value={draft.splitProtocol}
            onChange={(value) => set("splitProtocol", value)}
            disabled={busy}
            multiline
            maxLength={2000}
          />
          <div className="row">
            <label>
              划分方法
              <select
                data-testid="protocol-split-method"
                value={draft.splitMethod}
                disabled={busy}
                onChange={(event) =>
                  set(
                    "splitMethod",
                    event.target.value as Draft["splitMethod"],
                  )
                }
              >
                <option value="random">随机划分</option>
                <option value="stratified">分层划分</option>
                <option value="temporal">时间划分</option>
              </select>
            </label>
            <label>
              训练比例
              <input
                type="number"
                min="0"
                max="100"
                step="any"
                data-testid="protocol-train"
                value={draft.train}
                disabled={busy}
                onChange={(event) => set("train", event.target.value)}
              />
            </label>
            <label>
              验证比例
              <input
                type="number"
                min="0"
                max="100"
                step="any"
                data-testid="protocol-validation"
                value={draft.validation}
                disabled={busy}
                onChange={(event) => set("validation", event.target.value)}
              />
            </label>
            <label>
              测试比例
              <input
                type="number"
                min="0"
                max="100"
                step="any"
                data-testid="protocol-test"
                value={draft.test}
                disabled={busy}
                onChange={(event) => set("test", event.target.value)}
              />
            </label>
          </div>
          <label>
            <input
              type="checkbox"
              data-testid="protocol-future-free"
              checked={draft.futureFree}
              disabled={busy}
              onChange={(event) => set("futureFree", event.target.checked)}
            />
            数据划分不使用未来信息
          </label>

          <div className="stack" data-testid="protocol-metrics">
            <h4>评价指标（定义固定，按名称区分方向）</h4>
            {draft.metrics.map((metric, index) => (
              <div className="row" key={index}>
                <label>
                  指标名称 {index + 1}
                  <input
                    data-testid={`protocol-metric-name-${index}`}
                    value={metric.name}
                    maxLength={80}
                    disabled={busy}
                    onChange={(event) => {
                      const next = [...draft.metrics];
                      next[index] = { ...next[index], name: event.target.value };
                      set("metrics", next);
                    }}
                  />
                </label>
                <label>
                  指标定义 {index + 1}
                  <input
                    data-testid={`protocol-metric-definition-${index}`}
                    value={metric.definition}
                    maxLength={1000}
                    disabled={busy}
                    onChange={(event) => {
                      const next = [...draft.metrics];
                      next[index] = { ...next[index], definition: event.target.value };
                      set("metrics", next);
                    }}
                  />
                </label>
                <label>
                  指标方向 {index + 1}
                  <select
                    data-testid={`protocol-metric-direction-${index}`}
                    value={metric.direction}
                    disabled={busy}
                    onChange={(event) => {
                      const next = [...draft.metrics];
                      next[index] = {
                        ...next[index],
                        direction: event.target.value as Direction,
                      };
                      set("metrics", next);
                    }}
                  >
                    <option value="higher_is_better">越高越好</option>
                    <option value="lower_is_better">越低越好</option>
                  </select>
                </label>
                <button
                  type="button"
                  disabled={busy || draft.metrics.length === 1}
                  onClick={() =>
                    set(
                      "metrics",
                      draft.metrics.filter((_, position) => position !== index),
                    )
                  }
                >
                  删除指标 {index + 1}
                </button>
              </div>
            ))}
            <button
              type="button"
              data-testid="protocol-add-metric"
              disabled={busy}
              onClick={() => set("metrics", [...draft.metrics, { ...BLANK_METRIC }])}
            >
              添加指标
            </button>
          </div>

          <Field
            label="统计方法"
            testId="protocol-statistical-method"
            value={draft.statisticalMethod}
            onChange={(value) => set("statisticalMethod", value)}
            disabled={busy}
            multiline
            maxLength={1000}
          />
          <Field
            label="随机种子（逗号分隔的整数）"
            testId="protocol-seeds"
            value={draft.seeds}
            onChange={(value) => set("seeds", value)}
            disabled={busy}
          />
          <Field
            label="计算资源"
            testId="protocol-compute"
            value={draft.computeResources}
            onChange={(value) => set("computeResources", value)}
            disabled={busy}
            multiline
            maxLength={1000}
          />
          <Field
            label="停止条件（每行一个）"
            testId="protocol-stopping"
            value={draft.stopping}
            onChange={(value) => set("stopping", value)}
            disabled={busy}
            multiline
          />

          <div className="stack" data-testid="protocol-ablations">
            <h4>消融计划</h4>
            {draft.ablations.map((ablation, index) => (
              <div className="row" key={index}>
                <label>
                  消融名称 {index + 1}
                  <input
                    data-testid={`protocol-ablation-name-${index}`}
                    value={ablation.name}
                    maxLength={120}
                    disabled={busy}
                    onChange={(event) => {
                      const next = [...draft.ablations];
                      next[index] = { ...next[index], name: event.target.value };
                      set("ablations", next);
                    }}
                  />
                </label>
                <label>
                  消融变更 {index + 1}
                  <input
                    data-testid={`protocol-ablation-change-${index}`}
                    value={ablation.change}
                    maxLength={1000}
                    disabled={busy}
                    onChange={(event) => {
                      const next = [...draft.ablations];
                      next[index] = { ...next[index], change: event.target.value };
                      set("ablations", next);
                    }}
                  />
                </label>
                <label>
                  预期影响 {index + 1}
                  <input
                    data-testid={`protocol-ablation-effect-${index}`}
                    value={ablation.expected_effect}
                    maxLength={1000}
                    disabled={busy}
                    onChange={(event) => {
                      const next = [...draft.ablations];
                      next[index] = {
                        ...next[index],
                        expected_effect: event.target.value,
                      };
                      set("ablations", next);
                    }}
                  />
                </label>
              </div>
            ))}
            <button
              type="button"
              data-testid="protocol-add-ablation"
              disabled={busy}
              onClick={() => set("ablations", [...draft.ablations, { ...BLANK_ABLATION }])}
            >
              添加消融
            </button>
          </div>

          <fieldset className="stack">
            <legend>显式未知（这些小节暂未确定）</legend>
            <div className="row">
              {UNKNOWN_OPTIONS.map((option) => (
                <label key={option.key} className="small">
                  <input
                    type="checkbox"
                    data-testid={`protocol-unknown-${option.key}`}
                    checked={draft.unknowns.includes(option.key)}
                    disabled={busy}
                    onChange={(event) =>
                      set(
                        "unknowns",
                        event.target.checked
                          ? [...draft.unknowns, option.key]
                          : draft.unknowns.filter((item) => item !== option.key),
                      )
                    }
                  />
                  {option.label}未知
                </label>
              ))}
            </div>
          </fieldset>

          <fieldset className="stack">
            <legend>训练配置</legend>
            <div className="row">
              <label>
                优化器
                <select
                  data-testid="protocol-optimizer"
                  value={draft.optimizer}
                  disabled={busy}
                  onChange={(event) =>
                    set("optimizer", event.target.value as Draft["optimizer"])
                  }
                >
                  <option value="sgd">SGD</option>
                  <option value="adam">Adam</option>
                  <option value="adamw">AdamW</option>
                  <option value="rmsprop">RMSprop</option>
                </select>
              </label>
              <label>
                训练轮数
                <input
                  type="number"
                  min="1"
                  max="100000"
                  data-testid="protocol-epochs"
                  value={draft.epochs}
                  disabled={busy}
                  onChange={(event) => set("epochs", event.target.value)}
                />
              </label>
              <label>
                批大小
                <input
                  type="number"
                  min="1"
                  max="1000000"
                  data-testid="protocol-batch"
                  value={draft.batchSize}
                  disabled={busy}
                  onChange={(event) => set("batchSize", event.target.value)}
                />
              </label>
              <label>
                训练种子
                <input
                  type="number"
                  min="0"
                  max="2147483647"
                  data-testid="protocol-config-seed"
                  value={draft.configSeed}
                  disabled={busy}
                  onChange={(event) => set("configSeed", event.target.value)}
                />
              </label>
            </div>
            <label>
              超参数范围（每行：名称 | 最小值 | 最大值 | 步长可选）
              <textarea
                data-testid="protocol-hyperparameters"
                rows={3}
                value={draft.hyperparameters}
                disabled={busy}
                onChange={(event) => set("hyperparameters", event.target.value)}
              />
            </label>
          </fieldset>

          <label>
            评价模板（固定定义）
            <select
              data-testid="protocol-template"
              value={draft.templateId}
              disabled={busy}
              onChange={(event) =>
                set("templateId", event.target.value as ProtocolTemplateId)
              }
            >
              {TEMPLATE_IDS.map((id) => (
                <option key={id} value={id}>
                  {TEMPLATE_LABELS[id]}
                </option>
              ))}
            </select>
          </label>

          <button className="primary" type="submit" data-testid="protocol-save" disabled={busy}>
            {busy ? "正在保存…" : selectedId ? "保存为新版本" : "保存为第一版"}
          </button>
        </form>
      ) : (
        <p className="muted" data-testid="protocol-readonly">
          只读：你的角色或项目状态不允许写入实验协议。
        </p>
      )}

      <section className="stack" aria-label="样例模板自检" data-testid="protocol-eval">
        <h3>样例模板自检</h3>
        <p className="muted small">
          只对下面两组有限数值数组运行固定公式。这是模板自检，不是实验运行，结果不会保存；真实实验仍用「实验运行记录」。
        </p>
        <form className="stack" onSubmit={(event) => void evaluate(event)}>
          <label>
            评价模板
            <select
              data-testid="protocol-eval-template"
              value={evalTemplate}
              onChange={(event) =>
                setEvalTemplate(event.target.value as ProtocolTemplateId)
              }
            >
              {TEMPLATE_IDS.map((id) => (
                <option key={id} value={id}>
                  {TEMPLATE_LABELS[id]}
                </option>
              ))}
            </select>
          </label>
          <label>
            真实标签（逗号或空格分隔，最多 1000 个）
            <textarea
              data-testid="protocol-eval-true"
              rows={2}
              value={evalTrue}
              onChange={(event) => setEvalTrue(event.target.value)}
            />
          </label>
          <label>
            预测值（与真实标签等长）
            <textarea
              data-testid="protocol-eval-pred"
              rows={2}
              value={evalPred}
              onChange={(event) => setEvalPred(event.target.value)}
            />
          </label>
          <button type="submit" data-testid="protocol-eval-run" disabled={evalBusy}>
            {evalBusy ? "正在计算…" : "运行模板检查"}
          </button>
        </form>
        {evalError && (
          <div className="notice error" role="alert" data-testid="protocol-eval-error">
            {evalError}
          </div>
        )}
        {evalResult && (
          <div className="notice info stack" data-testid="protocol-eval-result">
            <strong>
              {evalResult.template_id} · 模板版本 {evalResult.template_version}
            </strong>
            <p className="muted small">{evalResult.definition}</p>
            <ul>
              {evalResult.metrics.map((metric) => (
                <li key={metric.name}>
                  {metric.label}：{showNumber(metric.value)} {metric.unit}
                </li>
              ))}
            </ul>
            {evalResult.note && <p className="muted small">{evalResult.note}</p>}
            <p className="muted small">
              这是模板自检，不是实验运行；结果未保存（persisted={String(evalResult.persisted)}）。
            </p>
          </div>
        )}
      </section>

      {templates.data && templates.data.length > 0 && (
        <details>
          <summary>固定指标定义</summary>
          <ul>
            {templates.data.map((template) => (
              <li key={template.id}>
                <strong>
                  {template.label}（{template.id}，模板版本 {template.version}）
                </strong>
                <p className="muted small">{template.definition}</p>
              </li>
            ))}
          </ul>
        </details>
      )}
      {templates.error && (
        <ErrorNotice error={templates.error} onRetry={() => void templates.reload()} />
      )}
    </section>
  );
}
