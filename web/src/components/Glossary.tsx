"use client";

import { type FormEvent, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { GlossaryLanguage, GlossaryPage, GlossaryTerm } from "@/lib/types";
import { useResource } from "@/lib/useResource";

function TermRow({
  term,
  projectId,
  canWrite,
  onChanged,
}: {
  term: GlossaryTerm;
  projectId: string;
  canWrite: boolean;
  onChanged: () => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const url = `/projects/${projectId}/glossary/${term.id}`;

  async function send(
    method: "PATCH" | "DELETE",
    body?: Record<string, unknown>,
  ): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      await sendJson(url, method, body);
      await onChanged();
      return true;
    } catch (failure) {
      setError(failure as ApiFailure);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (await send("PATCH", { target: draft })) {
      setEditing(false);
    }
  }

  async function remove() {
    if (window.confirm(`删除术语「${term.source}」？用到它的译文会标为过时。`)) {
      await send("DELETE");
    }
  }

  return (
    <li className="list-item" data-testid="glossary-term">
      {editing ? (
        <form className="row" onSubmit={(event) => void save(event)}>
          <span className="note-body">{term.source} →</span>
          <input
            aria-label="译法"
            data-testid="glossary-edit-target"
            value={draft}
            maxLength={200}
            required
            disabled={busy}
            onChange={(event) => setDraft(event.target.value)}
          />
          <button
            className="primary"
            data-testid="glossary-save"
            disabled={busy || draft.trim() === ""}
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
        </form>
      ) : (
        <div className="row">
          <span className="note-body" data-testid="glossary-term-source">
            {term.source}
          </span>
          <span className="muted">→</span>
          <strong className="note-body" data-testid="glossary-term-target">
            {term.target}
          </strong>
        </div>
      )}
      {error && <ErrorNotice error={error} />}
      {canWrite && !editing && (
        <div className="row">
          <button
            disabled={busy}
            data-testid="glossary-edit"
            onClick={() => {
              setDraft(term.target);
              setEditing(true);
            }}
          >
            改译法
          </button>
          <button
            className="danger"
            disabled={busy}
            data-testid="glossary-delete"
            onClick={() => void remove()}
          >
            删除
          </button>
        </div>
      )}
    </li>
  );
}

/** Fixed wordings the translator must use. Changing one marks the translations that contain
 * the term as out of date; they are re-translated only when someone asks. */
export function Glossary({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const [language, setLanguage] = useState<GlossaryLanguage>("zh");
  const page = useResource(
    () => api<GlossaryPage>(`/projects/${projectId}/glossary?language=${language}`),
    `${projectId}:${language}`,
  );
  const [source, setSource] = useState("");
  const [target, setTarget] = useState("");
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/glossary`, "POST", { language, source, target });
      setSource("");
      setTarget("");
      await page.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const items = page.data?.items ?? [];

  return (
    <section className="panel" id="glossary" data-testid="glossary-panel">
      <h2>翻译术语表</h2>
      <p className="muted small">
        翻译时，原文里出现的术语按这里的译法翻译（不区分大小写）。改动后，用到它的译文会标为过时，在阅读页重新翻译即可。
      </p>
      <select
        aria-label="术语表语言"
        data-testid="glossary-language"
        value={language}
        onChange={(event) => {
          setError(null);
          setLanguage(event.target.value as GlossaryLanguage);
        }}
        style={{ width: "auto" }}
      >
        <option value="zh">译成中文</option>
        <option value="en">译成英文</option>
      </select>
      {canWrite && (
        <form className="row" data-testid="glossary-form" onSubmit={(event) => void create(event)}>
          <input
            aria-label="原文"
            placeholder="原文，如 leaf blight"
            data-testid="glossary-source"
            value={source}
            maxLength={200}
            required
            disabled={busy}
            onChange={(event) => setSource(event.target.value)}
          />
          <input
            aria-label="译法"
            placeholder="译法，如 叶枯病"
            data-testid="glossary-target"
            value={target}
            maxLength={200}
            required
            disabled={busy}
            onChange={(event) => setTarget(event.target.value)}
          />
          <button
            className="primary"
            data-testid="glossary-add"
            disabled={busy || source.trim() === "" || target.trim() === ""}
          >
            添加
          </button>
        </form>
      )}
      {error && <ErrorNotice error={error} />}
      {page.loading && <Loading />}
      {page.error && <ErrorNotice error={page.error} onRetry={page.reload} />}
      {page.data && items.length === 0 && (
        <div className="empty" data-testid="glossary-empty">
          还没有术语。
        </div>
      )}
      {page.data && items.length > 0 && (
        <ul className="list">
          {items.map((term) => (
            <TermRow
              key={term.id}
              term={term}
              projectId={projectId}
              canWrite={canWrite}
              onChanged={page.reload}
            />
          ))}
        </ul>
      )}
    </section>
  );
}
