"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";

import { ErrorNotice } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type { Answer, Evidence, Paper } from "@/lib/types";

const UNAVAILABLE_REASONS: Record<string, string> = {
  no_file: "没有 PDF",
  not_parsed: "尚未解析",
  no_text: "没有解析出文本",
};

type ReaderSelection = {
  blockId: string;
  start: number;
  end: number;
  pageNo: number;
  text: string;
};

type Turn = { question: string; answer: Answer };
type Conversation = { scope: string; turns: Turn[] };
const MAX_HISTORY = 4;

type ReaderScope = {
  paperId: string;
  versionId: string;
  versionNo: number;
  unavailable: string | null;
  selection?: ReaderSelection;
  onLocate: (evidence: Evidence) => boolean;
};

/** Every string from the model or the papers is rendered as text, never as markup. */
export function AskPanel({ projectId, papers, reader }: {
  projectId: string;
  papers?: Paper[];
  reader?: ReaderScope;
}) {
  const readable = papers?.filter((paper) => paper.current_version?.current_parse_job_id) ?? [];
  const [chosen, setChosen] = useState<string[]>([]);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [focus, setFocus] = useState<ReaderSelection | undefined>();
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [activeTurn, setActiveTurn] = useState<number | null>(null);
  const scope = reader
    ? JSON.stringify([reader.versionId, focus?.blockId, focus?.start, focus?.end])
    : JSON.stringify(readable
        .filter((paper) => chosen.length === 0 || chosen.includes(paper.id))
        .map((paper) => [paper.id, paper.current_version?.current_parse_job_id])
        .sort(([a], [b]) => (a ?? "").localeCompare(b ?? "")));
  const turns = conversation?.scope === scope ? conversation.turns : [];
  const selectedTurn = activeTurn ?? turns.length - 1;
  const answer = turns[selectedTurn]?.answer;

  function resetConversation() {
    setConversation(null);
    setActiveTurn(null);
    setError(null);
  }

  function setSelection(selection?: ReaderSelection) {
    setFocus(selection);
    resetConversation();
  }

  function toggle(id: string) {
    resetConversation();
    setChosen((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    );
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const asked = question.trim();
    const history = turns.slice(-MAX_HISTORY).map((turn) => ({
      question: turn.question,
      answer: Array.from(turn.answer.segments.filter((segment) => segment.supported)
        .map((segment) => segment.text).join("\n")).slice(0, 2400).join(""),
    }));
    const body = { question: asked, history: history.length > 0 ? history : undefined };
    try {
      const base = `/projects/${projectId}`;
      const result = reader
        ? await sendJson<Answer>(
            `${base}/papers/${reader.paperId}/versions/${reader.versionId}/ask`,
            "POST",
            {
              ...body,
              selection: focus
                ? { block_id: focus.blockId, start: focus.start, end: focus.end }
                : undefined,
            },
          )
        : await sendJson<Answer>(`${base}/ask`, "POST", {
            ...body,
            paper_ids: chosen.length > 0 ? chosen : undefined,
          });
      setConversation({ scope, turns: [...turns, { question: asked, answer: result }].slice(-5) });
      setActiveTurn(null);
      setQuestion("");
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className={reader ? "stack" : "panel"} data-testid="ask-panel"
      aria-label={reader ? "阅读助手" : "向文献提问"}>
      <h2>{reader ? `阅读助手 · v${reader.versionNo}` : "向文献提问"}</h2>
      <p className="muted small" data-testid="ask-privacy">
        提问时，你的问题和{focus ? "当前选区" : reader ? "正在阅读的 PDF 版本的解析文本" : "所选文献的解析文本"}会发送给配置的 Anthropic 兼容模型服务。追问还会发送最近四轮上下文。请核对回答所附的原文。
      </p>
      {reader?.unavailable && <div className="notice info small" role="status">{reader.unavailable}</div>}
      <form className="stack" onSubmit={submit}>
        {(reader?.selection || focus) && (
          <div className="stack">
            {focus && (
              <div className="notice info small" data-testid="ask-selected-text">
                <strong>选区 · 第 {focus.pageNo} 页</strong>
                <span>{focus.text}</span>
              </div>
            )}
            <div className="row">
              {reader?.selection && (
                <button type="button" disabled={busy} onClick={() => setSelection(reader.selection)}>
                  用选区提问
                </button>
              )}
              {focus && (
                <button type="button" disabled={busy} onClick={() => setSelection()}>
                  使用整版
                </button>
              )}
            </div>
          </div>
        )}
        {!reader && readable.length > 0 && (
          <fieldset className="stack" style={{ border: "none", padding: 0, margin: 0 }}>
            <legend className="muted small">范围（不选则使用全部已解析的文献）</legend>
            {readable.map((paper) => (
              <label key={paper.id} className="row" style={{ width: "auto" }}>
                <input
                  type="checkbox"
                  style={{ width: "auto" }}
                  checked={chosen.includes(paper.id)}
                  disabled={busy}
                  onChange={() => toggle(paper.id)}
                />
                <span>{paper.title ?? "（标题未知）"}</span>
              </label>
            ))}
          </fieldset>
        )}
        <label>
          {turns.length ? "追问" : "问题"}
          <textarea
            data-testid="ask-question"
            value={question}
            maxLength={2000}
            disabled={busy || Boolean(reader?.unavailable)}
            onChange={(event) => setQuestion(event.target.value)}
          />
        </label>
        <div className="row">
          <button className="primary" data-testid="ask-submit" disabled={busy || !question.trim() || Boolean(reader?.unavailable)}>
            {busy ? "等待回答…" : turns.length ? "继续追问" : "提问"}
          </button>
          {turns.length > 0 && (
            <button type="button" disabled={busy} onClick={resetConversation}>新对话</button>
          )}
        </div>
      </form>
      {error && (
        <div data-testid="ask-error">
          <ErrorNotice error={error} />
        </div>
      )}
      {turns.length > 1 && (
        <details data-testid="ask-conversation">
          <summary>本次对话（{turns.length} 轮）</summary>
          <ol className="list">
            {turns.map((turn, index) => (
              <li key={index}>
                <button type="button" aria-pressed={index === selectedTurn}
                  onClick={() => setActiveTurn(index)}>
                  {turn.question}
                </button>
              </li>
            ))}
          </ol>
        </details>
      )}
      {answer && <AnswerView answer={answer} projectId={projectId} onLocate={reader?.onLocate} />}
    </section>
  );
}

export function EvidenceList({ evidence, projectId, onLocate }: {
  evidence: Evidence[]; projectId: string; onLocate?: ReaderScope["onLocate"];
}) {
  return (
    <ul className="list">
      {evidence.map((item) => (
        <li className="list-item" key={JSON.stringify([item.block_id, item.range])}>
          <span className="muted small">
            {item.paper_title ?? "（标题未知）"} · 第 {item.page_no} 页
          </span>
          <blockquote style={{ margin: 0, whiteSpace: "pre-wrap" }} data-testid="ask-evidence-text">
            {item.text}
          </blockquote>
          <Link
            data-testid="ask-evidence-link"
            onNavigate={(event) => {
              if (onLocate?.(item)) event.preventDefault();
            }}
            href={`/projects/${projectId}/papers/${item.paper_id}?${new URLSearchParams({
              block: item.block_id,
              version: item.version_id,
              ...(item.range ? { start: String(item.range[0]), end: String(item.range[1]) } : {}),
            })}`}
          >
            在阅读器中定位
          </Link>
        </li>
      ))}
    </ul>
  );
}

export function AnswerView({ answer, projectId, onLocate }: {
  answer: Answer; projectId: string; onLocate?: ReaderScope["onLocate"];
}) {
  return (
    <div className="stack" data-testid="ask-answer">
      {answer.retrieved && <p className="muted small">从全文索引选取相关段落</p>}
      {!answer.answerable && (
        <div className="empty" data-testid="ask-unanswerable">
          所选文献里没有找到依据
        </div>
      )}
      {answer.segments.map((segment, index) => (
        <div className="list-item" key={index} data-testid="ask-segment">
          <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{segment.text}</p>
          {segment.supported ? (
            <details data-testid="ask-evidence">
              <summary>有依据（{segment.evidence.length} 处原文）</summary>
              <EvidenceList evidence={segment.evidence} projectId={projectId} onLocate={onLocate} />
            </details>
          ) : (
            <span className="badge queued" data-testid="ask-unsupported">
              无出处
            </span>
          )}
        </div>
      ))}
      {answer.dropped_citations > 0 && (
        <span className="muted small" data-testid="ask-dropped">
          模型给出了 {answer.dropped_citations} 个无效的出处编号，已丢弃。
        </span>
      )}
      {answer.unavailable.length > 0 && (
        <span className="muted small" data-testid="ask-unavailable">
          未用于回答：
          {answer.unavailable
            .map(
              (item) =>
                `${item.paper_title ?? "（标题未知）"}（${UNAVAILABLE_REASONS[item.reason] ?? item.reason}）`,
            )
            .join("，")}
        </span>
      )}
      <span className="muted small">
        模型：{answer.model}
        {answer.usage.input_tokens !== null && ` · 输入 ${answer.usage.input_tokens} token`}
        {answer.usage.output_tokens !== null && ` · 输出 ${answer.usage.output_tokens} token`}
      </span>
    </div>
  );
}
