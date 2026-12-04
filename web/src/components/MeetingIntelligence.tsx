"use client";

import { type FormEvent, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { Meeting, MeetingsPage, Member, Task } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const TRANSCRIPT_MAX = 40_000;

type ProposalKind = "advisor_suggestion" | "experiment_task" | "research_decision" | "open_question";

type Proposal = {
  proposal_id: string;
  kind: ProposalKind;
  text: string;
  quote: string;
  owner: string | null;
  due: string | null;
  needs_confirmation: boolean;
};

type Extraction = {
  meeting_id: string;
  project_id: string;
  generated_at: string;
  prompt_version: number;
  model: string;
  items: Proposal[];
  dropped_unsupported: number;
  dropped_owner: number;
  dropped_due: number;
  dropped_overflow: number;
  warnings: string[];
  usage: { input_tokens: number | null; output_tokens: number | null };
};

type Dimension =
  | "completeness"
  | "weak_argument"
  | "missing_comparison"
  | "suggested_experiment"
  | "clarity";

type Finding = {
  dimension: Dimension;
  dimension_label: string;
  severity: "low" | "medium" | "high";
  rationale: string;
  quote: string;
  suggestion: string | null;
  experiment_ids: string[];
  dataset_ids: string[];
};

type Diagnosis = {
  meeting_id: string;
  project_id: string;
  generated_at: string;
  prompt_version: number;
  rubric_version: string;
  model: string;
  ai_simulated: true;
  disclaimer: string;
  findings: Finding[];
  findings_by_dimension: Record<Dimension, number>;
  dropped_unsupported: number;
  dropped_references: number;
  dropped_overflow: number;
  warnings: string[];
  usage: { input_tokens: number | null; output_tokens: number | null };
};

const KIND_LABELS: Record<ProposalKind, string> = {
  advisor_suggestion: "导师建议",
  experiment_task: "实验任务",
  research_decision: "研究决策",
  open_question: "待解决问题",
};

const KIND_ORDER: ProposalKind[] = [
  "advisor_suggestion",
  "experiment_task",
  "research_decision",
  "open_question",
];

const DIMENSION_ORDER: Dimension[] = [
  "completeness",
  "weak_argument",
  "missing_comparison",
  "suggested_experiment",
  "clarity",
];

const DIMENSION_LABELS: Record<Dimension, string> = {
  completeness: "回答完整性",
  weak_argument: "论证薄弱点",
  missing_comparison: "缺失对照/证据",
  suggested_experiment: "建议补充实验",
  clarity: "表达清晰度",
};

const SEVERITY: Record<Finding["severity"], { label: string; className: string }> = {
  high: { label: "严重", className: "badge failed" },
  medium: { label: "中等", className: "badge queued" },
  low: { label: "轻微", className: "badge cancelled" },
};

function TaskApply({
  proposal,
  projectId,
  members,
  applied,
  onApplied,
}: {
  proposal: Proposal;
  projectId: string;
  members: Member[];
  applied: boolean;
  onApplied: () => void;
}) {
  const suggested = proposal.owner
    ? members.find(
        (member) =>
          proposal.owner?.includes(member.display_name) ||
          member.display_name.includes(proposal.owner ?? ""),
      )
    : undefined;
  const [title, setTitle] = useState(proposal.text.slice(0, 200));
  const [assignee, setAssignee] = useState(suggested?.user_id ?? "");
  const [due, setDue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function apply(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await sendJson<Task>(`/projects/${projectId}/tasks`, "POST", {
        title: title.trim(),
        description: "组会记录原文：" + proposal.quote,
        assignee_id: assignee || null,
        due_date: due || null,
        origin: "ai_draft",
      });
      onApplied();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  if (applied) {
    return (
      <p className="muted small" data-testid="meeting-task-applied">
        已创建任务。
      </p>
    );
  }
  return (
    <form className="stack" onSubmit={(event) => void apply(event)} data-testid="meeting-task-apply">
      <div className="row">
        <label>
          任务标题
          <input
            value={title}
            maxLength={200}
            required
            disabled={busy}
            onChange={(event) => setTitle(event.target.value)}
          />
        </label>
        <label>
          负责人（需确认）
          <select
            value={assignee}
            disabled={busy}
            onChange={(event) => setAssignee(event.target.value)}
          >
            <option value="">未指定</option>
            {members.map((member) => (
              <option key={member.user_id} value={member.user_id}>
                {member.display_name}
              </option>
            ))}
          </select>
        </label>
        <label>
          期限（需确认）
          <input
            type="date"
            value={due}
            disabled={busy}
            onChange={(event) => setDue(event.target.value)}
          />
        </label>
      </div>
      <p className="muted small">
        记录中的负责人：{proposal.owner ?? "未写明，需确认"}；记录中的期限：
        {proposal.due ?? "未写明，需确认"}。
      </p>
      <div>
        <button className="primary" disabled={busy || title.trim() === ""} data-testid="meeting-task-confirm">
          确认创建任务
        </button>
      </div>
      {error && <ErrorNotice error={error} />}
    </form>
  );
}

function DecisionApply({
  proposal,
  projectId,
  applied,
  onApplied,
}: {
  proposal: Proposal;
  projectId: string;
  applied: boolean;
  onApplied: () => void;
}) {
  const [title, setTitle] = useState(proposal.text.slice(0, 200));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function apply(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/decisions`, "POST", {
        title: title.trim(),
        decision: proposal.text,
        rationale: "组会记录原文：" + proposal.quote,
      });
      onApplied();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  if (applied) {
    return (
      <p className="muted small" data-testid="meeting-decision-applied">
        已创建研究决策。
      </p>
    );
  }
  return (
    <form className="row" onSubmit={(event) => void apply(event)} data-testid="meeting-decision-apply">
      <label>
        决策标题
        <input
          value={title}
          maxLength={200}
          required
          disabled={busy}
          onChange={(event) => setTitle(event.target.value)}
        />
      </label>
      <button className="primary" disabled={busy || title.trim() === ""} data-testid="meeting-decision-confirm">
        确认创建决策
      </button>
      {error && <ErrorNotice error={error} />}
    </form>
  );
}

export function MeetingIntelligence({
  projectId,
  workspaceId,
  canWrite,
}: {
  projectId: string;
  workspaceId: string;
  canWrite: boolean;
}) {
  const meetings = useResource(() => api<MeetingsPage>(`/projects/${projectId}/meetings`), projectId);
  const members = useResource(() => api<Member[]>(`/workspaces/${workspaceId}/members`), workspaceId);
  const [meetingId, setMeetingId] = useState("");
  const [transcript, setTranscript] = useState("");
  const [extraction, setExtraction] = useState<Extraction | null>(null);
  const [diagnosis, setDiagnosis] = useState<Diagnosis | null>(null);
  const [extractError, setExtractError] = useState<ApiFailure | null>(null);
  const [diagnoseError, setDiagnoseError] = useState<ApiFailure | null>(null);
  const [extracting, setExtracting] = useState(false);
  const [diagnosing, setDiagnosing] = useState(false);
  const [applied, setApplied] = useState<Set<string>>(new Set());

  const ready = meetingId !== "" && transcript.trim() !== "";

  function resetAtMeeting(id: string) {
    setMeetingId(id);
    setExtraction(null);
    setDiagnosis(null);
    setExtractError(null);
    setDiagnoseError(null);
    setApplied(new Set());
  }

  async function extract() {
    if (!ready || extracting) return;
    setExtracting(true);
    setExtractError(null);
    try {
      const result = await sendJson<Extraction>(
        `/projects/${projectId}/meetings/${meetingId}/extract`,
        "POST",
        { transcript },
      );
      setExtraction(result);
      setApplied(new Set());
    } catch (failure) {
      setExtraction(null);
      setExtractError(failure as ApiFailure);
    } finally {
      setExtracting(false);
    }
  }

  async function diagnose() {
    if (!ready || diagnosing) return;
    setDiagnosing(true);
    setDiagnoseError(null);
    try {
      const result = await sendJson<Diagnosis>(
        `/projects/${projectId}/meetings/${meetingId}/diagnose`,
        "POST",
        { transcript },
      );
      setDiagnosis(result);
    } catch (failure) {
      setDiagnosis(null);
      setDiagnoseError(failure as ApiFailure);
    } finally {
      setDiagnosing(false);
    }
  }

  function markApplied(id: string) {
    setApplied((current) => new Set(current).add(id));
  }

  const items = meetings.data?.items ?? [];
  const groups = KIND_ORDER.map((kind) => ({
    kind,
    label: KIND_LABELS[kind],
    items: extraction?.items.filter((item) => item.kind === kind) ?? [],
  }));
  const findingsByDimension = DIMENSION_ORDER.map((dimension) => ({
    dimension,
    label: DIMENSION_LABELS[dimension],
    findings: diagnosis?.findings.filter((entry) => entry.dimension === dimension) ?? [],
  }));

  return (
    <section className="panel" id="meeting-intelligence" data-testid="meeting-intelligence-panel">
      <h2>组会智能提炼与回答诊断</h2>
      <p className="muted small">
        粘贴组会记录或问答文本，让 AI 提炼提议或按固定 rubric 做自查。分析不会写入任务或决策；
        提议需要你逐条确认后，才会通过现有的任务和决策接口创建。
      </p>
      {!canWrite && (
        <p className="muted small" data-testid="meeting-intelligence-readonly">
          只有项目成员可以运行 AI 分析；当前角色为只读。
        </p>
      )}

      {meetings.loading && <Loading />}
      {meetings.error && <ErrorNotice error={meetings.error} onRetry={meetings.reload} />}
      {meetings.data && items.length === 0 && (
        <div className="empty" data-testid="meeting-intelligence-empty">
          还没有登记组会。请先在组会列表登记一场组会，再粘贴记录。
        </div>
      )}

      {items.length > 0 && (
        <div className="stack">
          <label>
            选择组会
            <select
              value={meetingId}
              disabled={!canWrite || extracting || diagnosing}
              onChange={(event) => resetAtMeeting(event.target.value)}
              data-testid="meeting-intelligence-meeting"
            >
              <option value="">请选择一场组会</option>
              {items.map((meeting: Meeting) => (
                <option key={meeting.id} value={meeting.id}>
                  {meeting.title} · {new Date(meeting.starts_at).toLocaleString("zh-CN")}
                </option>
              ))}
            </select>
          </label>
          <label>
            组会记录 / 问答文本
            <textarea
              rows={8}
              maxLength={TRANSCRIPT_MAX}
              value={transcript}
              disabled={!canWrite || extracting || diagnosing}
              placeholder="在此粘贴组会记录，或按“问：… 答：…”粘贴问答文本。"
              onChange={(event) => setTranscript(event.target.value)}
              data-testid="meeting-intelligence-transcript"
            />
          </label>
          <span className="muted small" data-testid="meeting-intelligence-count">
            {transcript.length} / {TRANSCRIPT_MAX} 字
          </span>
          <div className="row">
            <button
              className="primary"
              disabled={!canWrite || !ready || extracting}
              onClick={() => void extract()}
              data-testid="meeting-intelligence-extract"
            >
              {extracting ? "提炼中…" : "提炼提议"}
            </button>
            <button
              disabled={!canWrite || !ready || diagnosing}
              onClick={() => void diagnose()}
              data-testid="meeting-intelligence-diagnose"
            >
              {diagnosing ? "诊断中…" : "生成回答诊断"}
            </button>
          </div>
        </div>
      )}

      {extractError && (
        <div data-testid="meeting-intelligence-extract-error">
          <ErrorNotice error={extractError} />
        </div>
      )}
      {extraction && (
        <div className="stack" data-testid="meeting-intelligence-extraction">
          <p className="muted small" data-testid="meeting-intelligence-extraction-meta">
            模型 {extraction.model} · 提示 v{extraction.prompt_version} · 生成于{" "}
            {new Date(extraction.generated_at).toLocaleString("zh-CN")}
          </p>
          {extraction.warnings.length > 0 && (
            <div className="notice warn" data-testid="meeting-intelligence-extraction-warnings">
              {extraction.warnings.map((warning) => (
                <p key={warning}>{warning}</p>
              ))}
            </div>
          )}
          {extraction.items.length === 0 ? (
            <div className="empty" data-testid="meeting-intelligence-no-items">
              没有找到带原文引用的提议，可以换一段记录再试。
            </div>
          ) : (
            groups.map((group) =>
              group.items.length === 0 ? null : (
                <div key={group.kind} data-testid={`meeting-proposals-${group.kind}`}>
                  <h3>{group.label}</h3>
                  <ul className="list">
                    {group.items.map((proposal) => (
                      <li key={proposal.proposal_id} className="list-item" data-testid="meeting-proposal">
                        <span className="badge queued">{group.label}</span>
                        <strong className="note-body">{proposal.text}</strong>
                        <blockquote className="note-body small" data-testid="meeting-proposal-quote">
                          原文：{proposal.quote}
                        </blockquote>
                        {proposal.kind === "experiment_task" && (
                          <p className="muted small" data-testid="meeting-proposal-confirmation">
                            负责人：{proposal.owner ?? "需确认"} · 期限：{proposal.due ?? "需确认"}
                            {proposal.needs_confirmation ? "（需确认后才能创建）" : ""}
                          </p>
                        )}
                        {canWrite && proposal.kind === "experiment_task" && (
                          <TaskApply
                            proposal={proposal}
                            projectId={projectId}
                            members={members.data ?? []}
                            applied={applied.has(proposal.proposal_id)}
                            onApplied={() => markApplied(proposal.proposal_id)}
                          />
                        )}
                        {canWrite && proposal.kind === "research_decision" && (
                          <DecisionApply
                            proposal={proposal}
                            projectId={projectId}
                            applied={applied.has(proposal.proposal_id)}
                            onApplied={() => markApplied(proposal.proposal_id)}
                          />
                        )}
                        {!canWrite && (
                          <p className="muted small">只读角色可以查看提议，但不能创建任务或决策。</p>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              ),
            )
          )}
        </div>
      )}

      {diagnoseError && (
        <div data-testid="meeting-intelligence-diagnose-error">
          <ErrorNotice error={diagnoseError} />
        </div>
      )}
      {diagnosis && (
        <div className="stack" data-testid="meeting-intelligence-diagnosis">
          <div className="notice info" data-testid="meeting-intelligence-disclaimer">
            {diagnosis.disclaimer}
          </div>
          <p className="muted small" data-testid="meeting-intelligence-rubric">
            rubric {diagnosis.rubric_version} · 提示 v{diagnosis.prompt_version} · 模型{" "}
            {diagnosis.model} · 生成于 {new Date(diagnosis.generated_at).toLocaleString("zh-CN")}
          </p>
          {diagnosis.warnings.length > 0 && (
            <div className="notice warn" data-testid="meeting-intelligence-diagnosis-warnings">
              {diagnosis.warnings.map((warning) => (
                <p key={warning}>{warning}</p>
              ))}
            </div>
          )}
          {diagnosis.findings.length === 0 ? (
            <div className="empty" data-testid="meeting-intelligence-no-findings">
              没有找到带原文证据的问题，可以换一段问答再试。
            </div>
          ) : (
            findingsByDimension.map((group) => (
              <div key={group.dimension} data-testid={`meeting-findings-${group.dimension}`}>
                <h3>
                  {group.label} · {group.findings.length}
                </h3>
                {group.findings.length === 0 ? (
                  <p className="muted small">这一维度没有可核对的问题。</p>
                ) : (
                  <ul className="list">
                    {group.findings.map((finding, index) => (
                      <li
                        key={`${finding.dimension}:${finding.quote}:${index}`}
                        className="list-item"
                        data-testid="meeting-finding"
                      >
                        <span className={SEVERITY[finding.severity].className}>
                          {SEVERITY[finding.severity].label}
                        </span>
                        <p className="note-body">{finding.rationale}</p>
                        <blockquote className="note-body small" data-testid="meeting-finding-quote">
                          原文：{finding.quote}
                        </blockquote>
                        {finding.suggestion && (
                          <p className="small" data-testid="meeting-finding-suggestion">
                            建议：{finding.suggestion}
                          </p>
                        )}
                        {(finding.experiment_ids.length > 0 || finding.dataset_ids.length > 0) && (
                          <p className="muted small" data-testid="meeting-finding-references">
                            {finding.experiment_ids.length > 0 && (
                              <span>实验：{finding.experiment_ids.join("、")} </span>
                            )}
                            {finding.dataset_ids.length > 0 && (
                              <span>数据集：{finding.dataset_ids.join("、")}</span>
                            )}
                          </p>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ))
          )}
        </div>
      )}
    </section>
  );
}
