"use client";

import Collaboration from "@tiptap/extension-collaboration";
import { EditorContent, useEditor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import { type FormEvent, useEffect, useMemo, useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { codePointRange, markedText } from "@/lib/annotationRange";
import { CollabSession, type CollabTransport } from "@/lib/collabProvider";
import type {
  CollabSnapshot,
  CollabSnapshotPage,
  ManuscriptCommentThread,
  ManuscriptCommentThreadPage,
  User,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

type Field = "title" | "outline" | "draft";
type Selection = { start: number; end: number; text: string };

const FIELD_LABEL: Record<Field, string> = {
  title: "标题",
  outline: "大纲",
  draft: "草稿",
};

const TRANSPORT_LABEL: Record<CollabTransport, string> = {
  connecting: "正在连接协作房间…",
  websocket: "实时协作已连接（WebSocket）",
  polling: "轮询回退（非实时）",
  offline: "协作连接中断，正在重试",
};

function errorOf(failure: unknown): ApiFailure {
  return failure instanceof ApiFailure
    ? failure
    : new ApiFailure(0, "unknown", String(failure));
}

function ThreadCard({
  thread,
  commentsBase,
  canWrite,
  currentUserId,
  onChanged,
  onActive,
  active,
}: {
  thread: ManuscriptCommentThread;
  commentsBase: string;
  canWrite: boolean;
  currentUserId: string | null;
  onChanged: () => Promise<void>;
  onActive: (id: string) => void;
  active: boolean;
}) {
  const [reply, setReply] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      await onChanged();
    } catch (failure) {
      setError(errorOf(failure));
    } finally {
      setBusy(false);
    }
  }

  const closed = thread.status === "resolved";

  return (
    <article
      id={`comment-thread-${thread.id}`}
      className={active ? "comment-thread active" : "comment-thread"}
      data-testid="comment-thread"
      aria-label={`批注：${thread.quote}`}
    >
      <button
        type="button"
        className="quote-button"
        onClick={() => onActive(thread.id)}
        aria-pressed={active}
      >
        “{thread.quote}”
      </button>
      <p className="muted small">
        {thread.created_by_name || "未知作者"} · {formatTime(thread.created_at)} ·{" "}
        {closed ? "已解决" : "未解决"} · 第 {thread.version_no} 版 {FIELD_LABEL[thread.field]}
      </p>
      <ul className="comment-list">
        {thread.comments.map((comment) => (
          <li key={comment.id} data-testid="comment-item">
            <div className="row">
              <strong>{comment.author_name || "未知作者"}</strong>
              <span className="muted small">
                {formatTime(comment.created_at)}
                {comment.edited_at ? " · 已编辑" : ""}
              </span>
            </div>
            {editing === comment.id ? (
              <div className="stack">
                <label>
                  编辑这条批注
                  <textarea
                    value={draft}
                    maxLength={5000}
                    onChange={(event) => setDraft(event.target.value)}
                  />
                </label>
                <div className="row">
                  <button
                    type="button"
                    disabled={busy || !draft.trim()}
                    onClick={() =>
                      void run(async () => {
                        await sendJson(
                          `${commentsBase}/${thread.id}/comments/${comment.id}`,
                          "PATCH",
                          { body: draft, expected_version: comment.version },
                        );
                        setEditing(null);
                      })
                    }
                  >
                    保存修改
                  </button>
                  <button type="button" onClick={() => setEditing(null)}>
                    取消
                  </button>
                </div>
              </div>
            ) : (
              <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{comment.body}</p>
            )}
            {canWrite && !closed && comment.author_id === currentUserId && editing !== comment.id ? (
              <button
                type="button"
                onClick={() => {
                  setEditing(comment.id);
                  setDraft(comment.body);
                }}
              >
                编辑
              </button>
            ) : null}
          </li>
        ))}
      </ul>
      {canWrite ? (
        <div className="row">
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              void run(() =>
                sendJson(`${commentsBase}/${thread.id}`, "PATCH", {
                  status: closed ? "open" : "resolved",
                  expected_version: thread.version,
                }),
              )
            }
          >
            {closed ? "重新打开" : "标记已解决"}
          </button>
        </div>
      ) : null}
      {canWrite && !closed ? (
        <form
          className="stack"
          onSubmit={(event: FormEvent) => {
            event.preventDefault();
            void run(async () => {
              await sendJson(`${commentsBase}/${thread.id}/replies`, "POST", { body: reply });
              setReply("");
            });
          }}
        >
          <label>
            回复这条批注
            <textarea
              value={reply}
              maxLength={5000}
              onChange={(event) => setReply(event.target.value)}
            />
          </label>
          <button type="submit" disabled={busy || !reply.trim()}>
            发送回复
          </button>
        </form>
      ) : null}
      {error && <ErrorNotice error={error} />}
    </article>
  );
}

function CommentsPanel({
  projectId,
  manuscriptId,
  versionNo,
  texts,
  canWrite,
  currentUserId,
}: {
  projectId: string;
  manuscriptId: string;
  versionNo: number;
  texts: Record<Field, string>;
  canWrite: boolean;
  currentUserId: string | null;
}) {
  const base = `/projects/${projectId}/manuscripts/${manuscriptId}/comments`;
  const [field, setField] = useState<Field>("draft");
  const [selection, setSelection] = useState<Selection | null>(null);
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [active, setActive] = useState<string | null>(null);
  const PAGE = 100;
  const [pageOffset, setPageOffset] = useState(0);
  const [threadItems, setThreadItems] = useState<ManuscriptCommentThread[]>([]);
  const threads = useResource(
    () =>
      api<ManuscriptCommentThreadPage>(
        `${base}?version_no=${versionNo}&limit=${PAGE}&offset=${pageOffset}`,
      ),
    `${base}:${versionNo}:${pageOffset}`,
  );
  useEffect(() => {
    if (!threads.data) return;
    setThreadItems((previous) => {
      if (pageOffset === 0) return threads.data!.items;
      const seen = new Set(previous.map((thread) => thread.id));
      return [...previous, ...threads.data!.items.filter((thread) => !seen.has(thread.id))];
    });
  }, [threads.data, pageOffset]);
  useEffect(() => {
    setPageOffset(0);
  }, [base, versionNo]);
  const text = texts[field];

  useEffect(() => {
    setSelection(null);
  }, [field, versionNo]);

  useEffect(() => {
    if (!active) return;
    document.getElementById(`comment-thread-${active}`)?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const ranges = useMemo(
    () =>
      threadItems
        .filter((thread) => thread.field === field)
        .map((thread) => ({ id: thread.id, start: thread.start, end: thread.end })),
    [threads.data, field],
  );
  const parts = useMemo(() => markedText(text, ranges), [text, ranges]);

  function trackSelection(element: HTMLTextAreaElement) {
    if (element.selectionStart === element.selectionEnd) {
      setSelection(null);
      return;
    }
    const range = codePointRange(text, element.selectionStart, element.selectionEnd);
    if (!range) {
      setSelection(null);
      return;
    }
    setSelection({ start: range[0], end: range[1], text: text.slice(range[0], range[1]) });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!selection) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const made = await sendJson<ManuscriptCommentThread>(base, "POST", {
        version_no: versionNo,
        field,
        start: selection.start,
        end: selection.end,
        quote: selection.text,
        body,
      });
      setBody("");
      setSelection(null);
      setNotice("批注已添加");
      setActive(made.id);
      if (pageOffset === 0) await threads.reload();
      else setPageOffset(0);
    } catch (failure) {
      setError(errorOf(failure));
    } finally {
      setBusy(false);
    }
  }

  let cursor = 0;
  const preview = parts.map((part, index) => {
    const start = cursor;
    cursor += Array.from(part.text).length;
    if (!part.marked) return <span key={index}>{part.text}</span>;
    const matched = ranges.find((range) => range.start === start);
    return (
      <mark
        key={index}
        data-testid="comment-highlight"
        aria-label={matched ? "跳到这条批注" : "批注高亮"}
        style={{ cursor: matched ? "pointer" : "default" }}
        onClick={() => matched && setActive(matched.id)}
      >
        {part.text}
      </mark>
    );
  });

  return (
    <div className="stack" data-testid="comments-panel">
      <h4>版本批注</h4>
      <p className="muted small">
        批注绑定第 {versionNo} 版的原文区间；新版本不会移动旧批注。选中文字后填写批注。
      </p>
      {!canWrite && <p className="muted">当前角色或项目归档状态为只读，你可以查看但不能新增或修改批注。</p>}
      {threads.loading && <Loading />}
      {threads.error && <ErrorNotice error={threads.error} onRetry={threads.reload} />}
      <label>
        批注所在字段
        <select
          value={field}
          onChange={(event) => setField(event.target.value as Field)}
          disabled={busy}
        >
          {(["title", "outline", "draft"] as Field[]).map((value) => (
            <option key={value} value={value}>
              {FIELD_LABEL[value]}
            </option>
          ))}
        </select>
      </label>
      <label>
        在{FIELD_LABEL[field]}中选择要批注的文字（只读）
        <textarea
          readOnly
          value={text}
          data-testid="comment-source"
          onSelect={(event) => trackSelection(event.currentTarget)}
          onMouseUp={(event) => trackSelection(event.currentTarget)}
          onKeyUp={(event) => trackSelection(event.currentTarget)}
          style={{ minHeight: 96, whiteSpace: "pre-wrap" }}
        />
      </label>
      <div aria-label="批注高亮预览" data-testid="comment-preview">
        {text ? preview : <span className="muted">该字段为空。</span>}
      </div>
      {canWrite && (
        <form className="stack" onSubmit={(event) => void submit(event)} data-testid="comment-compose">
          <p className="muted small" data-testid="comment-selection">
            {selection ? `已选 ${selection.text.length} 字：“${selection.text}”` : "请在上方选择一段文字。"}
          </p>
          <label>
            批注内容
            <textarea
              value={body}
              maxLength={5000}
              onChange={(event) => setBody(event.target.value)}
              aria-label="批注内容"
            />
          </label>
          <button type="submit" disabled={busy || !selection || !body.trim()}>
            添加批注
          </button>
        </form>
      )}
      {error && <ErrorNotice error={error} />}
      {notice && <p role="status">{notice}</p>}
      <div className="stack" aria-label="批注线程">
        {threads.data && threadItems.length === 0 && <p className="muted">这个版本还没有批注。</p>}
        {threadItems.map((thread) => (
          <ThreadCard
            key={thread.id}
            thread={thread}
            commentsBase={base}
            canWrite={canWrite}
            currentUserId={currentUserId}
            onChanged={threads.reload}
            onActive={setActive}
            active={active === thread.id}
          />
        ))}
        {threads.data && threads.data.total > threadItems.length && (
          <div className="row small" data-testid="comments-truncated">
            <span className="muted">
              已显示 {threadItems.length} / {threads.data.total} 条批注。
            </span>
            <button
              type="button"
              data-testid="comments-load-more"
              disabled={threads.loading}
              onClick={() => setPageOffset(threadItems.length)}
            >
              {threads.loading ? "加载中…" : "加载更多"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

function CollabEditor({
  projectId,
  manuscriptId,
  versionNo,
  initialText,
  displayName,
  canWrite,
}: {
  projectId: string;
  manuscriptId: string;
  versionNo: number;
  initialText: string;
  displayName: string;
  canWrite: boolean;
}) {
  const base = `/projects/${projectId}/manuscripts/${manuscriptId}/collab`;
  const [clientId] = useState(
    () => globalThis.crypto?.randomUUID?.() ?? `client-${Math.random().toString(36).slice(2)}`,
  );
  const [session] = useState(() => new CollabSession(base, displayName, clientId));
  const [, setTick] = useState(0);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const snapshots = useResource(
    () => api<CollabSnapshotPage>(`${base}/snapshots`),
    `${base}:snapshots`,
  );

  useEffect(() => session.subscribe(() => setTick((value) => value + 1)), [session]);
  useEffect(() => {
    session.start();
    return () => session.destroy();
  }, [session]);

  const editor = useEditor(
    {
      immediatelyRender: false,
      editable: canWrite,
      extensions: [
        StarterKit.configure({ undoRedo: false }),
        Collaboration.configure({ document: session.doc }),
      ],
      editorProps: {
        attributes: {
          role: "textbox",
          "aria-label": "协作草稿编辑器",
          "aria-multiline": "true",
          "data-testid": "collab-editor",
        },
      },
    },
    [session],
  );

  useEffect(() => {
    editor?.setEditable(canWrite);
  }, [editor, canWrite]);

  const empty = session.doc.getXmlFragment("default").length === 0;

  async function run(label: string, action: () => Promise<unknown>) {
    setBusy(label);
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (failure) {
      setError(errorOf(failure));
    } finally {
      setBusy(null);
    }
  }

  function initialize() {
    if (!editor) return;
    const content = initialText.split("\n").map((line) =>
      line
        ? { type: "paragraph", content: [{ type: "text", text: line }] }
        : { type: "paragraph" },
    );
    editor.commands.setContent({ type: "doc", content });
    setNotice("已用当前稿件草稿初始化协作文档。");
  }

  async function loadSnapshot(versionNo: number) {
    const item = await api<CollabSnapshot>(`${base}/snapshots/${versionNo}`);
    if (item.data) session.applySnapshot(item.data);
    setNotice(`已把第 ${versionNo} 版快照载入编辑器；Yjs 会合并当前内容，不删除较新的改动。`);
  }

  return (
    <div className="stack" data-testid="collab-panel">
      <h4>共同编辑</h4>
      <p
        role="status"
        data-testid="collab-status"
        data-transport={session.status}
        aria-live="polite"
      >
        {TRANSPORT_LABEL[session.status]}
      </p>
      {session.status === "polling" || session.status === "offline" ? (
        <p className="muted small">
          当前使用轮询回退：更新每几秒同步一次，不是实时连接。
        </p>
      ) : null}
      {session.status === "websocket" ? (
        <p className="muted small">当前是单进程 WebSocket 房间；多副本部署时请以轮询结果为准。</p>
      ) : null}
      <p className="muted small" data-testid="collab-participants">
        {session.participants.length
          ? `在线：${session.participants.map((item) => item.name).join("、")}`
          : "暂无其他在线协作者"}
      </p>
      <div className="collab-editor" aria-label="协作草稿">
        <EditorContent editor={editor} />
      </div>
      {empty && canWrite && (
        <div className="row">
          <button type="button" onClick={initialize}>
            用当前稿件草稿初始化协作文档
          </button>
          <span className="muted small">协作文档为空；点此把第 {versionNo} 版草稿写入房间。</span>
        </div>
      )}
      {!canWrite && <p className="muted">只读角色可以在房间中查看，但不能编辑或发送更新。</p>}
      {session.error && <p role="alert">{session.error}</p>}
      {error && <ErrorNotice error={error} />}
      {notice && <p role="status">{notice}</p>}
      <fieldset className="stack" disabled={!canWrite || busy !== null}>
        <legend>协作快照</legend>
        <p className="muted small">
          快照保存的是客户端编码的 Yjs 状态；恢复会复制成新的版本，不会覆盖稿件版本。
        </p>
        <div className="row">
          <button
            type="button"
            data-testid="collab-save-snapshot"
            onClick={() =>
              void run("save", async () => {
                const saved = await sendJson<CollabSnapshot>(`${base}/snapshots`, "POST", {
                  data: session.snapshot(),
                });
                setNotice(`已保存协作快照第 ${saved.version_no} 版`);
                await snapshots.reload();
              })
            }
          >
            {busy === "save" ? "正在保存快照…" : "保存协作快照"}
          </button>
          <button type="button" onClick={() => void snapshots.reload()}>
            刷新快照
          </button>
        </div>
        {snapshots.loading && <Loading />}
        {snapshots.error && <ErrorNotice error={snapshots.error} onRetry={snapshots.reload} />}
        {snapshots.data && snapshots.data.items.length === 0 && (
          <p className="muted">还没有协作快照。</p>
        )}
        <ul>
          {snapshots.data?.items.map((snapshot) => (
            <li key={snapshot.version_no} data-testid="collab-snapshot">
              <span>
                第 {snapshot.version_no} 版 · {snapshot.size_bytes} 字节 ·{" "}
                {formatTime(snapshot.created_at)} · {snapshot.created_by_name}
              </span>
              <div className="row">
                <button
                  type="button"
                  disabled={!canWrite}
                  onClick={() => void run(`load-${snapshot.version_no}`, () => loadSnapshot(snapshot.version_no))}
                >
                  载入到编辑器
                </button>
                <button
                  type="button"
                  disabled={!canWrite}
                  onClick={() =>
                    void run(`restore-${snapshot.version_no}`, async () => {
                      const restored = await sendJson<CollabSnapshot>(
                        `${base}/snapshots/${snapshot.version_no}/restore`,
                        "POST",
                      );
                      setNotice(`已恢复为新快照第 ${restored.version_no} 版`);
                      await snapshots.reload();
                    })
                  }
                >
                  恢复为新快照
                </button>
              </div>
            </li>
          ))}
        </ul>
      </fieldset>
    </div>
  );
}

export function WriteCollab({
  projectId,
  manuscriptId,
  versionNo,
  title,
  outline,
  draft,
  canWrite,
}: {
  projectId: string;
  manuscriptId: string;
  versionNo: number;
  title: string;
  outline: string;
  draft: string;
  canWrite: boolean;
}) {
  const me = useResource(() => api<User>("/auth/me"), "write-collab-current-user");
  const texts = useMemo<Record<Field, string>>(
    () => ({ title, outline, draft }),
    [title, outline, draft],
  );

  return (
    <section aria-label="协作与批注" className="stack" data-testid="write-collab">
      {me.loading && <Loading />}
      {me.error && <ErrorNotice error={me.error} onRetry={me.reload} />}
      <CommentsPanel
        projectId={projectId}
        manuscriptId={manuscriptId}
        versionNo={versionNo}
        texts={texts}
        canWrite={canWrite}
        currentUserId={me.data?.id ?? null}
      />
      {me.data && (
        <CollabEditor
          projectId={projectId}
          manuscriptId={manuscriptId}
          versionNo={versionNo}
          initialText={draft}
          displayName={me.data.display_name}
          canWrite={canWrite}
        />
      )}
    </section>
  );
}
