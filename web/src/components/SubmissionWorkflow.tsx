"use client";

import { type FormEvent, useEffect, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, fetchFile, sendJson } from "@/lib/api";
import { toMeetingLocalInput, zonedInputToIso } from "@/lib/meetingTime";
import type {
  MappingSuggestion,
  ResponseLetter,
  ReviewComment,
  ReviewCommentSeverity,
  ReviewCommentsPage,
  SubmissionAttempt,
  SubmissionAttemptsPage,
  SubmissionCheckItem,
  SubmissionMappingInput,
  SubmissionRequirement,
  SubmissionRequirementKind,
  SubmissionTarget,
  SubmissionTargetsPage,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const KIND_LABEL: Record<SubmissionRequirementKind, string> = {
  word_limit: "字数上限",
  page_limit: "页数上限",
  required_section: "必需章节",
  min_references: "最少参考文献",
  min_figures: "最少图表",
  anonymization: "匿名化敏感词",
};
const CHECK_LABEL = {
  satisfied: "满足",
  missing: "缺失",
  not_checkable: "无法检查",
} as const;
const SEVERITY_LABEL: Record<ReviewCommentSeverity, string> = {
  minor: "次要",
  major: "重要",
  critical: "关键",
};
const STATUS_LABEL = {
  open: "待处理",
  addressed: "已处理",
  rejected: "已驳回",
} as const;
const TARGET_STATUS_LABEL = {
  preparing: "准备中",
  submitted: "已提交",
  closed: "已关闭",
} as const;

function browserZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

function chance(): string {
  return Math.random().toString(36).slice(2, 10);
}

function targetsUrl(projectId: string, manuscriptId: string): string {
  return `/projects/${projectId}/manuscripts/${manuscriptId}/submission-targets`;
}

function failure(error: unknown): ApiFailure {
  return error instanceof ApiFailure
    ? error
    : new ApiFailure(0, "unknown", String(error));
}

function requirementText(item: SubmissionRequirement): string {
  if (item.kind === "word_limit") return `不超过 ${item.limit} 词`;
  if (item.kind === "page_limit") return `不超过 ${item.limit} 页（保存的文本无法自动判断页数）`;
  if (item.kind === "required_section") return `标题「${item.heading}」`;
  if (item.kind === "min_references") return `至少 ${item.minimum} 条`;
  if (item.kind === "min_figures") return `至少 ${item.minimum} 个`;
  return `不得出现：${(item.terms ?? []).join("、")}`;
}

function observedText(item: SubmissionCheckItem): string {
  if (item.observed === null) return "未知";
  if (item.kind === "required_section") return item.observed ? "已找到" : "未找到";
  if (item.kind === "anonymization") return `命中 ${item.observed} 个`;
  return String(item.observed);
}

function RequirementEditor({
  value,
  onChange,
  disabled,
}: {
  value: SubmissionRequirement[];
  onChange: (next: SubmissionRequirement[]) => void;
  disabled: boolean;
}) {
  const [kind, setKind] = useState<SubmissionRequirementKind>("word_limit");
  const [label, setLabel] = useState("");
  const [amount, setAmount] = useState("");
  const [heading, setHeading] = useState("");
  const [terms, setTerms] = useState("");
  const [error, setError] = useState<string | null>(null);

  function add() {
    const title = label.trim();
    if (!title) {
      setError("请填写要求说明。");
      return;
    }
    const item: SubmissionRequirement = { key: `r${chance()}`, kind, label: title };
    if (kind === "word_limit" || kind === "page_limit") {
      const limit = Number(amount);
      if (!Number.isInteger(limit) || limit < 1) {
        setError("请填写大于 0 的整数上限。");
        return;
      }
      item.limit = limit;
    } else if (kind === "required_section") {
      if (!heading.trim()) {
        setError("请填写必需章节的标题。");
        return;
      }
      item.heading = heading.trim();
    } else if (kind === "min_references" || kind === "min_figures") {
      const minimum = Number(amount);
      if (!Number.isInteger(minimum) || minimum < 0) {
        setError("请填写不小于 0 的整数。");
        return;
      }
      item.minimum = minimum;
    } else {
      const cleaned = terms
        .split(/[,，\n]/)
        .map((term) => term.trim())
        .filter(Boolean);
      if (cleaned.length === 0) {
        setError("请至少填写一个匿名化敏感词。");
        return;
      }
      item.terms = cleaned.slice(0, 20);
    }
    onChange([...value, item]);
    setLabel("");
    setAmount("");
    setHeading("");
    setTerms("");
    setError(null);
  }

  return (
    <div className="stack" data-testid="submission-requirement-editor">
      <h5>投稿要求（人工维护）</h5>
      {value.length === 0 && <p className="muted small">还没有要求。未录入的要求不会被猜测。</p>}
      <ul>
        {value.map((item) => (
          <li key={item.key} data-testid="submission-requirement">
            {KIND_LABEL[item.kind]} · {item.label} · {requirementText(item)}
            {!disabled && (
              <button
                type="button"
                onClick={() => onChange(value.filter((entry) => entry.key !== item.key))}
              >
                删除
              </button>
            )}
          </li>
        ))}
      </ul>
      {!disabled && (
        <div className="row">
          <label>
            要求类型
            <select
              value={kind}
              onChange={(event) => {
                setKind(event.target.value as SubmissionRequirementKind);
                setAmount("");
              }}
            >
              {Object.entries(KIND_LABEL).map(([value, text]) => (
                <option key={value} value={value}>
                  {text}
                </option>
              ))}
            </select>
          </label>
          <label>
            说明
            <input
              value={label}
              maxLength={120}
              onChange={(event) => setLabel(event.target.value)}
              placeholder="例如：正文不超过 6000 词"
            />
          </label>
          {kind === "required_section" ? (
            <label>
              章节标题
              <input value={heading} maxLength={200} onChange={(event) => setHeading(event.target.value)} />
            </label>
          ) : kind === "anonymization" ? (
            <label>
              敏感词（逗号分隔）
              <input value={terms} maxLength={1000} onChange={(event) => setTerms(event.target.value)} />
            </label>
          ) : (
            <label>
              {kind === "word_limit" || kind === "page_limit" ? "上限" : "最少数量"}
              <input
                type="number"
                min={0}
                value={amount}
                onChange={(event) => setAmount(event.target.value)}
              />
            </label>
          )}
          <button type="button" onClick={add}>
            添加要求
          </button>
        </div>
      )}
      {error && <p className="notice error" role="alert">{error}</p>}
    </div>
  );
}

function TargetForm({
  base,
  onSaved,
}: {
  base: string;
  onSaved: () => Promise<void>;
}) {
  const [venue, setVenue] = useState("");
  const [deadline, setDeadline] = useState("");
  const [timezone, setTimezone] = useState(browserZone());
  const [requirements, setRequirements] = useState<SubmissionRequirement[]>([]);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(base, "POST", {
        venue,
        deadline_at: zonedInputToIso(deadline, timezone.trim() || browserZone()),
        timezone: timezone.trim() || browserZone(),
        requirements,
      });
      setVenue("");
      setDeadline("");
      setRequirements([]);
      await onSaved();
    } catch (problem) {
      setError(failure(problem));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit} data-testid="submission-target-form">
      <h5>新建投稿目标</h5>
      <div className="row">
        <label>
          会议或期刊名称
          <input
            value={venue}
            maxLength={200}
            required
            disabled={busy}
            onChange={(event) => setVenue(event.target.value)}
          />
        </label>
        <label>
          截止时间
          <input
            type="datetime-local"
            value={deadline}
            required
            disabled={busy}
            onChange={(event) => setDeadline(event.target.value)}
          />
        </label>
        <label>
          投稿时区
          <input
            value={timezone}
            maxLength={128}
            disabled={busy}
            onChange={(event) => setTimezone(event.target.value)}
          />
        </label>
      </div>
      <RequirementEditor value={requirements} onChange={setRequirements} disabled={busy} />
      <button type="submit" disabled={busy}>
        {busy ? "正在保存" : "创建投稿目标"}
      </button>
      {error && <ErrorNotice error={error} />}
    </form>
  );
}

function AttemptPanel({
  base,
  target,
  versions,
  latestVersion,
  canWrite,
  onChanged,
}: {
  base: string;
  target: SubmissionTarget;
  versions: number[];
  latestVersion: number;
  canWrite: boolean;
  onChanged: () => Promise<void>;
}) {
  const attempts = useResource(
    () =>
      api<SubmissionAttemptsPage>(
        `${base}/${target.id}/attempts`,
      ),
    `${base}:${target.id}:attempts`,
  );
  const [versionNo, setVersionNo] = useState(latestVersion);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  async function create() {
    setBusy(true);
    setError(null);
    try {
      await sendJson(`${base}/${target.id}/attempts`, "POST", {
        manuscript_version_no: versionNo,
      });
      await attempts.reload();
      await onChanged();
    } catch (problem) {
      setError(failure(problem));
    } finally {
      setBusy(false);
    }
  }

  async function move(attempt: SubmissionAttempt, status: "submitted" | "withdrawn") {
    setBusy(true);
    setError(null);
    try {
      await sendJson(`${base}/${target.id}/attempts/${attempt.id}`, "PATCH", { status });
      await attempts.reload();
    } catch (problem) {
      setError(failure(problem));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      <h5>投稿检查</h5>
      <div className="row">
        <label>
          检查稿件版本
          <select
            value={versionNo}
            onChange={(event) => setVersionNo(Number(event.target.value))}
          >
            {[...new Set([latestVersion, ...versions])].map((number) => (
              <option key={number} value={number}>
                第 {number} 版{number === latestVersion ? "（当前）" : ""}
              </option>
            ))}
          </select>
        </label>
        {canWrite && (
          <button type="button" disabled={busy} onClick={() => void create()}>
            {busy ? "正在检查" : "生成投稿检查"}
          </button>
        )}
      </div>
      {attempts.loading && <Loading label="加载检查记录…" />}
      {attempts.error && <ErrorNotice error={attempts.error} onRetry={attempts.reload} />}
      {attempts.data && attempts.data.items.length === 0 && (
        <p className="muted" data-testid="submission-attempt-empty">
          还没有投稿检查。检查绑定一个已保存稿件版本，要求未录入时结果为 0 项。
        </p>
      )}
      <ul>
        {attempts.data?.items.map((attempt) => (
          <li key={attempt.id} data-testid="submission-attempt">
            <div className="row">
              <strong>第 {attempt.manuscript_version_no} 版</strong>
              <span className="muted small">{attempt.created_at}</span>
              <span className="badge" data-testid="submission-attempt-ready">
                {attempt.ready ? "无缺失项" : `${attempt.missing} 项缺失`}
              </span>
              <span>
                {attempt.satisfied} 满足 · {attempt.missing} 缺失 · {attempt.not_checkable} 无法检查
              </span>
              <span className="muted small">
                {attempt.status === "prepared"
                  ? "待提交"
                  : attempt.status === "submitted"
                    ? "已提交"
                    : "已撤回"}
              </span>
            </div>
            {attempt.checklist.length === 0 ? (
              <p className="muted small">这个目标没有要求。</p>
            ) : (
              <ul>
                {attempt.checklist.map((item) => (
                  <li key={item.key} data-testid="submission-check-item" data-status={item.status}>
                    {CHECK_LABEL[item.status]} · {item.label}：观测 {observedText(item)}
                    {item.note ? `（${item.note}）` : ""}
                  </li>
                ))}
              </ul>
            )}
            {canWrite && attempt.status === "prepared" && (
              <div className="row">
                <button type="button" disabled={busy} onClick={() => void move(attempt, "submitted")}>
                  标记已提交
                </button>
                <button type="button" disabled={busy} onClick={() => void move(attempt, "withdrawn")}>
                  撤回
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
      {error && <ErrorNotice error={error} />}
    </div>
  );
}

function CommentRow({
  base,
  comment,
  versions,
  canWrite,
  onChanged,
}: {
  base: string;
  comment: ReviewComment;
  versions: number[];
  canWrite: boolean;
  onChanged: () => Promise<void>;
}) {
  const [versionNo, setVersionNo] = useState(versions[0] ?? 1);
  const [field, setField] = useState<"outline" | "draft">("draft");
  const [quote, setQuote] = useState("");
  const [section, setSection] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const [suggestion, setSuggestion] = useState<MappingSuggestion | null>(null);

  async function patch(body: Record<string, unknown>) {
    setBusy(true);
    setError(null);
    try {
      await sendJson(`${base}/${comment.id}`, "PATCH", {
        expected_version: comment.version,
        ...body,
      });
      await onChanged();
      setQuote("");
      setSection("");
      setReason("");
      setSuggestion(null);
    } catch (problem) {
      setError(failure(problem));
    } finally {
      setBusy(false);
    }
  }

  async function suggest() {
    setBusy(true);
    setError(null);
    setSuggestion(null);
    try {
      setSuggestion(
        await sendJson<MappingSuggestion>(`${base}/${comment.id}/suggestion`, "POST", {
          version_no: versionNo,
        }),
      );
    } catch (problem) {
      setError(failure(problem));
    } finally {
      setBusy(false);
    }
  }

  const mapping: SubmissionMappingInput | null = quote.trim()
    ? {
        evidence_kind: "manuscript",
        version_no: versionNo,
        field,
        quote,
        section,
      }
    : null;

  return (
    <li data-testid="review-comment" data-status={comment.status}>
      <div className="row">
        <span className="badge">{SEVERITY_LABEL[comment.severity]}</span>
        <strong>{STATUS_LABEL[comment.status]}</strong>
        {comment.mapping_origin === "ai" && <span className="badge">AI 建议</span>}
      </div>
      <p>{comment.body}</p>
      {comment.mapping ? (
        <div data-testid="review-comment-mapping" className="small">
          <div>
            第 {comment.mapping.version_no} 版 · {comment.mapping.section || "未标注章节"} · 第{" "}
            {(comment.mapping.start_paragraph ?? 0) + 1}–
            {(comment.mapping.end_paragraph ?? 0) + 1} 段
            {comment.mapping.stale && <strong> · 映射版本已过时，请核对</strong>}
          </div>
          <div>原文引用：「{comment.mapping.quote}」</div>
        </div>
      ) : (
        <p className="muted small">还没有映射到具体修改段落。</p>
      )}
      {comment.reject_reason && <p className="small">驳回原因：{comment.reject_reason}</p>}
      {canWrite && (
        <div className="stack">
          {!comment.mapping && (
            <div className="row">
              <label>
                版本
                <select value={versionNo} onChange={(event) => setVersionNo(Number(event.target.value))}>
                  {versions.map((number) => (
                    <option key={number} value={number}>
                      第 {number} 版
                    </option>
                  ))}
                </select>
              </label>
              <label>
                字段
                <select value={field} onChange={(event) => setField(event.target.value as "outline" | "draft")}>
                  <option value="draft">草稿</option>
                  <option value="outline">大纲</option>
                </select>
              </label>
              <label>
                逐字引文
                <input
                  value={quote}
                  maxLength={2000}
                  onChange={(event) => setQuote(event.target.value)}
                  placeholder="从所选版本复制一段原文"
                />
              </label>
              <label>
                章节（可选）
                <input
                  value={section}
                  maxLength={200}
                  onChange={(event) => setSection(event.target.value)}
                />
              </label>
              <button
                type="button"
                disabled={busy || mapping === null}
                onClick={() => mapping && void patch({ mapping })}
              >
                保存映射
              </button>
              <button type="button" disabled={busy} onClick={() => void suggest()}>
                AI 建议
              </button>
            </div>
          )}
          {suggestion && (
            <div data-testid="ai-mapping-suggestions" className="stack">
              <p className="small">
                AI 建议（服务端已逐字核对；请再人工确认）
                {suggestion.dropped > 0 && ` · 丢弃 ${suggestion.dropped} 条无法核对的候选`}
              </p>
              {suggestion.suggestions.length === 0 && <p className="muted small">没有可用候选。</p>}
              <ul>
                {suggestion.suggestions.map((candidate) => (
                  <li key={`${candidate.field}:${candidate.start}`}>
                    <div>
                      第 {candidate.version_no} 版 · {candidate.section || "未标注章节"} · 「
                      {candidate.quote}」
                    </div>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void patch({
                          mapping: {
                            evidence_kind: "manuscript",
                            version_no: candidate.version_no,
                            field: candidate.field,
                            quote: candidate.quote,
                            section: candidate.section,
                          },
                          mapping_origin: "ai",
                        })
                      }
                    >
                      采用这条 AI 建议
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <div className="row">
            {comment.status !== "addressed" && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void patch({ status: "addressed" })}
              >
                标记已处理
              </button>
            )}
            {comment.status !== "rejected" && (
              <>
                <label>
                  驳回原因
                  <input
                    value={reason}
                    maxLength={500}
                    onChange={(event) => setReason(event.target.value)}
                  />
                </label>
                <button
                  type="button"
                  disabled={busy || !reason.trim()}
                  onClick={() => void patch({ status: "rejected", reject_reason: reason })}
                >
                  驳回
                </button>
              </>
            )}
            {comment.status !== "open" && (
              <button type="button" disabled={busy} onClick={() => void patch({ status: "open" })}>
                重新打开
              </button>
            )}
          </div>
        </div>
      )}
      {error && <ErrorNotice error={error} />}
    </li>
  );
}

function CommentsPanel({
  base,
  versions,
  canWrite,
  refreshKey,
}: {
  base: string;
  versions: number[];
  canWrite: boolean;
  refreshKey: number;
}) {
  const comments = useResource(
    () => api<ReviewCommentsPage>(base),
    `${base}:${refreshKey}`,
  );
  const [body, setBody] = useState("");
  const [severity, setSeverity] = useState<ReviewCommentSeverity>("major");
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(base, "POST", { body, severity });
      setBody("");
      await comments.reload();
    } catch (problem) {
      setError(failure(problem));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      <h5>审稿意见与修改映射</h5>
      {canWrite && (
        <form className="stack" onSubmit={submit} data-testid="review-comment-form">
          <label>
            逐字意见
            <textarea
              value={body}
              maxLength={4000}
              required
              rows={3}
              onChange={(event) => setBody(event.target.value)}
            />
          </label>
          <label>
            严重程度
            <select
              value={severity}
              onChange={(event) => setSeverity(event.target.value as ReviewCommentSeverity)}
            >
              <option value="minor">次要</option>
              <option value="major">重要</option>
              <option value="critical">关键</option>
            </select>
          </label>
          <button type="submit" disabled={busy || !body.trim()}>
            登记审稿意见
          </button>
          {error && <ErrorNotice error={error} />}
        </form>
      )}
      {comments.loading && <Loading label="加载审稿意见…" />}
      {comments.error && <ErrorNotice error={comments.error} onRetry={comments.reload} />}
      {comments.data && comments.data.items.length === 0 && (
        <p className="muted" data-testid="review-comment-empty">
          还没有审稿意见。
        </p>
      )}
      <ul>
        {comments.data?.items.map((comment) => (
          <CommentRow
            key={`${comment.id}:${comment.version}`}
            base={base}
            comment={comment}
            versions={versions}
            canWrite={canWrite}
            onChanged={comments.reload}
          />
        ))}
      </ul>
    </div>
  );
}

function ResponseLetterPanel({
  base,
  canWrite,
  refreshKey,
}: {
  base: string;
  canWrite: boolean;
  refreshKey: number;
}) {
  const [letter, setLetter] = useState<ResponseLetter | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  async function load() {
    setBusy(true);
    setError(null);
    try {
      setLetter(await api<ResponseLetter>(`${base}/response-letter`));
    } catch (problem) {
      setError(failure(problem));
    } finally {
      setBusy(false);
    }
  }

  async function download() {
    setBusy(true);
    setError(null);
    try {
      const { blob } = await fetchFile(`${base}/response-letter?format=markdown`);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "submission-response.md";
      document.body.append(link);
      try {
        link.click();
      } finally {
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
    } catch (problem) {
      setError(failure(problem));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack" data-testid="response-letter" key={refreshKey}>
      <h5>回复信预览</h5>
      <div className="row">
        <button type="button" disabled={busy} onClick={() => void load()}>
          {busy ? "正在组装" : "生成回复信预览"}
        </button>
        {canWrite && letter && (
          <button type="button" disabled={busy} onClick={() => void download()}>
            下载 Markdown
          </button>
        )}
      </div>
      {error && <ErrorNotice error={error} />}
      {!letter && <p className="muted small">回复信只组装已处理和有原因的驳回意见，不包含录用状态。</p>}
      {letter && (
        <div className="stack">
          <p className="small">
            已处理 {letter.addressed} · 已驳回 {letter.rejected} · 待处理 {letter.pending}
          </p>
          {letter.items.length === 0 && (
            <p className="muted" data-testid="response-letter-empty">
              没有可组装的已处理或已驳回意见。
            </p>
          )}
          <pre data-testid="response-letter-preview" style={{ whiteSpace: "pre-wrap" }}>
            {letter.markdown}
          </pre>
        </div>
      )}
    </div>
  );
}

export function SubmissionWorkflow({
  projectId,
  manuscriptId,
  latestVersion,
  versions,
  canWrite,
}: {
  projectId: string;
  manuscriptId: string;
  latestVersion: number;
  versions: number[];
  canWrite: boolean;
}) {
  const base = targetsUrl(projectId, manuscriptId);
  const PAGE = 100;
  const [offset, setOffset] = useState(0);
  const [targetItems, setTargetItems] = useState<SubmissionTarget[]>([]);
  const targets = useResource(
    () => api<SubmissionTargetsPage>(`${base}?limit=${PAGE}&offset=${offset}`),
    `${base}:${offset}`,
  );
  useEffect(() => {
    if (!targets.data) return;
    setTargetItems((previous) => {
      if (offset === 0) return targets.data!.items;
      const seen = new Set(previous.map((item) => item.id));
      return [...previous, ...targets.data!.items.filter((item) => !seen.has(item.id))];
    });
  }, [targets.data, offset]);
  useEffect(() => {
    setOffset(0);
  }, [base]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [editing, setEditing] = useState(false);
  const [draftRequirements, setDraftRequirements] = useState<SubmissionRequirement[]>([]);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  const selected: SubmissionTarget | null =
    targetItems.find((item) => item.id === selectedId) ?? targetItems[0] ?? null;
  const targetId = selected?.id ?? "";

  async function changed() {
    setRefresh((value) => value + 1);
    // A new or edited target may sort onto the first page.
    if (offset === 0) await targets.reload();
    else setOffset(0);
  }

  function editRequirements(target: SubmissionTarget) {
    setDraftRequirements(target.requirements);
    setEditing(true);
  }

  async function saveRequirements(target: SubmissionTarget) {
    setBusy(true);
    setError(null);
    try {
      await sendJson(`${base}/${target.id}`, "PATCH", {
        expected_version: target.version,
        requirements: draftRequirements,
      });
      setEditing(false);
      await changed();
    } catch (problem) {
      setError(failure(problem));
    } finally {
      setBusy(false);
    }
  }

  async function changeStatus(target: SubmissionTarget, status: string) {
    setBusy(true);
    setError(null);
    try {
      await sendJson(`${base}/${target.id}`, "PATCH", {
        expected_version: target.version,
        status,
      });
      await changed();
    } catch (problem) {
      setError(failure(problem));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label="投稿与审稿回复" className="stack" data-testid="submission-workflow">
      <h4>投稿与审稿回复</h4>
      {targets.loading && <Loading label="加载投稿目标…" />}
      {targets.error && <ErrorNotice error={targets.error} onRetry={targets.reload} />}
      {targets.data && targetItems.length === 0 && (
        <p className="muted" data-testid="submission-target-empty">
          还没有投稿目标。要求由人工录入，系统不会抓取会议网站或猜测未知要求。
        </p>
      )}
      {targets.data && targetItems.length > 0 && (
        <div className="row">
          <label>
            打开投稿目标
            <select
              value={targetId}
              onChange={(event) => {
                setSelectedId(event.target.value);
                setEditing(false);
              }}
            >
              {targetItems.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.venue}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}
      {selected && (
        <div className="stack" data-testid="submission-target">
          <div className="row">
            <strong data-testid="submission-target-venue">{selected.venue}</strong>
            <span className="muted">
              {toMeetingLocalInput(selected.deadline_at, selected.timezone)} · {selected.timezone}
            </span>
            <span className="badge">{TARGET_STATUS_LABEL[selected.status]}</span>
            {selected.task_title && <span className="small">任务：{selected.task_title}</span>}
          </div>
          {canWrite && (
            <div className="row">
              <label>
                目标状态
                <select
                  value={selected.status}
                  disabled={busy}
                  onChange={(event) => void changeStatus(selected, event.target.value)}
                >
                  <option value="preparing">准备中</option>
                  <option value="submitted">已提交</option>
                  <option value="closed">已关闭</option>
                </select>
              </label>
              {!editing && (
                <button type="button" onClick={() => editRequirements(selected)}>
                  编辑投稿要求
                </button>
              )}
            </div>
          )}
          {editing ? (
            <div className="stack">
              <RequirementEditor
                value={draftRequirements}
                onChange={setDraftRequirements}
                disabled={busy}
              />
              <div className="row">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void saveRequirements(selected)}
                  data-testid="submission-requirements-save"
                >
                  保存投稿要求
                </button>
                <button type="button" disabled={busy} onClick={() => setEditing(false)}>
                  取消
                </button>
              </div>
            </div>
          ) : (
            <div>
              <h5>要求清单</h5>
              {selected.requirements.length === 0 ? (
                <p className="muted small">没有录入要求；检查结果会是 0 项。</p>
              ) : (
                <ul>
                  {selected.requirements.map((item) => (
                    <li key={item.key} data-testid="submission-requirement">
                      {KIND_LABEL[item.kind]} · {item.label} · {requirementText(item)}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          <AttemptPanel
            key={`attempts:${selected.id}:${latestVersion}`}
            base={base}
            target={selected}
            versions={versions}
            latestVersion={latestVersion}
            canWrite={canWrite}
            onChanged={async () => setRefresh((value) => value + 1)}
          />
          <CommentsPanel
            base={`${base}/${selected.id}/review-comments`}
            versions={[...new Set([latestVersion, ...versions])]}
            canWrite={canWrite}
            refreshKey={refresh}
          />
          <ResponseLetterPanel
            key={`${selected.id}:${refresh}`}
            base={`${base}/${selected.id}`}
            canWrite={canWrite}
            refreshKey={refresh}
          />
        </div>
      )}
      {targets.data && targets.data.total > targetItems.length && (
        <div className="row small" data-testid="submission-targets-truncated">
          <span className="muted">
            已显示 {targetItems.length} / {targets.data.total} 个投稿目标。
          </span>
          <button
            type="button"
            data-testid="submission-targets-load-more"
            disabled={targets.loading}
            onClick={() => setOffset(targetItems.length)}
          >
            {targets.loading ? "加载中…" : "加载更多"}
          </button>
        </div>
      )}
      {error && <ErrorNotice error={error} />}
      {canWrite && <TargetForm base={base} onSaved={changed} />}
    </section>
  );
}
