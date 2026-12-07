"use client";

import { type FormEvent, useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type {
  ProjectMemory,
  ProjectMemoriesPage,
  ProjectMemoryKind,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const KIND_LABELS: Record<ProjectMemoryKind, string> = {
  fact: "事实",
  context: "背景",
  preference: "偏好",
  constraint: "约束",
};

const KINDS = Object.keys(KIND_LABELS) as ProjectMemoryKind[];

// The list endpoint accepts offset/limit; the server also caps limit at 500.
const PAGE_SIZE = 100;
const MAX_LIMIT = 500;

type Fields = { kind: ProjectMemoryKind; title: string; body: string };

const EMPTY: Fields = { kind: "fact", title: "", body: "" };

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
        类别
        <select
          data-testid="project-memory-kind"
          value={value.kind}
          disabled={disabled}
          onChange={(event) => set("kind", event.target.value as ProjectMemoryKind)}
        >
          {KINDS.map((kind) => (
            <option key={kind} value={kind}>
              {KIND_LABELS[kind]}
            </option>
          ))}
        </select>
      </label>
      <label>
        标题
        <input
          data-testid="project-memory-title"
          value={value.title}
          maxLength={200}
          required
          disabled={disabled}
          onChange={(event) => set("title", event.target.value)}
        />
      </label>
      <label>
        正文
        <textarea
          data-testid="project-memory-body"
          value={value.body}
          maxLength={5000}
          required
          rows={3}
          disabled={disabled}
          onChange={(event) => set("body", event.target.value)}
        />
      </label>
    </>
  );
}

function MemoryItem({
  memory,
  projectId,
  onChanged,
}: {
  memory: ProjectMemory;
  projectId: string;
  onChanged: () => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Fields>(EMPTY);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const url = `/projects/${projectId}/memories/${memory.id}`;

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
    if (
      await send("PATCH", {
        expected_version: memory.version,
        kind: draft.kind,
        title: draft.title,
        body: draft.body,
      })
    ) {
      setEditing(false);
    }
  }

  return (
    <li
      className="list-item"
      data-testid="project-memory-item"
      data-kind={memory.kind}
    >
      {editing ? (
        <form className="stack" onSubmit={(event) => void save(event)}>
          <FieldInputs value={draft} onChange={setDraft} disabled={busy} />
          <div className="row">
            <button
              className="primary"
              data-testid="project-memory-save"
              disabled={busy || draft.title.trim() === "" || draft.body.trim() === ""}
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
            <span className="badge succeeded" data-testid="project-memory-kind-label">
              {KIND_LABELS[memory.kind]}
            </span>
            <strong className="note-body" data-testid="project-memory-item-title">
              {memory.title}
            </strong>
          </div>
          <p
            className="note-body"
            data-testid="project-memory-item-body"
            style={{ whiteSpace: "pre-wrap" }}
          >
            {memory.body}
          </p>
          <span className="muted small" data-testid="project-memory-updated">
            更新于 {formatTime(memory.updated_at)}
          </span>
        </>
      )}
      {error && <ErrorNotice error={error} />}
      {memory.editable && !editing && (
        <div className="row">
          <button
            data-testid="project-memory-edit"
            disabled={busy}
            onClick={() => {
              setDraft({ kind: memory.kind, title: memory.title, body: memory.body });
              setEditing(true);
            }}
          >
            编辑
          </button>
          {memory.deletable && (
            <button
              className="danger"
              data-testid="project-memory-delete"
              disabled={busy}
              onClick={() => {
                if (window.confirm("删除这条项目记忆？此操作不可恢复。")) {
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

/** Explicit, project-scoped facts, context, preferences and constraints (specs BRAIN-07).
 * Nothing is inferred or saved automatically; the future AI-context endpoint is read-only. */
export function ProjectMemoryPanel({
  projectId,
  canWrite,
}: {
  projectId: string;
  canWrite: boolean;
}) {
  // canWrite is part of the key: archiving changes every row's editable flag.
  // Load more grows the limit from the first page; the server keeps the sort order, so the
  // previously visible rows stay first and mutations reload the same window.
  const [limit, setLimit] = useState(PAGE_SIZE);
  const page = useResource(
    () => api<ProjectMemoriesPage>(`/projects/${projectId}/memories?offset=0&limit=${limit}`),
    `${projectId}:${canWrite}:${limit}`,
  );
  const [draft, setDraft] = useState<Fields>(EMPTY);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/memories`, "POST", draft);
      setDraft(EMPTY);
      await page.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const items = page.data?.items ?? [];

  return (
    <section className="panel" id="project-memory" data-testid="project-memory">
      <h2>项目记忆</h2>
      <p className="muted small">
        只记录项目成员显式写下的内容，不会从对话或模型输出自动保存。项目内可见。
      </p>
      {canWrite && (
        <form
          className="stack"
          data-testid="project-memory-form"
          onSubmit={(event) => void create(event)}
        >
          <FieldInputs value={draft} onChange={setDraft} disabled={busy} />
          <div>
            <button
              className="primary"
              data-testid="project-memory-add"
              disabled={busy || draft.title.trim() === "" || draft.body.trim() === ""}
            >
              添加记忆
            </button>
          </div>
        </form>
      )}
      {error && <ErrorNotice error={error} />}
      {page.loading && <Loading />}
      {page.error && <ErrorNotice error={page.error} onRetry={page.reload} />}
      {page.data && items.length === 0 && (
        <div className="empty" data-testid="project-memory-empty">
          还没有项目记忆。
        </div>
      )}
      {items.length > 0 && (
        <ul className="list">
          {items.map((memory) => (
            <MemoryItem
              key={`${memory.id}-${memory.version}`}
              memory={memory}
              projectId={projectId}
              onChanged={page.reload}
            />
          ))}
        </ul>
      )}
      {page.data && items.length < page.data.total && (
        <div className="row" data-testid="project-memory-pagination">
          <span className="muted small" data-testid="project-memory-count">
            已显示 {items.length} / {page.data.total} 条
          </span>
          {limit < MAX_LIMIT ? (
            <button
              type="button"
              data-testid="project-memory-load-more"
              disabled={page.loading}
              onClick={() => setLimit((value) => Math.min(MAX_LIMIT, value + PAGE_SIZE))}
            >
              加载更多
            </button>
          ) : (
            <span className="muted small" data-testid="project-memory-truncated">
              单次最多显示 {MAX_LIMIT} 条，其余记忆未显示。
            </span>
          )}
        </div>
      )}
    </section>
  );
}
