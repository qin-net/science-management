"use client";

import { type FormEvent, useState } from "react";

import { ErrorNotice } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { Memory, MemoriesPage, MemoryInferResult, MemoryKind } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const KIND_LABELS: Record<MemoryKind, string> = { direction: "研究方向", preference: "偏好" };

function MemoryItem({
  memory,
  onChanged,
  onError,
}: {
  memory: Memory;
  onChanged: () => Promise<void>;
  onError: (failure: ApiFailure | null) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(memory.text);
  const [kind, setKind] = useState<MemoryKind>(memory.kind);

  async function patch(body: { text?: string; kind?: MemoryKind }) {
    onError(null);
    try {
      await sendJson(`/memories/${memory.id}`, "PATCH", {
        ...body,
        expected_version: memory.version,
      });
      setEditing(false);
      await onChanged();
    } catch (failure) {
      onError(failure as ApiFailure);
    }
  }

  async function remove() {
    onError(null);
    try {
      await sendJson(`/memories/${memory.id}`, "DELETE");
      await onChanged();
    } catch (failure) {
      onError(failure as ApiFailure);
    }
  }

  function save(event: FormEvent) {
    event.preventDefault();
    void patch({ text, kind });
  }

  const inferred = memory.origin === "inferred";

  return (
    <li className="list-item" data-testid="memory-item" data-origin={memory.origin}>
      {editing ? (
        <form className="row" onSubmit={save}>
          <select
            aria-label="类型"
            data-testid="memory-edit-kind"
            style={{ width: 120 }}
            value={kind}
            onChange={(event) => setKind(event.target.value as MemoryKind)}
          >
            <option value="direction">研究方向</option>
            <option value="preference">偏好</option>
          </select>
          <input
            aria-label="记忆内容"
            data-testid="memory-edit-text"
            required
            maxLength={500}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
          <button className="primary" data-testid="memory-save">
            保存
          </button>
          <button type="button" onClick={() => setEditing(false)}>
            取消
          </button>
        </form>
      ) : (
        <div className="row">
          <span
            className={`badge ${inferred ? "queued" : "succeeded"}`}
            data-testid="memory-origin"
          >
            {inferred ? "AI 推断" : "我说的"}
          </span>
          <span className="note-body" data-testid="memory-text">
            {memory.text}
          </span>
        </div>
      )}
      {inferred && memory.basis.length > 0 && (
        <span className="muted small" data-testid="memory-basis">
          依据：{memory.basis.map((item) => item.name).join("、")}
        </span>
      )}
      {!editing && (
        <div className="row">
          {inferred && (
            <button type="button" data-testid="memory-confirm" onClick={() => void patch({})}>
              确认
            </button>
          )}
          <button
            type="button"
            data-testid="memory-edit"
            onClick={() => {
              setText(memory.text);
              setKind(memory.kind);
              setEditing(true);
            }}
          >
            编辑
          </button>
          <button
            type="button"
            className="danger"
            data-testid="memory-delete"
            onClick={() => void remove()}
          >
            删除
          </button>
        </div>
      )}
    </li>
  );
}

/** The signed-in user's own directions and preferences (specs/017). Private to them; the model
 * may propose entries from the workspace's projects, marked as inferred until the user edits or
 * confirms them. */
export function Memories({ workspaceId }: { workspaceId: string }) {
  const page = useResource(() => api<MemoriesPage>("/memories"), "memories");
  const [kind, setKind] = useState<MemoryKind>("direction");
  const [text, setText] = useState("");
  const [error, setError] = useState<ApiFailure | null>(null);
  const [inferring, setInferring] = useState(false);
  const [saving, setSaving] = useState(false);
  const [outcome, setOutcome] = useState<{ added: number; dropped: number } | null>(null);

  async function create(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await sendJson("/memories", "POST", { kind, text });
      setText("");
      await page.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setSaving(false);
    }
  }

  async function infer() {
    setInferring(true);
    setError(null);
    setOutcome(null);
    try {
      const result = await sendJson<MemoryInferResult>("/memories/infer", "POST", {
        workspace_id: workspaceId,
      });
      setOutcome({ added: result.added.length, dropped: result.dropped });
      await page.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setInferring(false);
    }
  }

  const items = page.data?.items ?? [];

  return (
    <section className="panel" data-testid="memories">
      <h2>我的研究记忆</h2>
      <p className="muted small" data-testid="memory-privacy">
        只有你自己能看到。用一句话描述要找的文献时，这些记忆会一起发给
        Anthropic，帮模型补足描述没说清的地方。
      </p>
      {page.error && <ErrorNotice error={page.error} onRetry={page.reload} />}
      {(["direction", "preference"] as const).map((group) => {
        const entries = items.filter((item) => item.kind === group);
        return (
          <div className="stack" key={group} data-testid={`memory-group-${group}`}>
            <strong className="small">{KIND_LABELS[group]}</strong>
            {entries.length === 0 ? (
              <span className="muted small">还没有。</span>
            ) : (
              <ul className="list">
                {entries.map((memory) => (
                  <MemoryItem
                    key={`${memory.id}-${memory.version}`}
                    memory={memory}
                    onChanged={page.reload}
                    onError={setError}
                  />
                ))}
              </ul>
            )}
          </div>
        );
      })}
      <form className="row" data-testid="memory-form" onSubmit={(event) => void create(event)}>
        <select
          aria-label="类型"
          data-testid="memory-kind"
          style={{ width: 120 }}
          value={kind}
          onChange={(event) => setKind(event.target.value as MemoryKind)}
        >
          <option value="direction">研究方向</option>
          <option value="preference">偏好</option>
        </select>
        <input
          aria-label="新记忆"
          data-testid="memory-text-input"
          required
          maxLength={500}
          value={text}
          placeholder="如：只看近五年的英文论文"
          onChange={(event) => setText(event.target.value)}
        />
        <button className="primary" data-testid="memory-add" disabled={saving}>
          添加
        </button>
      </form>
      <div className="stack">
        <span className="muted small">
          推断会把当前工作区进行中项目的名称、目标、背景和你已有的记忆发给
          Anthropic；推断出的条目直接加入列表，标为「AI 推断」，可以确认、编辑或删除。
        </span>
        <div className="row">
          <button
            type="button"
            data-testid="memory-infer"
            disabled={inferring}
            onClick={() => void infer()}
          >
            {inferring ? "推断中…" : "根据当前工作区的项目推断"}
          </button>
          {outcome && (
            <span className="muted small" data-testid="memory-outcome">
              新增 {outcome.added} 条，舍弃 {outcome.dropped} 条。
            </span>
          )}
        </div>
      </div>
      {error && (
        <div data-testid="memory-error">
          <ErrorNotice error={error} />
        </div>
      )}
    </section>
  );
}
