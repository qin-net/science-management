"use client";

import {
  Background,
  Controls,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import { useEffect, useMemo, useState } from "react";

import { EvidenceList } from "@/components/AskPanel";
import { ErrorNotice } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { Evidence, MethodAnimation, MethodDiagram, MethodStep } from "@/lib/types";
import styles from "./MethodAnimationPanel.module.css";

const TEMPLATE_OPTIONS = [
  { id: "", label: "自动选择（由模型判断）" },
  { id: "transformer_stack", label: "Transformer 块堆叠" },
  { id: "cnn_chain", label: "CNN 层链" },
  { id: "training_loop", label: "训练循环" },
  { id: "sorting_algorithm", label: "排序算法" },
] as const;

function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReduced(query.matches);
    update();
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  }, []);
  return reduced;
}

function MethodFlow({
  diagram,
  step,
  reduced,
}: {
  diagram: MethodDiagram;
  step: MethodStep | null;
  reduced: boolean;
}) {
  const nodes = useMemo<Node[]>(
    () =>
      diagram.nodes.map((node) => {
        const active = step?.active_nodes.includes(node.id) ?? false;
        return {
          id: node.id,
          position: { x: node.x, y: node.y },
          sourcePosition: Position.Right,
          targetPosition: Position.Left,
          draggable: false,
          selectable: false,
          connectable: false,
          className: `${styles.node} ${styles[`node_${node.kind}`] ?? ""} ${
            active ? styles.active : ""
          }`,
          style: { width: node.width, height: node.height },
          ariaLabel: `${node.label}，${node.detail}`,
          data: {
            label: (
              <div className={styles.nodeBody}>
                <strong>{node.label}</strong>
                {node.detail && <span>{node.detail}</span>}
              </div>
            ),
          },
        };
      }),
    [diagram, step],
  );
  const edges = useMemo<Edge[]>(
    () =>
      diagram.edges.map((edge) => {
        const active = step?.active_edges.includes(edge.id) ?? false;
        return {
          id: edge.id,
          source: edge.source,
          target: edge.target,
          type: "smoothstep",
          label: edge.label ?? undefined,
          animated: !reduced && active,
          selectable: false,
          ariaLabel: edge.label ?? undefined,
          className: active ? styles.activeEdge : undefined,
          style: { stroke: active ? "#62c9cf" : undefined, strokeWidth: active ? 2.4 : 1.4 },
          markerEnd: { type: MarkerType.ArrowClosed },
        };
      }),
    [diagram, step, reduced],
  );

  return (
    <div className={styles.flow} data-testid="method-flow">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable={false}
        deleteKeyCode={null}
        zoomOnScroll={false}
        minZoom={0.15}
        maxZoom={1.6}
        fitView
        fitViewOptions={{ padding: 0.15, maxZoom: 1 }}
        ariaLabelConfig={{
          "node.a11yDescription.default": "方法结构节点，按方向键移动视图。",
          "controls.zoomIn.ariaLabel": "放大方法结构图",
          "controls.zoomOut.ariaLabel": "缩小方法结构图",
          "controls.fitView.ariaLabel": "适配方法结构图",
        }}
      >
        <Background color="#2b3d4e" gap={18} />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}

function SortingBars({
  bars,
  step,
}: {
  bars: { count: number; order: "ascending" | "descending" };
  step: MethodStep | null;
}) {
  const width = Math.max(360, bars.count * 18);
  const height = 190;
  const highlighted = new Set(step?.highlight ?? []);
  const values = Array.from(
    { length: bars.count },
    (_, index) => ((index * 37) % bars.count) + 1,
  );
  const ordered = bars.order === "ascending"
    ? values
    : values.map((value) => bars.count + 1 - value);
  const slot = width / bars.count;
  return (
    <div className={styles.barsWrap} data-testid="method-svg">
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="排序算法阶段示意">
        <title>排序算法阶段示意数组</title>
        {ordered.map((value, index) => {
          const barHeight = (value / bars.count) * (height - 34);
          return (
            <rect
              key={index}
              x={index * slot + 2}
              y={height - 20 - barHeight}
              width={Math.max(2, slot - 4)}
              height={barHeight}
              rx={3}
              className={highlighted.has(index) ? styles.barActive : styles.bar}
            />
          );
        })}
      </svg>
      <p className="muted small" data-testid="method-svg-note">
        示意数组，仅用于演示算法步骤；不代表论文的实际数据。
      </p>
    </div>
  );
}

function StepControls({
  steps,
  step,
  playing,
  reduced,
  setStep,
  setPlaying,
}: {
  steps: MethodStep[];
  step: number;
  playing: boolean;
  reduced: boolean;
  setStep: (update: (current: number) => number) => void;
  setPlaying: (value: boolean) => void;
}) {
  const empty = steps.length === 0;
  return (
    <div className={styles.controls} role="group" aria-label="步骤播放控制">
      <button
        data-testid="method-prev"
        aria-label="上一步"
        disabled={empty || step === 0}
        onClick={() => setStep((current) => Math.max(0, current - 1))}
      >
        上一步
      </button>
      {playing ? (
        <button data-testid="method-pause" aria-label="暂停" onClick={() => setPlaying(false)}>
          暂停
        </button>
      ) : (
        <button
          data-testid="method-play"
          aria-label="播放"
          disabled={empty || reduced}
          title={reduced ? "系统已要求减少动态效果，可手动切换步骤" : undefined}
          onClick={() => {
            if (step >= steps.length - 1) setStep(() => 0);
            setPlaying(true);
          }}
        >
          播放
        </button>
      )}
      <button
        data-testid="method-next"
        aria-label="下一步"
        disabled={empty || step >= steps.length - 1}
        onClick={() => setStep((current) => Math.min(steps.length - 1, current + 1))}
      >
        下一步
      </button>
      <button
        data-testid="method-reset"
        aria-label="重置步骤"
        disabled={empty || (step === 0 && !playing)}
        onClick={() => {
          setPlaying(false);
          setStep(() => 0);
        }}
      >
        重置
      </button>
      {reduced && (
        <span className="muted small" data-testid="method-reduced-motion">
          已按系统设置减少动态效果，自动播放已关闭。
        </span>
      )}
    </div>
  );
}

function MethodResult({
  result,
  projectId,
  onLocate,
}: {
  result: MethodAnimation;
  projectId: string;
  onLocate?: (evidence: Evidence) => boolean;
}) {
  const reduced = useReducedMotion();
  const [step, setStep] = useState(0);
  const [playing, setPlaying] = useState(false);
  const steps = result.steps;
  const current = steps[step] ?? null;

  useEffect(() => {
    if (playing && steps.length > 0 && step >= steps.length - 1) setPlaying(false);
  }, [playing, step, steps.length]);

  useEffect(() => {
    if (!playing || reduced || steps.length === 0) return;
    const timer = window.setInterval(
      () => setStep((value) => Math.min(value + 1, steps.length - 1)),
      1500,
    );
    return () => window.clearInterval(timer);
  }, [playing, reduced, steps.length]);

  return (
    <div className="stack" data-testid="method-animation-result">
      {result.template && (
        <div className="stack">
          <h3 style={{ margin: 0 }} data-testid="method-template-title">
            {result.template.title}
          </h3>
          <span className="muted small">{result.template.description}</span>
        </div>
      )}

      {result.status === "unsupported" && (
        <div className="notice warn" data-testid="method-animation-unsupported">
          <strong>这篇论文的方法不在标准模板范围内，未绘制图形。</strong>
          {result.reason && <p style={{ margin: 0 }}>{result.reason}</p>}
          <div className="stack" data-testid="method-animation-hints">
            <span className="muted small">可尝试的标准模板：</span>
            <ul className="list">
              {result.hints.map((hint) => (
                <li className="list-item" key={hint.id} data-testid="method-hint">
                  <strong>{hint.title}</strong>
                  <span className="muted small">{hint.description}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}

      {result.status === "empty" && (
        <div className="notice info" data-testid="method-animation-empty">
          <strong>没有足够的逐字证据，未绘制图形。</strong>
          {result.reason && <p style={{ margin: 0 }}>{result.reason}</p>}
          {result.missing_fields.length > 0 && (
            <span className="muted small" data-testid="method-missing-fields">
              缺少字段：{result.missing_fields.join("、")}
            </span>
          )}
        </div>
      )}

      {result.status === "ok" && result.diagram && (
        <>
          {result.diagram.kind === "flow" && result.diagram.nodes.length > 0 && (
            <MethodFlow diagram={result.diagram} step={current} reduced={reduced} />
          )}
          {result.diagram.kind === "svg_bars" && result.diagram.bars && (
            <SortingBars bars={result.diagram.bars} step={current} />
          )}
          <StepControls
            steps={steps}
            step={step}
            playing={playing}
            reduced={reduced}
            setStep={setStep}
            setPlaying={setPlaying}
          />
          <div
            className={styles.stepText}
            aria-live="polite"
            data-testid="method-step-text"
          >
            <strong data-testid="method-step-label">
              {current
                ? `${step + 1} / ${steps.length} · ${current.title}`
                : "此模板没有步骤"}
            </strong>
            {current && (
              <p data-testid="method-step-detail" style={{ margin: 0 }}>
                {current.detail}
              </p>
            )}
          </div>
        </>
      )}

      {result.fields.length > 0 && (
        <div className="stack" data-testid="method-fields">
          <h3 style={{ margin: 0 }}>配置与证据</h3>
          {result.fields.map((entry) => (
            <div className="list-item" key={entry.key} data-testid="method-field">
              <div className="row-between">
                <strong>{entry.label}</strong>
                <span className="mono small" data-testid="method-field-value">
                  {entry.value}
                </span>
              </div>
              <EvidenceList
                evidence={entry.evidence}
                projectId={projectId}
                onLocate={onLocate}
              />
            </div>
          ))}
        </div>
      )}

      {(result.dropped_fields > 0 || result.dropped_citations > 0 || result.dropped_quotes > 0) && (
        <span className="muted small" data-testid="method-dropped">
          模型给出的 {result.dropped_fields} 个字段无法在原文中逐字核对，已舍弃
          {result.dropped_citations > 0 && `（无效块号 ${result.dropped_citations} 个）`}
          {result.dropped_quotes > 0 && `（非原文引用 ${result.dropped_quotes} 个）`}。
        </span>
      )}

      <span className="muted small">
        模型：{result.model}
        {result.usage.input_tokens !== null &&
          ` · 输入 ${result.usage.input_tokens} token`}
        {result.usage.output_tokens !== null &&
          ` · 输出 ${result.usage.output_tokens} token`}
        {result.cached && " · 来自缓存"}
      </span>
    </div>
  );
}

/** Config-only method animation for one parsed PDF version (specs/read-method-animation). */
export function MethodAnimationPanel({
  projectId,
  paperId,
  versionId,
  canGenerate,
  parsed,
  onLocate,
}: {
  projectId: string;
  paperId: string;
  versionId: string;
  canGenerate: boolean;
  parsed: boolean | null;
  onLocate?: (evidence: Evidence) => boolean;
}) {
  const [language, setLanguage] = useState<"zh" | "en">("zh");
  const [preferred, setPreferred] = useState("");
  const [result, setResult] = useState<MethodAnimation | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [notGenerated, setNotGenerated] = useState(false);
  const [reload, setReload] = useState(0);
  const [lastAction, setLastAction] = useState<"get" | "post">("get");

  const base = `/projects/${projectId}/papers/${paperId}/versions/${versionId}/method-animation`;

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    setNotGenerated(false);
    setResult(null);
    const query = new URLSearchParams({ language });
    if (preferred) query.set("template", preferred);
    api<MethodAnimation>(`${base}?${query.toString()}`)
      .then((data) => {
        if (cancelled) return;
        if (data.version_id === versionId) {
          setResult(data);
        } else {
          setNotGenerated(true);
        }
      })
      .catch((failure: unknown) => {
        if (cancelled) return;
        const apiFailure = failure instanceof ApiFailure
          ? failure
          : new ApiFailure(0, "unknown", String(failure));
        setLastAction("get");
        if (apiFailure.code === "method_not_generated" || apiFailure.status === 404) {
          setNotGenerated(true);
        } else {
          setError(apiFailure);
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [base, language, preferred, reload, versionId]);

  async function generate() {
    setBusy(true);
    setError(null);
    setLastAction("post");
    try {
      const data = await sendJson<MethodAnimation>(base, "POST", {
        language,
        ...(preferred ? { template: preferred } : {}),
      });
      if (data.version_id !== versionId) {
        setError(
          new ApiFailure(
            409,
            "version_changed",
            "方法动画结果不属于当前 PDF 版本，已隐藏，请重新生成。",
          ),
        );
        return;
      }
      setResult(data);
      setNotGenerated(false);
    } catch (failure) {
      setError(
        failure instanceof ApiFailure
          ? failure
          : new ApiFailure(0, "unknown", String(failure)),
      );
    } finally {
      setBusy(false);
    }
  }

  const visible = result && result.version_id === versionId ? result : null;

  return (
    <div className="stack" data-testid="method-animation-panel">
      <h2>方法动画</h2>
      <p className="muted small" data-testid="method-animation-label">
        <span className="badge succeeded">AI 提取配置，模板渲染</span>{" "}
        模型只填写受校验的配置字段；节点、边和步骤由服务端手写模板生成，不执行模型代码。
      </p>
      <p className="muted small" data-testid="method-animation-privacy">
        生成时，这个 PDF 版本的解析文本会发送给 Anthropic 的模型服务。每个字段都需在原文中
        逐字核对；无法核对或不足以渲染时不会画图。
      </p>

      {parsed === false && (
        <div className="notice info" data-testid="method-animation-unparsed">
          此 PDF 版本尚未解析，无法生成方法动画。请等待解析完成或重新解析。
        </div>
      )}

      {parsed !== false && (
        <>
          <div className="row">
            <select
              aria-label="方法模板"
              value={preferred}
              onChange={(event) => setPreferred(event.target.value)}
              style={{ width: "auto" }}
            >
              {TEMPLATE_OPTIONS.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.label}
                </option>
              ))}
            </select>
            <select
              aria-label="方法动画语言"
              value={language}
              onChange={(event) => setLanguage(event.target.value as "zh" | "en")}
              style={{ width: "auto" }}
            >
              <option value="zh">中文</option>
              <option value="en">English</option>
            </select>
            {canGenerate && (
              <button
                data-testid="method-generate"
                disabled={busy || loading}
                onClick={() => void generate()}
              >
                {busy ? "生成中…" : "生成方法动画"}
              </button>
            )}
          </div>
          <p className="muted small" data-testid="method-template-hint">
            模板选择只是给模型的提示；模型仍可在论文不匹配时返回「不支持」，
            不会强行套用。
          </p>

          {loading && (
            <p className="muted small" data-testid="method-animation-loading">
              正在读取方法动画…
            </p>
          )}
          {error && (
            <div data-testid="method-animation-error">
              <ErrorNotice
                error={error}
                onRetry={() => {
                  if (lastAction === "post") void generate();
                  else setReload((value) => value + 1);
                }}
              />
            </div>
          )}
          {!loading && notGenerated && !error && (
            <div className="empty" data-testid="method-animation-not-generated">
              尚无成员为这个 PDF 版本生成方法动画。
              {canGenerate ? "点击上方按钮生成。" : "请让项目成员生成后再查看。"}
            </div>
          )}
          {visible && (
            <MethodResult
              key={[
                visible.version_id,
                visible.generated_at,
                visible.template?.id ?? "none",
              ].join(":")}
              result={visible}
              projectId={projectId}
              onLocate={onLocate}
            />
          )}
        </>
      )}
    </div>
  );
}
