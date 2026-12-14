"use client";

import JSZip from "jszip";
import { type FormEvent, useEffect, useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type {
  ImportedAskOut,
  ImportedPresentation,
  ImportedPresentationDetail,
  ImportedQuestion,
  ImportedQuestionList,
  ImportedTurn,
  Meeting,
  PresentationEvidence,
} from "@/lib/types";

const AI_LABEL = "AI 模拟提问";

/** The browser reads the same OOXML package with JSZip before the server parses it. */
async function pptxSlideCount(file: File): Promise<number> {
  try {
    const zip = await JSZip.loadAsync(file);
    return Object.keys(zip.files).filter((name) => /^ppt\/slides\/slide\d+\.xml$/.test(name))
      .length;
  } catch {
    throw new ApiFailure(422, "pptx_parse_failed", "无法读取这个 PPTX，请确认文件未损坏。");
  }
}

async function uploadPresentation(
  projectId: string,
  meetingId: string,
  file: File,
): Promise<ImportedPresentationDetail> {
  if (/\.pptx$/i.test(file.name) && (await pptxSlideCount(file)) === 0) {
    throw new ApiFailure(422, "pptx_parse_failed", "这个 PPTX 里没有幻灯片。");
  }
  const query = new URLSearchParams({ filename: file.name });
  let response: Response;
  try {
    response = await fetch(
      `/api/v1/projects/${projectId}/meetings/${meetingId}/presentations?${query}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      },
    );
  } catch {
    throw new ApiFailure(0, "backend_unreachable", "network error");
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const error = payload?.error;
    throw new ApiFailure(
      response.status,
      error?.code ?? "backend_unreachable",
      error?.message ?? `HTTP ${response.status}`,
      error?.details ?? {},
      error?.request_id ?? null,
    );
  }
  return (await response.json()) as ImportedPresentationDetail;
}

function evidenceHref(projectId: string, evidence: PresentationEvidence): string {
  return evidence.kind === "paper_block"
    ? `/projects/${projectId}/papers/${evidence.source_id}`
    : `/projects/${projectId}/planning#notes`;
}

function Citations({
  projectId,
  citations,
}: {
  projectId: string;
  citations: { slide_number: number; quote: string; evidence: PresentationEvidence[] }[];
}) {
  if (citations.length === 0) {
    return null;
  }
  return (
    <ul className="list">
      {citations.map((citation, index) => (
        <li key={`${citation.slide_number}-${index}`} data-testid="ppt-citation">
          <a href={`#ppt-slide-${citation.slide_number}`}>
            第 {citation.slide_number} 页
          </a>
          <blockquote className="small">“{citation.quote}”</blockquote>
          {citation.evidence.map((item) => (
            <p key={`${item.kind}-${item.source_id}-${item.quote}`} className="muted small">
              <a href={evidenceHref(projectId, item)}>{item.title}</a>
              {item.page_no != null ? ` · 第 ${item.page_no} 页` : ""}
              {` · “${item.quote}”`}
            </p>
          ))}
        </li>
      ))}
    </ul>
  );
}

function FollowUp({
  projectId,
  meetingId,
  presentationId,
  questionId,
  canWrite,
}: {
  projectId: string;
  meetingId: string;
  presentationId: string;
  questionId: string;
  canWrite: boolean;
}) {
  const base =
    `/projects/${projectId}/meetings/${meetingId}/presentations/${presentationId}` +
    `/questions/${questionId}/turns`;
  const [turns, setTurns] = useState<ImportedTurn[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  useEffect(() => {
    let alive = true;
    api<ImportedTurn[]>(base)
      .then((rows) => {
        if (alive) setTurns(rows);
      })
      .catch((failure) => {
        if (alive && failure instanceof ApiFailure && failure.status !== 404) {
          setError(failure);
        }
      });
    return () => {
      alive = false;
    };
  }, [base]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!draft.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const data = await sendJson<ImportedAskOut>(base, "POST", { question: draft });
      setTurns((current) => [...current, ...data.turns]);
      setDraft("");
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      {turns.length > 0 && (
        <ul className="list" data-testid="ppt-turns">
          {turns.map((turn) => (
            <li key={turn.id} data-testid="ppt-turn" data-role={turn.role}>
              <div className="row-between">
                <strong>{turn.role === "user" ? "我的追问" : "回答"}</strong>
                {turn.ai_generated && (
                  <span className="badge" data-testid="ppt-ai-label">
                    {turn.ai_label ?? AI_LABEL}
                  </span>
                )}
              </div>
              <p>{turn.body}</p>
              <Citations projectId={projectId} citations={turn.citations} />
              {turn.dropped_citations > 0 && (
                <p className="notice warn small" data-testid="ppt-dropped">
                  已丢弃 {turn.dropped_citations} 条无法核对的引用。
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
      {canWrite && (
        <form className="row" onSubmit={(event) => void submit(event)}>
          <label>
            追问
            <input
              data-testid="ppt-ask-input"
              value={draft}
              maxLength={2000}
              disabled={busy}
              placeholder="只根据已导入幻灯片和项目资料回答"
              onChange={(event) => setDraft(event.target.value)}
            />
          </label>
          <button className="primary" disabled={busy || !draft.trim()} data-testid="ppt-ask-submit">
            {busy ? "回答中…" : "追问"}
          </button>
        </form>
      )}
      {error && <ErrorNotice error={error} />}
    </div>
  );
}

function QuestionCard({
  projectId,
  meetingId,
  presentationId,
  question,
  canWrite,
}: {
  projectId: string;
  meetingId: string;
  presentationId: string;
  question: ImportedQuestion;
  canWrite: boolean;
}) {
  return (
    <article className="list-item" data-testid="ppt-question">
      <div className="row-between">
        <strong>{question.question}</strong>
        <span className="badge" data-testid="ppt-ai-label">
          {question.ai_label || AI_LABEL}
        </span>
      </div>
      <p className="muted small">
        第 {question.slide_number} 页 · {question.rationale || "模拟听众问题"}
      </p>
      <blockquote>“{question.quote}”</blockquote>
      {question.evidence.length > 0 && (
        <ul className="list">
          {question.evidence.map((item) => (
            <li key={`${item.kind}-${item.source_id}-${item.quote}`}>
              <a href={evidenceHref(projectId, item)}>{item.title}</a>
              {item.page_no != null ? ` · 第 ${item.page_no} 页` : ""}
              {` · “${item.quote}”`}
            </li>
          ))}
        </ul>
      )}
      {question.dropped_citations > 0 && (
        <p className="notice warn small" data-testid="ppt-dropped">
          已丢弃 {question.dropped_citations} 条无法核对的引用。
        </p>
      )}
      <FollowUp
        projectId={projectId}
        meetingId={meetingId}
        presentationId={presentationId}
        questionId={question.id}
        canWrite={canWrite}
      />
    </article>
  );
}

export function MeetingPptImport({
  projectId,
  canWrite,
  meetings,
}: {
  projectId: string;
  canWrite: boolean;
  meetings: Meeting[];
}) {
  const [meetingId, setMeetingId] = useState("");
  const [presentations, setPresentations] = useState<ImportedPresentation[] | null>(null);
  const [presentationId, setPresentationId] = useState("");
  const [detail, setDetail] = useState<ImportedPresentationDetail | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [generationDropped, setGenerationDropped] = useState<number | null>(null);

  const meetingIds = meetings.map((meeting) => meeting.id).join(",");

  // The panel lives next to the meeting list, so a meeting created there appears immediately.
  useEffect(() => {
    if (meetings.some((meeting) => meeting.id === meetingId)) return;
    const first = meetings.find((meeting) => !meeting.cancelled_at) ?? meetings[0];
    setMeetingId(first?.id ?? "");
  }, [meetingIds, meetings, meetingId]);

  useEffect(() => {
    if (!meetingId) {
      setPresentations(null);
      setPresentationId("");
      setDetail(null);
      return;
    }
    let alive = true;
    setPresentations(null);
    setPresentationId("");
    setDetail(null);
    api<ImportedPresentation[]>(`/projects/${projectId}/meetings/${meetingId}/presentations`)
      .then((rows) => {
        if (!alive) return;
        setPresentations(rows);
        if (rows.length > 0) setPresentationId(rows[rows.length - 1].id);
      })
      .catch((failure) => {
        if (alive) setError(failure as ApiFailure);
      });
    return () => {
      alive = false;
    };
  }, [projectId, meetingId]);

  useEffect(() => {
    if (!presentationId) {
      setDetail(null);
      return;
    }
    let alive = true;
    api<ImportedPresentationDetail>(
      `/projects/${projectId}/meetings/${meetingId}/presentations/${presentationId}`,
    )
      .then((loaded) => {
        if (alive) setDetail(loaded);
      })
      .catch((failure) => {
        if (alive) setError(failure as ApiFailure);
      });
    return () => {
      alive = false;
    };
  }, [projectId, meetingId, presentationId]);

  async function upload() {
    if (!file || !meetingId) return;
    setBusy(true);
    setError(null);
    setGenerationDropped(null);
    try {
      const loaded = await uploadPresentation(projectId, meetingId, file);
      setDetail(loaded);
      setPresentationId(loaded.presentation.id);
      setFile(null);
      const rows = await api<ImportedPresentation[]>(
        `/projects/${projectId}/meetings/${meetingId}/presentations`,
      );
      setPresentations(rows);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function generate() {
    if (!detail) return;
    setBusy(true);
    setError(null);
    setGenerationDropped(null);
    try {
      const data = await sendJson<ImportedQuestionList>(
        `/projects/${projectId}/meetings/${meetingId}/presentations/${detail.presentation.id}/questions`,
        "POST",
      );
      setDetail((current) =>
        current
          ? {
              ...current,
              questions: data.questions,
              presentation: { ...current.presentation, question_count: data.questions.length },
            }
          : current,
      );
      setGenerationDropped(data.dropped_citations);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" id="meeting-ppt-import" data-testid="meeting-ppt-import">
      <h2>PPT 导入与模拟提问</h2>
      <p className="muted small">
        按页提取标题、正文和讲稿，生成可逐字核对的听众问题；引用需命中该页文字或本项目证据。
        图片、图表和宏不读取，不做 OCR。
      </p>
      {error && <ErrorNotice error={error} />}
      {meetings.length === 0 && (
        <div className="empty" data-testid="ppt-no-meeting">
          请先在“组会”中登记一个组会，再导入演示文稿。
        </div>
      )}
      {meetings.length > 0 && (
        <div className="stack">
          <label>
            选择组会
            <select
              data-testid="ppt-meeting-select"
              value={meetingId}
              onChange={(event) => setMeetingId(event.target.value)}
            >
              {meetings.map((meeting) => (
                <option key={meeting.id} value={meeting.id}>
                  {meeting.title}
                  {meeting.starts_at ? ` · ${formatTime(meeting.starts_at)}` : ""}
                </option>
              ))}
            </select>
          </label>
          {canWrite && (
            <div className="row">
              <label>
                导入演示文稿（.pptx / .pdf / .txt / .md）
                <input
                  data-testid="ppt-file"
                  type="file"
                  accept=".pptx,.pdf,.txt,.md"
                  disabled={busy || !meetingId}
                  onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                />
              </label>
              <button
                className="primary"
                data-testid="ppt-upload"
                disabled={busy || !file || !meetingId}
                onClick={() => void upload()}
              >
                {busy ? "解析中…" : "上传并解析"}
              </button>
            </div>
          )}
          {presentations === null && meetingId && <Loading label="加载演示文稿…" />}
          {presentations !== null && presentations.length === 0 && (
            <div className="empty" data-testid="ppt-empty">
              还没有导入演示文稿。
            </div>
          )}
          {presentations !== null && presentations.length > 0 && (
            <ul className="list">
              {presentations.map((presentation) => (
                <li key={presentation.id} data-testid="ppt-presentation">
                  <button
                    className={presentation.id === presentationId ? "primary" : undefined}
                    onClick={() => setPresentationId(presentation.id)}
                  >
                    {presentation.filename}
                  </button>
                  <span className="muted small">
                    {presentation.slide_count} 页 · 问题 {presentation.question_count} ·{" "}
                    {formatTime(presentation.created_at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {detail && (
            <div className="stack" data-testid="ppt-detail">
              <div className="row-between">
                <strong>{detail.presentation.filename}</strong>
                {canWrite && (
                  <button
                    className="primary"
                    data-testid="ppt-generate"
                    disabled={busy}
                    onClick={() => void generate()}
                  >
                    {busy ? "生成中…" : "按页生成模拟问题"}
                  </button>
                )}
              </div>
              {generationDropped !== null && generationDropped > 0 && (
                <p className="notice warn small" data-testid="ppt-dropped">
                  本次生成丢弃了 {generationDropped} 条无法核对的引用。
                </p>
              )}
              <nav className="row" aria-label="幻灯片">
                {detail.slides.map((slide) => (
                  <a
                    key={slide.slide_number}
                    href={`#ppt-slide-${slide.slide_number}`}
                    data-testid="ppt-slide"
                  >
                    第 {slide.slide_number} 页
                  </a>
                ))}
              </nav>
              {detail.questions.length === 0 && (
                <div className="empty" data-testid="ppt-questions-empty">
                  还没有生成问题。
                </div>
              )}
              {detail.slides.map((slide) => {
                const questions = detail.questions.filter(
                  (question) => question.slide_number === slide.slide_number,
                );
                return (
                  <section
                    key={slide.slide_number}
                    id={`ppt-slide-${slide.slide_number}`}
                    className="stack"
                    data-testid="ppt-slide-section"
                  >
                    <h3>
                      第 {slide.slide_number} 页 · {slide.title || "（无标题）"}
                    </h3>
                    {slide.body && <p>{slide.body}</p>}
                    {slide.notes && (
                      <p className="muted small">讲稿：{slide.notes}</p>
                    )}
                    {questions.length === 0 ? (
                      <p className="muted small">这一页还没有问题。</p>
                    ) : (
                      questions.map((question) => (
                        <QuestionCard
                          key={question.id}
                          projectId={projectId}
                          meetingId={meetingId}
                          presentationId={detail.presentation.id}
                          question={question}
                          canWrite={canWrite}
                        />
                      ))
                    )}
                  </section>
                );
              })}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
