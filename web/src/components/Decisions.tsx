"use client";

import { type FormEvent, useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type {
  Decision,
  DecisionsPage,
  DecisionStatus,
  RemindersPage,
} from "@/lib/types";
import { type Resource, useResource } from "@/lib/useResource";

const STATUS_LABELS: Record<DecisionStatus, string> = {
  open: "现行",
  superseded: "已被取代",
  revisit: "需复查",
};

const STATUSES = Object.keys(STATUS_LABELS) as DecisionStatus[];

// The list endpoint accepts offset/limit; the server also caps limit at 500.
const PAGE_SIZE = 50;
const MAX_LIMIT = 500;

type Fields = {
  title: string;
  decision: string;
  rationale: string;
  alternatives: string;
  status: DecisionStatus;
  decided: string;
  review: string;
};

const EMPTY: Fields = {
  title: "",
  decision: "",
  rationale: "",
  alternatives: "",
  status: "open",
  decided: "",
  review: "",
};

const pad = (value: number) => String(value).padStart(2, "0");

/** UTC instant -> the browser's local `datetime-local` text. */
function toLocalInput(iso: string | null): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`;
}

/** `datetime-local` text, read in the browser zone -> UTC ISO; null when blank. */
function fromLocalInput(local: string): string | null {
  if (!local) return null;
  const date = new Date(local);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

function fieldsOf(item: Decision): Fields {
  return {
    title: item.title,
    decision: item.decision,
    rationale: item.rationale,
    alternatives: item.alternatives,
    status: item.status,
    decided: toLocalInput(item.decided_at),
    review: toLocalInput(item.review_at),
  };
}

function createBody(draft: Fields) {
  return {
    title: draft.title,
    decision: draft.decision,
    rationale: draft.rationale,
    alternatives: draft.alternatives,
    status: draft.status,
    ...(draft.decided ? { decided_at: fromLocalInput(draft.decided) } : {}),
    review_at: fromLocalInput(draft.review),
  };
}

function patchBody(draft: Fields, expectedVersion: number) {
  return {
    expected_version: expectedVersion,
    title: draft.title,
    decision: draft.decision,
    rationale: draft.rationale,
    alternatives: draft.alternatives,
    status: draft.status,
    ...(draft.decided ? { decided_at: fromLocalInput(draft.decided) } : {}),
    review_at: fromLocalInput(draft.review),
  };
}

function FieldInputs({
  value,
  onChange,
  disabled,
}: {
  value: Fields;
  onChange: (next: Fields) => void;
  disabled: boolean;
}) {
  const set = <K extends keyof Fields>(key: K, next: Fields[K]) =>
    onChange({ ...value, [key]: next });
  return (
    <>
      <label>
        决策标题
        <input
          data-testid="decision-title-input"
          value={value.title}
          maxLength={200}
          required
          disabled={disabled}
          onChange={(event) => set("title", event.target.value)}
        />
      </label>
      <label>
        决定
        <textarea
          data-testid="decision-text-input"
          value={value.decision}
          maxLength={5000}
          required
          rows={3}
          disabled={disabled}
          onChange={(event) => set("decision", event.target.value)}
        />
      </label>
      <label>
        理由（可选）
        <textarea
          data-testid="decision-rationale-input"
          value={value.rationale}
          maxLength={5000}
          rows={2}
          disabled={disabled}
          onChange={(event) => set("rationale", event.target.value)}
        />
      </label>
      <label>
        考虑过的替代方案（可选）
        <textarea
          data-testid="decision-alternatives-input"
          value={value.alternatives}
          maxLength={5000}
          rows={2}
          disabled={disabled}
          onChange={(event) => set("alternatives", event.target.value)}
        />
      </label>
      <div className="row">
        <label>
          状态
          <select
            data-testid="decision-status-input"
            value={value.status}
            disabled={disabled}
            onChange={(event) => set("status", event.target.value as DecisionStatus)}
          >
            {STATUSES.map((status) => (
              <option key={status} value={status}>
                {STATUS_LABELS[status]}
              </option>
            ))}
          </select>
        </label>
        <label>
          决定时间（可选，默认现在）
          <input
            data-testid="decision-decided-input"
            type="datetime-local"
            value={value.decided}
            disabled={disabled}
            onChange={(event) => set("decided", event.target.value)}
          />
        </label>
        <label>
          复查时间（可选）
          <input
            data-testid="decision-review-input"
            type="datetime-local"
            value={value.review}
            disabled={disabled}
            onChange={(event) => set("review", event.target.value)}
          />
        </label>
      </div>
    </>
  );
}

function Reminders({ page }: { page: Resource<RemindersPage> }) {
  return (
    <div className="stack" data-testid="decision-reminders">
      <h3>长期提醒</h3>
      <p className="muted small">只列出复查时间已到或 30 天内到期的现行/需复查决策。</p>
      {page.loading && <Loading />}
      {page.error && <ErrorNotice error={page.error} onRetry={page.reload} />}
      {page.data && page.data.items.length === 0 && (
        <div className="empty" data-testid="decision-reminders-empty">
          没有到期的复查提醒。
        </div>
      )}
      {page.data && page.data.items.length > 0 && (
        <ul className="list">
          {page.data.items.map((item) => (
            <li className="list-item" key={item.id} data-testid="decision-reminder">
              <div className="row">
                <span className={`badge ${item.due ? "failed" : "queued"}`}>
                  {item.due ? "已到期" : "即将到期"}
                </span>
                <a href={`#decision-${item.id}`} data-testid="decision-reminder-title">
                  {item.title}
                </a>
              </div>
              <span className="muted small" data-testid="decision-reminder-review">
                复查时间 {item.review_at ? formatTime(item.review_at) : "未设置"}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function DecisionItem({
  decision,
  projectId,
  onChanged,
}: {
  decision: Decision;
  projectId: string;
  onChanged: () => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Fields>(EMPTY);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const url = `/projects/${projectId}/decisions/${decision.id}`;

  async function send(method: "PATCH" | "DELETE", payload?: Record<string, unknown>) {
    setBusy(true);
    setError(null);
    try {
      await sendJson(url, method, payload);
      await onChanged();
      return true;
    } catch (failure) {
      // Keep the draft: a conflict must not cost the user what they typed.
      setError(failure as ApiFailure);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (await send("PATCH", patchBody(draft, decision.version))) {
      setEditing(false);
    }
  }

  async function markReviewed() {
    await send("PATCH", {
      expected_version: decision.version,
      review_at: null,
      status: "open",
    });
  }

  return (
    <li
      className="list-item"
      id={`decision-${decision.id}`}
      data-testid="decision-item"
      data-status={decision.status}
    >
      {editing ? (
        <form className="stack" onSubmit={(event) => void save(event)}>
          <FieldInputs value={draft} onChange={setDraft} disabled={busy} />
          <div className="row">
            <button
              className="primary"
              data-testid="decision-save"
              disabled={busy || draft.title.trim() === "" || draft.decision.trim() === ""}
            >
              保存
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setEditing(false);
                setError(null);
              }}
            >
              取消
            </button>
          </div>
        </form>
      ) : (
        <>
          <div className="row">
            <span className="badge succeeded" data-testid="decision-status">
              {STATUS_LABELS[decision.status]}
            </span>
            <strong data-testid="decision-title">{decision.title}</strong>
            {decision.due && (
              <span className="badge failed" data-testid="decision-due">
                已到期
              </span>
            )}
          </div>
          <p
            className="note-body"
            data-testid="decision-body"
            style={{ whiteSpace: "pre-wrap" }}
          >
            {decision.decision}
          </p>
          {decision.rationale && (
            <p className="muted small" data-testid="decision-rationale">
              理由：{decision.rationale}
            </p>
          )}
          {decision.alternatives && (
            <p className="muted small" data-testid="decision-alternatives">
              替代方案：{decision.alternatives}
            </p>
          )}
          <div className="row">
            <span className="muted small" data-testid="decision-decided">
              决定于 {formatTime(decision.decided_at)}
            </span>
            <span className="muted small" data-testid="decision-review">
              复查 {decision.review_at ? formatTime(decision.review_at) : "未设置"}
            </span>
          </div>
        </>
      )}
      {error && <ErrorNotice error={error} />}
      {decision.editable && !editing && (
        <div className="row">
          {decision.review_at && decision.status !== "superseded" && (
            <button
              data-testid="decision-mark-reviewed"
              disabled={busy}
              onClick={() => void markReviewed()}
            >
              标记已复习
            </button>
          )}
          <button
            data-testid="decision-edit"
            disabled={busy}
            onClick={() => {
              setDraft(fieldsOf(decision));
              setEditing(true);
            }}
          >
            编辑
          </button>
          {decision.deletable && (
            <button
              className="danger"
              data-testid="decision-delete"
              disabled={busy}
              onClick={() => {
                if (window.confirm("删除这条决策记录？此操作不可恢复。")) {
                  void send("DELETE");
                }
              }}
            >
              删除
            </button>
          )}
        </div>
      )}
    </li>
  );
}

/** Decisions, their review dates and reminders (specs BRAIN-10). Reminders come from a query;
 * nothing is sent as a notification. */
export function Decisions({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  // Load more grows the limit from the first page; the server keeps the sort order, so the
  // previously visible rows stay first and mutations reload the same window.
  const [limit, setLimit] = useState(PAGE_SIZE);
  const decisions = useResource(
    () => api<DecisionsPage>(`/projects/${projectId}/decisions?offset=0&limit=${limit}`),
    `${projectId}:${canWrite}:${limit}`,
  );
  const reminders = useResource(
    () => api<RemindersPage>(`/projects/${projectId}/decisions/reminders?horizon_days=30`),
    `${projectId}:${canWrite}`,
  );
  const [draft, setDraft] = useState<Fields>(EMPTY);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  async function reload() {
    await Promise.all([decisions.reload(), reminders.reload()]);
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/decisions`, "POST", createBody(draft));
      setDraft(EMPTY);
      await reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const items = decisions.data?.items ?? [];

  return (
    <section className="panel" id="project-decisions" data-testid="decisions-panel">
      <h2>决策与长期提醒</h2>
      <p className="muted small">
        记录决定、理由和考虑过的替代方案；复查时间只生成页面提醒，不会自动发送通知。
      </p>
      <Reminders page={reminders} />
      {canWrite && (
        <form
          className="stack"
          data-testid="decision-form"
          onSubmit={(event) => void create(event)}
        >
          <h3>记录决策</h3>
          <FieldInputs value={draft} onChange={setDraft} disabled={busy} />
          <div>
            <button
              className="primary"
              data-testid="decision-add"
              disabled={busy || draft.title.trim() === "" || draft.decision.trim() === ""}
            >
              保存决策
            </button>
          </div>
        </form>
      )}
      {error && <ErrorNotice error={error} />}
      {decisions.loading && <Loading />}
      {decisions.error && (
        <ErrorNotice error={decisions.error} onRetry={decisions.reload} />
      )}
      {decisions.data && items.length === 0 && (
        <div className="empty" data-testid="decisions-empty">
          还没有决策记录。
        </div>
      )}
      {items.length > 0 && (
        <ul className="list">
          {items.map((decision) => (
            <DecisionItem
              key={`${decision.id}-${decision.version}`}
              decision={decision}
              projectId={projectId}
              onChanged={reload}
            />
          ))}
        </ul>
      )}
      {decisions.data && items.length < decisions.data.total && (
        <div className="row" data-testid="decisions-pagination">
          <span className="muted small" data-testid="decisions-count">
            已显示 {items.length} / {decisions.data.total} 条
          </span>
          {limit < MAX_LIMIT ? (
            <button
              type="button"
              data-testid="decisions-load-more"
              disabled={decisions.loading}
              onClick={() => setLimit((value) => Math.min(MAX_LIMIT, value + PAGE_SIZE))}
            >
              加载更多
            </button>
          ) : (
            <span className="muted small" data-testid="decisions-truncated">
              单次最多显示 {MAX_LIMIT} 条，其余决策未显示。
            </span>
          )}
        </div>
      )}
    </section>
  );
}
