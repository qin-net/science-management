"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { useResource } from "@/lib/useResource";

type ManuscriptRef = {
  project_id: string;
  question_id: string;
  manuscript_id: string;
  version_id: string;
  version_no: number;
  title: string;
};

type Location = {
  section: "outline" | "draft";
  paragraph: number;
  char_start: number;
  char_end: number;
  sentence: string;
};

type Claim = {
  kind: "metric" | "sample_size" | "table_ref" | "figure_ref";
  metric_name: string | null;
  metric_unit: string | null;
  value: number | null;
  precision: number | null;
};

type RecordedValue = {
  run_id: string;
  run_title: string;
  metric_name: string;
  metric_unit: string;
  value: number;
  outcome: string;
  seed: number;
};

type Finding = {
  id: string;
  category: "manuscript_data" | "citation" | "experiment_run";
  type:
    | "numeric_claim"
    | "table_reference"
    | "figure_reference"
    | "missing_citation"
    | "unsupported_citation"
    | "run_conflict"
    | "run_incomparable";
  status: string;
  severity: "info" | "warning" | "high";
  message: string;
  why_uncertain: string;
  manuscript: ManuscriptRef | null;
  location: Location | null;
  claim: Claim | null;
  recorded: RecordedValue[];
  source_ids: string[];
  reasons: string[];
};

type Report = {
  generated_at: string;
  findings: Finding[];
  counts: {
    total: number;
    manuscript_data: number;
    citation: number;
    experiment_run: number;
    by_status: Record<string, number>;
    by_type: Record<string, number>;
  };
  bounds: { max_papers: number; max_claims: number; max_findings: number; max_runs: number };
  rounding: { method: string; basis: string; run_conflict_significant_digits: number };
  truncated: boolean;
  empty_reasons: string[];
  manuscripts: ManuscriptRef[];
  claims_extracted: number;
  runs_considered: number;
  run_pairs_compared: number;
};

type PaperOption = {
  id: string;
  title: string | null;
  current_version: { current_parse_job_id: string | null } | null;
  parse_job?: { status: string } | null;
};

type CandidateClaim = {
  label: "claim_a" | "claim_b";
  paper_id: string;
  paper_title: string | null;
  version_id: string;
  block_id: string;
  page_no: number;
  quote: string;
  range: [number, number];
};

type Candidate = {
  id: string;
  topic: string;
  claim_a: CandidateClaim;
  claim_b: CandidateClaim;
  why_uncertain: string;
  certainty: "candidate";
  confirmation_status: "pending_review";
  severity: "warning";
};

type CandidateResponse = {
  status: "completed" | "empty";
  empty_reason: "not_enough_parsed_papers" | "no_text" | "no_valid_candidates" | null;
  candidates: Candidate[];
  dropped_quotes: number;
  dropped_candidates: number;
  model: string | null;
  generated_at: string;
  truncated: boolean;
};

const GROUPS = [
  { key: "manuscript_data", title: "稿件与数据" },
  { key: "citation", title: "引用与证据" },
  { key: "experiment_run", title: "实验之间" },
] as const;

const TYPE_LABELS: Record<Finding["type"], string> = {
  numeric_claim: "数字核对",
  table_reference: "表格引用",
  figure_reference: "图引用",
  missing_citation: "无引用",
  unsupported_citation: "有引用但证据不足",
  run_conflict: "结果冲突",
  run_incomparable: "不可比",
};

const STATUS_LABELS: Record<string, string> = {
  match: "一致",
  mismatch: "不一致",
  unverifiable: "无法核对",
  missing_citation: "无引用",
  unsupported_citation: "证据不足",
  conflict: "冲突",
  incomparable: "不可比",
};

const SEVERITY_LABELS = { info: "提示", warning: "需核查", high: "高优先级" } as const;

const UNIT_LABEL: Record<string, string> = {
  metric: "指标",
  sample_size: "样本量",
  table_ref: "表格",
  figure_ref: "图",
};

const EMPTY_REASONS: Record<string, string> = {
  no_manuscript: "项目还没有稿件",
  no_experiment_runs: "项目还没有实验记录",
  no_claims_extracted: "稿件里没有可核对的数字或图表引用",
  no_run_pairs: "没有可比较的实验运行对",
  no_findings: "未发现需要人工核查的冲突",
};

function formatValue(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "—";
  return String(Number(value.toPrecision(8)));
}

function locationText(finding: Finding): string | null {
  if (!finding.location) return null;
  const section = finding.location.section === "draft" ? "草稿" : "大纲";
  return `${section}第 ${finding.location.paragraph + 1} 段 · 字符 ${finding.location.char_start}–${finding.location.char_end}`;
}

function claimText(claim: Claim | null): string | null {
  if (!claim) return null;
  if (claim.kind === "metric" || claim.kind === "sample_size") {
    const name = claim.kind === "sample_size" ? "样本量" : claim.metric_name ?? "指标";
    return `${name} = ${formatValue(claim.value)}${claim.metric_unit ?? ""}`;
  }
  return `${UNIT_LABEL[claim.kind]} ${formatValue(claim.value)}`;
}

function FindingRow({ finding, projectId }: { finding: Finding; projectId: string }) {
  const loc = locationText(finding);
  const claim = claimText(finding.claim);
  return (
    <li
      className="list-item"
      data-testid="conflict-finding"
      data-type={finding.type}
      data-status={finding.status}
      data-severity={finding.severity}
    >
      <div className="row-between">
        <strong>
          {TYPE_LABELS[finding.type]} · {STATUS_LABELS[finding.status] ?? finding.status}
        </strong>
        <span className={`badge ${finding.severity === "high" ? "failed" : "queued"}`}>
          {SEVERITY_LABELS[finding.severity]}
        </span>
      </div>
      <span>{finding.message}</span>
      <span className="muted small" data-testid="conflict-why">
        为什么不确定：{finding.why_uncertain}
      </span>
      {loc && finding.manuscript && (
        <span className="muted small">
          稿件《{finding.manuscript.title || "未命名"}》v{finding.manuscript.version_no} · {loc}
        </span>
      )}
      {finding.location && (
        <span className="muted small" style={{ overflowWrap: "anywhere" }}>
          原文：{finding.location.sentence}
        </span>
      )}
      {claim && <span className="small">稿件值：{claim}</span>}
      {finding.recorded.length > 0 && (
        <details>
          <summary>已登记记录（{finding.recorded.length}）</summary>
          <ul className="small">
            {finding.recorded.map((item) => (
              <li key={`${item.run_id}:${item.metric_name}:${item.metric_unit}`}>
                {item.run_title || item.run_id.slice(0, 8)} · {item.metric_name}
                {item.metric_unit && `（${item.metric_unit}）`} = {formatValue(item.value)} ·
                随机种子 {item.seed}
              </li>
            ))}
          </ul>
        </details>
      )}
      {finding.category === "citation" && finding.source_ids.length > 0 && (
        <div className="row">
          {finding.source_ids.map((paperId) => (
            <Link key={paperId} href={`/projects/${projectId}/papers/${paperId}`}>
              打开被引论文 {paperId.slice(0, 8)}
            </Link>
          ))}
        </div>
      )}
      {finding.category !== "citation" && finding.source_ids.length > 0 && (
        <span className="mono muted small" style={{ overflowWrap: "anywhere" }}>
          来源：{finding.source_ids.join("、")}
        </span>
      )}
    </li>
  );
}

function CandidateRow({ candidate, projectId }: { candidate: Candidate; projectId: string }) {
  return (
    <li className="list-item" data-testid="conflict-candidate">
      <div className="row-between">
        <strong>{candidate.topic}</strong>
        <span className="row">
          <span className="badge queued">待人工确认</span>
          <span className="badge queued">候选，不是事实</span>
        </span>
      </div>
      {[candidate.claim_a, candidate.claim_b].map((claim) => (
        <div key={claim.label} className="stack">
          <span className="small">
            <Link href={`/projects/${projectId}/papers/${claim.paper_id}`}>
              {claim.paper_title || claim.paper_id.slice(0, 8)}
            </Link>{" "}
            · 第 {claim.page_no} 页
          </span>
          <blockquote className="small" style={{ margin: 0, paddingLeft: 12 }}>
            “{claim.quote}”
          </blockquote>
        </div>
      ))}
      <span className="muted small" data-testid="conflict-candidate-why">
        为什么不确定：{candidate.why_uncertain}
      </span>
    </li>
  );
}

export function ConflictsPanel({
  projectId,
  canWrite,
}: {
  projectId: string;
  canWrite: boolean;
}) {
  const report = useResource(
    () => api<Report>(`/projects/${projectId}/conflicts`),
    `conflicts:${projectId}`,
  );
  const papers = useResource(
    () => api<{ items: PaperOption[] }>(`/projects/${projectId}/papers?limit=50`),
    `conflict-papers:${projectId}`,
    (data) => data.items.some(
      (paper) => paper.parse_job?.status === "queued" || paper.parse_job?.status === "running",
    ),
  );
  const [selected, setSelected] = useState<string[]>([]);
  const [candidateResult, setCandidateResult] = useState<CandidateResponse | null>(null);
  const [candidateError, setCandidateError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  const selectable = (papers.data?.items ?? []).filter(
    (paper) => paper.current_version?.current_parse_job_id,
  );

  function toggle(paperId: string) {
    setSelected((current) =>
      current.includes(paperId)
        ? current.filter((item) => item !== paperId)
        : current.length >= 10
          ? current
          : [...current, paperId],
    );
  }

  async function propose() {
    if (!canWrite || selected.length < 2 || selected.length > 10 || busy) return;
    setBusy(true);
    setCandidateError(null);
    setCandidateResult(null);
    try {
      setCandidateResult(
        await sendJson<CandidateResponse>(`/projects/${projectId}/conflict-candidates`, "POST", {
          paper_ids: selected,
        }),
      );
    } catch (failure) {
      setCandidateError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const emptyText =
    report.data && report.data.findings.length === 0
      ? report.data.empty_reasons
          .map((reason) => EMPTY_REASONS[reason] ?? reason)
          .join("；") || "未发现需要人工核查的冲突"
      : null;

  return (
    <section className="panel" aria-label="矛盾与证据检查" data-testid="conflicts-panel">
      <div className="row-between">
        <h2>矛盾与证据检查</h2>
        <button onClick={() => void report.reload()} disabled={report.loading}>
          刷新
        </button>
      </div>
      <p className="muted small">
        按已保存的稿件版本和不可变实验记录计算，不落库；发现和候选都需要人工核对。
      </p>
      {report.loading && <Loading />}
      {report.error && <ErrorNotice error={report.error} onRetry={report.reload} />}
      {report.data && (
        <>
          <p className="small" data-testid="conflicts-summary">
            共 {report.data.counts.total} 条 · 稿件与数据 {report.data.counts.manuscript_data} ·
            引用与证据 {report.data.counts.citation} · 实验之间 {report.data.counts.experiment_run}
          </p>
          <p className="muted small">
            已提取数字/断言 {report.data.claims_extracted} 条，实验运行 {report.data.runs_considered}{" "}
            条，可配对运行 {report.data.run_pairs_compared} 对；
            数字舍入 {report.data.rounding.method === "half_up" ? "四舍五入" : report.data.rounding.method}
            （按稿件小数位），运行冲突按 {report.data.rounding.run_conflict_significant_digits} 位有效数字。
            {report.data.truncated && " 结果已按上限截断。"}
          </p>
          {emptyText && (
            <div className="empty" data-testid="conflicts-empty">
              {emptyText}
            </div>
          )}
          {GROUPS.map((group) => {
            const items = report.data!.findings.filter((item) => item.category === group.key);
            return (
              <div key={group.key} className="stack">
                <h3>
                  {group.title}（{items.length}）
                </h3>
                {items.length === 0 ? (
                  <p className="muted small">这一组没有发现。</p>
                ) : (
                  <ul className="list">
                    {items.map((finding) => (
                      <FindingRow key={finding.id} finding={finding} projectId={projectId} />
                    ))}
                  </ul>
                )}
              </div>
            );
          })}
        </>
      )}

      <div className="stack" data-testid="conflict-candidates">
        <div className="row-between">
          <h3>跨论文矛盾候选（模型）</h3>
          <span className="badge queued">仅候选</span>
        </div>
        <p className="muted small">
          选择 2–10 篇已解析论文。每条候选的引文由服务端逐字核对，无法核对的会被丢弃并计数；
          候选一律标“待人工确认”，不得当成事实。
        </p>
        {papers.loading && <Loading label="加载可选择的论文…" />}
        {papers.error && <ErrorNotice error={papers.error} onRetry={papers.reload} />}
        {!canWrite && <p className="muted small">只读成员可以查看发现，但不能调用模型候选。</p>}
        {canWrite && papers.data && selectable.length < 2 && (
          <div className="empty" data-testid="conflict-candidates-empty">
            至少需要 2 篇已解析论文才能提出候选。
          </div>
        )}
        {canWrite && selectable.length >= 2 && (
          <>
            <fieldset>
              <legend className="small">选择论文（已选 {selected.length}/{selectable.length}）</legend>
              <div className="stack">
                {selectable.map((paper) => (
                  <label key={paper.id} className="row">
                    <input
                      type="checkbox"
                      data-testid="conflict-paper"
                      checked={selected.includes(paper.id)}
                      onChange={() => toggle(paper.id)}
                      disabled={busy}
                    />
                    <span>{paper.title || paper.id.slice(0, 8)}</span>
                  </label>
                ))}
              </div>
            </fieldset>
            <div className="row">
              <button
                data-testid="conflict-candidates-run"
                onClick={() => void propose()}
                disabled={busy || selected.length < 2 || selected.length > 10}
              >
                {busy ? "正在请求模型…" : "提出矛盾候选"}
              </button>
              <span className="muted small">最多选择 10 篇；模型不会收到客户端文本。</span>
            </div>
          </>
        )}
        {candidateError && <ErrorNotice error={candidateError} />}
        {candidateResult && (
          <div className="stack" data-testid="conflict-candidate-result">
            {candidateResult.status === "empty" || candidateResult.candidates.length === 0 ? (
              <div className="empty" data-testid="conflict-candidate-empty">
                {candidateResult.empty_reason === "not_enough_parsed_papers"
                  ? "所选的论文还没有足够的已解析文本。"
                  : candidateResult.empty_reason === "no_text"
                    ? "所选论文没有可用的原文。"
                    : "模型没有给出可核对引文的候选。"}
              </div>
            ) : (
              <ul className="list">
                {candidateResult.candidates.map((candidate) => (
                  <CandidateRow key={candidate.id} candidate={candidate} projectId={projectId} />
                ))}
              </ul>
            )}
            <p className="muted small" data-testid="conflict-candidate-dropped">
              已丢弃无法核对的引文 {candidateResult.dropped_quotes} 条，候选{" "}
              {candidateResult.dropped_candidates} 条。
              {candidateResult.truncated && " 结果已按上限截断。"}
            </p>
          </div>
        )}
      </div>
    </section>
  );
}
