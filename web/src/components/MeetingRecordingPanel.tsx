"use client";

import { type ChangeEvent, type FormEvent, useEffect, useRef, useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type {
  AdvisorTurn,
  AdvisorTurns,
  MeetingMinutes,
  MinutesItem,
  MinutesRevision,
  RecordingChunk,
  RecordingStatus,
  Transcript,
  TranscriptSegment,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const MAX_CHUNK_BYTES = 2 * 1024 * 1024;

function clock(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

function idempotencyKey(): string {
  const raw =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `key-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  return raw.replace(/[^A-Za-z0-9_-]/g, "").slice(0, 128).padEnd(8, "0");
}

function asFailure(error: unknown): ApiFailure {
  return error instanceof ApiFailure ? error : new ApiFailure(0, "unknown", String(error));
}

function speakerLabel(item: { speaker_id: string; speaker_name: string | null }): string {
  return item.speaker_name ? `${item.speaker_name}（${item.speaker_id}）` : item.speaker_id;
}

// --- consent, sessions and audio chunks -------------------------------------------------------

function RecordingSection({
  projectId,
  meetingId,
  status,
  canWrite,
  reload,
}: {
  projectId: string;
  meetingId: string;
  status: RecordingStatus;
  canWrite: boolean;
  reload: () => Promise<void>;
}) {
  const [error, setError] = useState<ApiFailure | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [micNote, setMicNote] = useState("");
  const [micOn, setMicOn] = useState(false);
  const recorder = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const chain = useRef<Promise<void>>(Promise.resolve());
  const sequence = useRef(1);
  const active = status.active_session;
  const base = `/projects/${projectId}/meetings/${meetingId}/recording`;

  useEffect(() => {
    sequence.current = active?.next_sequence ?? 1;
  }, [active?.next_sequence, active?.id]);

  useEffect(() => () => {
    recorder.current?.stop();
    stream.current?.getTracks().forEach((track) => track.stop());
  }, []);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (failure) {
      setError(asFailure(failure));
    } finally {
      setBusy(false);
    }
  }

  async function upload(blob: Blob) {
    if (!active) return;
    const seq = sequence.current;
    await api<RecordingChunk>(
      `${base}/sessions/${active.id}/chunks?sequence=${seq}&idempotency_key=${idempotencyKey()}`,
      { method: "POST", headers: { "Content-Type": blob.type || "audio/webm" }, body: blob },
    );
    sequence.current = seq + 1;
    setNote(`第 ${seq} 段已上传；断线后从第 ${seq + 1} 段继续。`);
    await reload();
  }

  function enqueue(blob: Blob) {
    chain.current = chain.current
      .then(() => upload(blob))
      .catch((failure) => setError(asFailure(failure)));
  }

  async function startMic() {
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === "undefined"
    ) {
      setMicNote("此浏览器不支持麦克风录音，请改用下方音频文件上传。");
      return;
    }
    try {
      const granted = await navigator.mediaDevices.getUserMedia({ audio: true });
      const media = new MediaRecorder(granted);
      media.ondataavailable = (event) => {
        if (event.data.size > 0) enqueue(event.data);
      };
      media.start(5000);
      recorder.current = media;
      stream.current = granted;
      setMicNote("浏览器麦克风正在录音，每约 5 秒上传一段。");
      setMicOn(true);
    } catch {
      setMicNote("无法使用麦克风（权限被拒绝或没有设备），请改用音频文件上传。");
    }
  }

  function stopMic() {
    recorder.current?.stop();
    stream.current?.getTracks().forEach((track) => track.stop());
    recorder.current = null;
    stream.current = null;
    setMicOn(false);
    setMicNote("麦克风已停止。");
  }

  function pickFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (file.size > MAX_CHUNK_BYTES) {
      setError(new ApiFailure(413, "chunk_too_large", "分片不能超过 2 MiB"));
      return;
    }
    void run(() => upload(file));
  }

  const granted = status.consent?.granted === true;

  return (
    <div className="stack" data-testid="recording-recorder">
      <div className="row-between">
        <strong>录音与同意</strong>
        <span className={granted ? "badge succeeded" : "badge queued"} data-testid="consent-status">
          {granted
            ? `已同意：${status.consent?.granted_by_name ?? "成员"} · ${formatTime(status.consent?.granted_at ?? "")}`
            : status.consent?.revoked_at
              ? `已撤销：${formatTime(status.consent.revoked_at)}`
              : "尚未记录同意"}
        </span>
      </div>
      <p className="muted small" data-testid="asr-status">
        服务器 ASR 不可用：{status.asr.reason}
      </p>
      <p className="muted small">
        服务器 TTS 不可用：{status.tts.reason}
      </p>
      {!canWrite && (
        <p className="muted small" data-testid="recording-readonly">
          你只有只读权限，可以查看录音状态、转写、纪要和问答历史。
        </p>
      )}
      {canWrite && (
        <div className="row">
          {!granted && (
            <button
              className="primary"
              data-testid="consent-grant"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  await sendJson(`${base}/consent`, "POST", { granted: true });
                  await reload();
                })
              }
            >
              {status.consent?.revoked_at ? "重新同意录音" : "我已知悉并同意录音"}
            </button>
          )}
          {granted && (
            <button
              data-testid="consent-revoke"
              disabled={busy}
              onClick={() => {
                if (!window.confirm("撤销同意后不能再开始新的录音；已进行的录音会话会停止。继续？")) {
                  return;
                }
                void run(async () => {
                  await sendJson(`${base}/consent`, "POST", { granted: false });
                  stopMic();
                  await reload();
                });
              }}
            >
              撤销同意
            </button>
          )}
        </div>
      )}
      {error && <ErrorNotice error={error} />}

      <div className="row-between">
        <strong>录音会话</strong>
        <span
          className={active ? "badge succeeded" : "badge queued"}
          data-testid="recording-session-status"
          data-status={active ? "recording" : "idle"}
        >
          {active
            ? `录音中 · 下一段序号 ${active.next_sequence}`
            : status.sessions[0]?.status === "stopped"
              ? "最近一次录音已停止"
              : "尚未开始录音"}
        </span>
      </div>
      {active && (
        <p className="muted small" data-testid="recording-reconnect">
          已收到 {active.chunk_count} 段、{active.total_bytes} 字节。断线重连后从第 {active.next_sequence} 段继续。
        </p>
      )}
      {canWrite && (
        <div className="row">
          {!active && (
            <button
              className="primary"
              data-testid="session-start"
              disabled={busy || !granted}
              onClick={() =>
                void run(async () => {
                  await sendJson(`${base}/sessions`, "POST");
                  await reload();
                })
              }
            >
              开始录音
            </button>
          )}
          {active && (
            <>
              <button
                data-testid="session-stop"
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    stopMic();
                    await sendJson(`${base}/sessions/${active.id}/stop`, "POST");
                    await reload();
                  })
                }
              >
                停止录音
              </button>
              <button
                data-testid="mic-start"
                disabled={busy || micOn}
                onClick={() => void startMic()}
              >
                {micOn ? "麦克风录音中" : "使用浏览器麦克风录音"}
              </button>
              {micOn && (
                <button data-testid="mic-stop" disabled={busy} onClick={stopMic}>
                  停止麦克风
                </button>
              )}
              <label className="muted small">
                上传音频分片（≤ 2 MiB）
                <input
                  type="file"
                  accept="audio/*"
                  data-testid="chunk-upload"
                  disabled={busy}
                  onChange={pickFile}
                />
              </label>
            </>
          )}
        </div>
      )}
      {micNote && <p className="muted small" data-testid="mic-note">{micNote}</p>}
      {note && <p className="muted small" data-testid="chunk-note">{note}</p>}
    </div>
  );
}

// --- transcript and speaker names -------------------------------------------------------------

function TranscriptSection({
  projectId,
  meetingId,
  canWrite,
  status,
  reloadStatus,
}: {
  projectId: string;
  meetingId: string;
  canWrite: boolean;
  status: RecordingStatus;
  reloadStatus: () => Promise<void>;
}) {
  const base = `/projects/${projectId}/meetings/${meetingId}`;
  const PAGE = 500;
  const [offset, setOffset] = useState(0);
  const [segments, setSegments] = useState<TranscriptSegment[]>([]);
  const transcript = useResource(
    (signal) => api<Transcript>(`${base}/transcript?limit=${PAGE}&offset=${offset}`, { signal }),
    `${projectId}:${meetingId}:transcript:${offset}`,
  );
  useEffect(() => {
    if (!transcript.data) return;
    setSegments((previous) => {
      if (offset === 0) return transcript.data!.items;
      const seen = new Set(previous.map((item) => item.id));
      return [...previous, ...transcript.data!.items.filter((item) => !seen.has(item.id))];
    });
  }, [transcript.data, offset]);
  useEffect(() => {
    setOffset(0);
  }, [projectId, meetingId]);
  const [names, setNames] = useState<Record<string, string>>({});
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState({
    start: "0",
    end: "5",
    speaker: "speaker_1",
    text: "",
    source: "manual" as "manual" | "browser_speech",
  });

  useEffect(() => {
    const data = transcript.data;
    if (!data) return;
    setNames((current) => {
      const next = { ...current };
      for (const item of data.items) {
        if (next[item.speaker_id] === undefined) next[item.speaker_id] = item.speaker_name ?? "";
      }
      return next;
    });
  }, [transcript.data]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (failure) {
      setError(asFailure(failure));
    } finally {
      setBusy(false);
    }
  }

  const session = status.active_session ?? status.sessions[0] ?? null;

  async function add(event: FormEvent) {
    event.preventDefault();
    if (!session) {
      setError(new ApiFailure(409, "session_required", "请先开始录音会话，再补充转写"));
      return;
    }
    const start = Math.round(Number(draft.start) * 1000);
    const end = Math.round(Number(draft.end) * 1000);
    if (!Number.isFinite(start) || !Number.isFinite(end) || end < start || !draft.text.trim()) {
      setError(new ApiFailure(422, "invalid_segment", "请填写有效的开始/结束秒数和文本"));
      return;
    }
    await run(async () => {
      await sendJson(`${base}/recording/sessions/${session.id}/segments`, "POST", {
        segments: [
          {
            start_ms: start,
            end_ms: end,
            speaker_id: draft.speaker,
            text: draft.text,
            source: draft.source,
          },
        ],
      });
      setDraft({ ...draft, text: "" });
      if (offset === 0) await transcript.reload();
      else setOffset(0);
      await reloadStatus();
    });
  }

  const items = segments;

  return (
    <div className="stack" data-testid="transcript-section">
      <div className="row-between">
        <strong>转写片段</strong>
        <span className="muted small">
          服务器 ASR 不可用；以下片段来自浏览器语音识别或人工录入，均为匿名说话人编号。
        </span>
      </div>
      {transcript.loading && <Loading />}
      {transcript.error && <ErrorNotice error={transcript.error} onRetry={transcript.reload} />}
      {error && <ErrorNotice error={error} />}
      {transcript.data && items.length === 0 && (
        <div className="empty" data-testid="transcript-empty">
          还没有转写片段。可以等待浏览器转写，或手动补充一条。
        </div>
      )}
      {items.length > 0 && (
        <ul className="list">
          {items.map((item) => (
            <li key={item.id} className="list-item" data-testid="transcript-segment">
              <span className="muted small">
                {clock(item.start_ms)}–{clock(item.end_ms)} · {speakerLabel(item)} ·{" "}
                {item.source === "browser_speech" ? "浏览器语音识别（回退）" : "人工录入"}
              </span>
              <span className="note-body">{item.text}</span>
            </li>
          ))}
        </ul>
      )}
      {transcript.data && transcript.data.total > items.length && (
        <div className="row small" data-testid="transcript-truncated">
          <span className="muted">
            已显示 {items.length} / {transcript.data.total} 段。
          </span>
          <button
            type="button"
            data-testid="transcript-load-more"
            disabled={transcript.loading}
            onClick={() => setOffset(items.length)}
          >
            {transcript.loading ? "加载中…" : "加载更多"}
          </button>
        </div>
      )}
      {transcript.data && transcript.data.speakers.length > 0 && (
        <details>
          <summary>说话人（匿名编号，可手动对应姓名）</summary>
          <ul className="list">
            {transcript.data.speakers.map((speaker) => (
              <li className="row" key={speaker.speaker_id} data-testid="speaker-row">
                <span className="muted small">
                  {speaker.speaker_id} · {speaker.segment_count} 段
                </span>
                {canWrite ? (
                  <>
                    <input
                      aria-label={`${speaker.speaker_id} 的姓名`}
                      data-testid="speaker-name-input"
                      maxLength={50}
                      placeholder="手动填写姓名（可选）"
                      value={names[speaker.speaker_id] ?? ""}
                      onChange={(event) =>
                        setNames({ ...names, [speaker.speaker_id]: event.target.value })
                      }
                    />
                    <button
                      data-testid="speaker-save"
                      disabled={busy || !(names[speaker.speaker_id] ?? "").trim()}
                      onClick={() =>
                        void run(async () => {
                          await sendJson(
                            `${base}/speakers/${speaker.speaker_id}`,
                            "PUT",
                            { display_name: names[speaker.speaker_id] },
                          );
                          await transcript.reload();
                        })
                      }
                    >
                      保存姓名
                    </button>
                    {speaker.display_name && (
                      <button
                        data-testid="speaker-reset"
                        disabled={busy}
                        onClick={() =>
                          void run(async () => {
                            await api(`${base}/speakers/${speaker.speaker_id}`, { method: "DELETE" });
                            setNames({ ...names, [speaker.speaker_id]: "" });
                            await transcript.reload();
                          })
                        }
                      >
                        恢复匿名
                      </button>
                    )}
                  </>
                ) : (
                  <span className="muted small">{speaker.display_name ?? "未命名"}</span>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
      {canWrite && (
        <form className="stack" data-testid="segment-form" onSubmit={(event) => void add(event)}>
          <span className="muted small">手动补充转写（人工录入或浏览器识别结果）</span>
          <div className="row">
            <label>
              开始（秒）
              <input
                type="number"
                min={0}
                step={0.1}
                data-testid="segment-start"
                value={draft.start}
                onChange={(event) => setDraft({ ...draft, start: event.target.value })}
              />
            </label>
            <label>
              结束（秒）
              <input
                type="number"
                min={0}
                step={0.1}
                data-testid="segment-end"
                value={draft.end}
                onChange={(event) => setDraft({ ...draft, end: event.target.value })}
              />
            </label>
            <label>
              匿名说话人
              <input
                data-testid="segment-speaker"
                value={draft.speaker}
                pattern="speaker_[1-9][0-9]{0,2}"
                onChange={(event) => setDraft({ ...draft, speaker: event.target.value })}
              />
            </label>
            <label>
              来源
              <select
                data-testid="segment-source"
                value={draft.source}
                onChange={(event) =>
                  setDraft({ ...draft, source: event.target.value as typeof draft.source })
                }
              >
                <option value="manual">人工录入</option>
                <option value="browser_speech">浏览器语音识别（回退）</option>
              </select>
            </label>
          </div>
          <label>
            文本
            <textarea
              data-testid="segment-text"
              rows={2}
              maxLength={2000}
              value={draft.text}
              onChange={(event) => setDraft({ ...draft, text: event.target.value })}
            />
          </label>
          <div>
            <button className="primary" data-testid="segment-add" disabled={busy || !draft.text.trim()}>
              添加片段
            </button>
          </div>
        </form>
      )}
    </div>
  );
}

// --- provisional and final minutes ------------------------------------------------------------

type ItemDraft = { text: string; at: string };

function toDrafts(items: MinutesItem[] | undefined): ItemDraft[] {
  return (items ?? []).map((item) => ({
    text: item.text,
    at: item.at_ms === null ? "" : String(item.at_ms / 1000),
  }));
}

function toPayload(items: ItemDraft[]) {
  return items
    .filter((item) => item.text.trim())
    .map((item) => ({
      text: item.text,
      ...(item.at.trim() ? { at_ms: Math.round(Number(item.at) * 1000) } : {}),
    }));
}

function RevisionItems({ revision }: { revision: MinutesRevision }) {
  return (
    <div className="stack">
      <p className="note-body" style={{ whiteSpace: "pre-wrap" }}>
        {revision.minutes || "（没有纪要正文）"}
      </p>
      {revision.key_questions.length > 0 && (
        <>
          <strong className="small">关键问题</strong>
          <ul className="list">
            {revision.key_questions.map((item, index) => (
              <li key={`${revision.revision_no}-q-${index}`} className="small">
                {item.at_ms !== null && <span className="muted">{clock(item.at_ms)} · </span>}
                {item.text}
              </li>
            ))}
          </ul>
        </>
      )}
      {revision.highlights.length > 0 && (
        <>
          <strong className="small">重点标记</strong>
          <ul className="list">
            {revision.highlights.map((item, index) => (
              <li key={`${revision.revision_no}-h-${index}`} className="small">
                {item.at_ms !== null && <span className="muted">{clock(item.at_ms)} · </span>}
                {item.text}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

function MinutesSection({
  projectId,
  meetingId,
  canWrite,
}: {
  projectId: string;
  meetingId: string;
  canWrite: boolean;
}) {
  const base = `/projects/${projectId}/meetings/${meetingId}/minutes`;
  const resource = useResource(
    () => api<MeetingMinutes>(base),
    `${projectId}:${meetingId}:minutes`,
  );
  const [text, setText] = useState("");
  const [questions, setQuestions] = useState<ItemDraft[]>([]);
  const [highlights, setHighlights] = useState<ItemDraft[]>([]);
  const [question, setQuestion] = useState<ItemDraft>({ text: "", at: "" });
  const [highlight, setHighlight] = useState<ItemDraft>({ text: "", at: "" });
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const provisional = resource.data?.provisional ?? null;
  const final = resource.data?.final ?? null;

  useEffect(() => {
    setText(provisional?.minutes ?? "");
    setQuestions(toDrafts(provisional?.key_questions));
    setHighlights(toDrafts(provisional?.highlights));
  }, [provisional?.revision_no, provisional?.status]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (failure) {
      setError(asFailure(failure));
    } finally {
      setBusy(false);
    }
  }

  function addItem(kind: "question" | "highlight") {
    const draft = kind === "question" ? question : highlight;
    if (!draft.text.trim()) return;
    const target = (items: ItemDraft[]) => [...items, { ...draft }];
    if (kind === "question") {
      setQuestions(target);
      setQuestion({ text: "", at: "" });
    } else {
      setHighlights(target);
      setHighlight({ text: "", at: "" });
    }
  }

  async function save() {
    await sendJson(`${base}/draft`, "PUT", {
      ...(provisional ? { expected_revision: provisional.revision_no } : {}),
      minutes: text,
      key_questions: toPayload(questions),
      highlights: toPayload(highlights),
    });
    await resource.reload();
  }

  async function finalize() {
    if (!provisional) return;
    if (!window.confirm(`把临时修订 v${provisional.revision_no} 定为最终版？最终版不可修改，再次编辑会新建临时修订。`)) {
      return;
    }
    await sendJson(`${base}/finalize`, "POST", {
      expected_revision: provisional.revision_no,
    });
    await resource.reload();
  }

  async function editFinal() {
    if (!final) return;
    await sendJson(`${base}/revisions/${final.revision_no}`, "PATCH", {
      minutes: final.minutes,
      key_questions: final.key_questions,
      highlights: final.highlights,
    });
    await resource.reload();
  }

  return (
    <div className="stack" data-testid="minutes-section">
      <div className="row-between">
        <strong>纪要与重点标记</strong>
        <span className="muted small">临时稿可增量保存；最终稿只读，编辑会新建临时修订。</span>
      </div>
      {resource.loading && <Loading />}
      {resource.error && <ErrorNotice error={resource.error} onRetry={resource.reload} />}
      {error && <ErrorNotice error={error} />}
      {resource.data && !provisional && !final && !canWrite && (
        <div className="empty" data-testid="minutes-empty">
          还没有纪要。保存一份临时稿后即可定为最终版。
        </div>
      )}

      {(provisional || (canWrite && !final)) && (
        <div className="panel stack" data-testid="minutes-provisional">
          <span className="badge queued">
            {provisional ? `临时修订 v${provisional.revision_no}` : "新建临时纪要"}
          </span>
          {canWrite ? (
            <>
              <label>
                临时纪要正文
                <textarea
                  rows={5}
                  maxLength={20000}
                  data-testid="minutes-text"
                  value={text}
                  onChange={(event) => setText(event.target.value)}
                />
              </label>
              <div className="row">
                <label>
                  关键问题
                  <input
                    data-testid="minutes-question-text"
                    value={question.text}
                    onChange={(event) => setQuestion({ ...question, text: event.target.value })}
                  />
                </label>
                <label>
                  时间（秒）
                  <input
                    type="number"
                    min={0}
                    step={0.1}
                    data-testid="minutes-question-at"
                    value={question.at}
                    onChange={(event) => setQuestion({ ...question, at: event.target.value })}
                  />
                </label>
                <button type="button" data-testid="minutes-add-question" onClick={() => addItem("question")}>
                  添加关键问题
                </button>
              </div>
              <ul className="list">
                {questions.map((item, index) => (
                  <li key={`q-${index}`} className="row small">
                    <span>{item.at ? `${item.at}s · ` : ""}{item.text}</span>
                    <button
                      type="button"
                      onClick={() => setQuestions(questions.filter((_, at) => at !== index))}
                    >
                      移除
                    </button>
                  </li>
                ))}
              </ul>
              <div className="row">
                <label>
                  重点标记
                  <input
                    data-testid="minutes-highlight-text"
                    value={highlight.text}
                    onChange={(event) => setHighlight({ ...highlight, text: event.target.value })}
                  />
                </label>
                <label>
                  时间（秒）
                  <input
                    type="number"
                    min={0}
                    step={0.1}
                    data-testid="minutes-highlight-at"
                    value={highlight.at}
                    onChange={(event) => setHighlight({ ...highlight, at: event.target.value })}
                  />
                </label>
                <button type="button" data-testid="minutes-add-highlight" onClick={() => addItem("highlight")}>
                  添加重点
                </button>
              </div>
              <ul className="list">
                {highlights.map((item, index) => (
                  <li key={`h-${index}`} className="row small">
                    <span>{item.at ? `${item.at}s · ` : ""}{item.text}</span>
                    <button
                      type="button"
                      onClick={() => setHighlights(highlights.filter((_, at) => at !== index))}
                    >
                      移除
                    </button>
                  </li>
                ))}
              </ul>
              <div className="row">
                <button className="primary" data-testid="minutes-save" disabled={busy} onClick={() => void run(save)}>
                  保存临时稿
                </button>
                {provisional && (
                  <button data-testid="minutes-finalize" disabled={busy} onClick={() => void run(finalize)}>
                    定为最终版
                  </button>
                )}
              </div>
            </>
          ) : provisional ? (
            <RevisionItems revision={provisional} />
          ) : null}
        </div>
      )}

      {final && (
        <div className="panel stack" data-testid="minutes-final">
          <div className="row-between">
            <span className="badge succeeded">最终修订 v{final.revision_no}（只读）</span>
            {canWrite && (
              <button data-testid="minutes-edit-final" disabled={busy} onClick={() => void run(editFinal)}>
                在临时修订中继续编辑
              </button>
            )}
          </div>
          <RevisionItems revision={final} />
          <span className="muted small">
            {final.created_by_name} · {formatTime(final.finalized_at ?? final.created_at)}
          </span>
        </div>
      )}

      {resource.data && resource.data.revisions.length > 0 && (
        <details>
          <summary>全部修订</summary>
          <ul className="list">
            {resource.data.revisions.map((revision) => (
              <li key={revision.revision_no} className="small" data-testid="minutes-revision">
                v{revision.revision_no} · {revision.status === "final" ? "最终" : "临时"} ·{" "}
                {formatTime(revision.created_at)}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

// --- virtual advisor --------------------------------------------------------------------------

function AdvisorSection({
  projectId,
  meetingId,
  canWrite,
}: {
  projectId: string;
  meetingId: string;
  canWrite: boolean;
}) {
  const base = `/projects/${projectId}/meetings/${meetingId}/advisor`;
  const resource = useResource(
    () => api<AdvisorTurns>(`${base}/turns`),
    `${projectId}:${meetingId}:advisor`,
  );
  const [question, setQuestion] = useState("");
  const [asr, setAsr] = useState(false);
  const [latest, setLatest] = useState<AdvisorTurn | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const label = "虚拟导师，非真实导师";

  async function ask(event: FormEvent) {
    event.preventDefault();
    if (!question.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const turn = await sendJson<AdvisorTurn>(`${base}/ask`, "POST", {
        question,
        input_kind: asr ? "asr" : "text",
      });
      setLatest(turn);
      await resource.reload();
    } catch (failure) {
      setError(asFailure(failure));
    } finally {
      setBusy(false);
    }
  }

  function speak(text: string) {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) {
      setError(new ApiFailure(0, "tts_unavailable", "此浏览器不支持语音合成回退"));
      return;
    }
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "zh-CN";
    window.speechSynthesis.speak(utterance);
  }

  function voiceInput() {
    const w = window as Window & {
      SpeechRecognition?: new () => {
        lang: string;
        onresult: (event: { results: { 0: { 0: { transcript: string } } } }) => void;
        start: () => void;
      };
      webkitSpeechRecognition?: new () => {
        lang: string;
        onresult: (event: { results: { 0: { 0: { transcript: string } } } }) => void;
        start: () => void;
      };
    };
    const Recognition = w.SpeechRecognition ?? w.webkitSpeechRecognition;
    if (!Recognition) {
      setError(new ApiFailure(0, "asr_fallback_unavailable", "此浏览器不支持语音识别回退，请直接输入文字"));
      return;
    }
    const recognition = new Recognition();
    recognition.lang = "zh-CN";
    recognition.onresult = (event) => {
      const said = event.results[0][0].transcript;
      setQuestion((current) => `${current}${said}`);
      setAsr(true);
    };
    recognition.start();
  }

  const turns = resource.data?.items ?? [];
  const current = latest ?? turns[turns.length - 1];

  return (
    <div className="stack" data-testid="advisor-section">
      <div className="row-between">
        <strong data-testid="advisor-label">{label}</strong>
        <span className="muted small">
          回答只依据本场转写；服务器 TTS 不可用，可用浏览器朗读（回退）。
        </span>
      </div>
      {resource.loading && <Loading />}
      {resource.error && <ErrorNotice error={resource.error} onRetry={resource.reload} />}
      {error && <div data-testid="advisor-error"><ErrorNotice error={error} /></div>}
      {resource.data && turns.length === 0 && !latest && (
        <div className="empty" data-testid="advisor-empty">
          还没有问答。提问会保存轮次，并引用转写片段作为证据。
        </div>
      )}

      {canWrite && (
        <form className="stack" onSubmit={(event) => void ask(event)}>
          <label>
            向虚拟导师提问
            <textarea
              rows={2}
              maxLength={2000}
              data-testid="advisor-question"
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
            />
          </label>
          <div className="row">
            <label className="muted small">
              <input
                type="checkbox"
                data-testid="advisor-asr"
                checked={asr}
                onChange={(event) => setAsr(event.target.checked)}
              />{" "}
              这是浏览器语音识别文本（回退，服务器未使用 ASR）
            </label>
            <button type="button" data-testid="advisor-voice" onClick={voiceInput}>
              语音输入（浏览器，回退）
            </button>
            <button className="primary" data-testid="advisor-ask" disabled={busy || !question.trim()}>
              提问
            </button>
          </div>
        </form>
      )}

      {current && (
        <div className="panel stack" data-testid="advisor-answer">
          <span className="badge queued" data-testid="advisor-answer-label">{label}</span>
          <strong>{current.question}</strong>
          <p className="note-body" style={{ whiteSpace: "pre-wrap" }}>
            {current.answer}
          </p>
          {current.answerable === false && (
            <span className="muted small" data-testid="advisor-unanswerable">
              转写中没有足够信息回答这个问题。
            </span>
          )}
          {current.input_note && (
            <span className="muted small">{current.input_note}</span>
          )}
          {current.citations.length > 0 && (
            <ul className="list">
              {current.citations.map((citation) => (
                <li key={`${citation.segment_id}-${citation.quote}`} className="small" data-testid="advisor-citation">
                  <span className="muted">
                    {clock(citation.start_ms)} · {citation.speaker_id} ·
                  </span>{" "}
                  “{citation.quote}”
                </li>
              ))}
            </ul>
          )}
          {current.dropped_citations > 0 && (
            <span className="muted small" data-testid="advisor-dropped">
              已丢弃 {current.dropped_citations} 条无法回查的引用。
            </span>
          )}
          <div className="row">
            <button data-testid="advisor-tts" onClick={() => speak(current.answer)}>
              浏览器朗读（回退）
            </button>
            <span className="muted small" data-testid="advisor-tts-note">
              服务器 TTS 不可用，此按钮使用浏览器语音合成。
            </span>
          </div>
        </div>
      )}

      {turns.length > 0 && (
        <details>
          <summary>历史问答（{resource.data?.total ?? turns.length}）</summary>
          <ul className="list">
            {turns.map((turn) => (
              <li key={turn.id} className="small" data-testid="advisor-turn">
                <strong>{turn.question}</strong>
                <div>{turn.answer}</div>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

// --- panel ------------------------------------------------------------------------------------

export function MeetingRecordingPanel({
  projectId,
  meetingId,
  canWrite,
}: {
  projectId: string;
  meetingId: string;
  canWrite: boolean;
}) {
  const resource = useResource(
    () => api<RecordingStatus>(`/projects/${projectId}/meetings/${meetingId}/recording`),
    `${projectId}:${meetingId}:recording`,
  );

  return (
    <div className="stack" data-testid="recording-panel">
      {resource.loading && <Loading />}
      {resource.error && <ErrorNotice error={resource.error} onRetry={resource.reload} />}
      {resource.data && (
        <>
          <RecordingSection
            projectId={projectId}
            meetingId={meetingId}
            status={resource.data}
            canWrite={canWrite}
            reload={resource.reload}
          />
          <TranscriptSection
            projectId={projectId}
            meetingId={meetingId}
            canWrite={canWrite}
            status={resource.data}
            reloadStatus={resource.reload}
          />
          <MinutesSection projectId={projectId} meetingId={meetingId} canWrite={canWrite} />
          <AdvisorSection projectId={projectId} meetingId={meetingId} canWrite={canWrite} />
        </>
      )}
    </div>
  );
}
