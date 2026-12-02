"use client";

import { type FormEvent, useState } from "react";

import { EvidenceList } from "@/components/AskPanel";
import { type Choices, EMPTY, FieldInputs, type Fields } from "@/components/Tasks";
import { STATUS_LABELS } from "@/lib/taskLabels";
import { ErrorNotice } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type { TaskDraft, TaskDrafts as Drafts } from "@/lib/types";

type Row = { draft: TaskDraft; fields: Fields; state: "open" | "accepted" | "ignored" };

function fieldsOf(draft: TaskDraft): Fields {
  return {
    ...EMPTY,
    title: draft.title,
    description: draft.description,
    priority: draft.priority,
    paper_id: draft.evidence[0]?.paper_id ?? "",
  };
}

function DraftCard({
  row,
  index,
  projectId,
  choices,
  onChange,
  onAccepted,
}: {
  row: Row;
  index: number;
  projectId: string;
  choices: Choices;
  onChange: (next: Row) => void;
  onAccepted: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const { draft, fields } = row;

  async function accept(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/tasks`, "POST", {
        title: fields.title,
        description: fields.description,
        priority: fields.priority,
        assignee_id: fields.assignee_id || null,
        due_date: fields.due_date || null,
        paper_id: fields.paper_id || null,
        origin: "ai_draft",
      });
      onChange({ ...row, state: "accepted" });
      await onAccepted();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  if (row.state === "accepted") {
    return (
      <li className="list-item" data-testid="draft" data-state="accepted">
        <strong className="note-body">{fields.title}</strong>
        <span className="muted small" data-testid="draft-accepted">
          已加入任务
        </span>
      </li>
    );
  }
  return (
    <li className="list-item" data-testid="draft" data-state="open">
      <span className="muted small">草案 {index + 1}</span>
      <form className="stack" onSubmit={(event) => void accept(event)}>
        <FieldInputs
          value={fields}
          onChange={(next) => onChange({ ...row, fields: next })}
          choices={choices}
          disabled={busy}
        />
        <p className="note-body small" data-testid="draft-rationale">
          理由：{draft.rationale}
        </p>
        {draft.after_tasks.length > 0 && (
          <span className="small" data-testid="draft-after-tasks">
            先完成：
            {draft.after_tasks
              .map((task) => `${task.title}（${STATUS_LABELS[task.status]}）`)
              .join("、")}
          </span>
        )}
        {draft.after_drafts.length > 0 && (
          <span className="small" data-testid="draft-after-drafts">
            排在草案 {draft.after_drafts.map((n) => n + 1).join("、")} 之后
          </span>
        )}
        {draft.supported ? (
          <details>
            <summary className="small">文献出处（{draft.evidence.length}）</summary>
            <EvidenceList evidence={draft.evidence} projectId={projectId} />
          </details>
        ) : (
          <span className="badge queued" data-testid="draft-unsupported">
            无文献出处
          </span>
        )}
        <div className="row">
          <button
            className="primary"
            data-testid="draft-accept"
            disabled={busy || fields.title.trim() === ""}
          >
            接受
          </button>
          <button
            type="button"
            data-testid="draft-ignore"
            disabled={busy}
            onClick={() => onChange({ ...row, state: "ignored" })}
          >
            忽略
          </button>
        </div>
      </form>
      {error && <ErrorNotice error={error} />}
    </li>
  );
}

/** Drafts live only on this page: nothing is stored until a member accepts one (specs/015). */
export function TaskDrafts({
  projectId,
  choices,
  onAccepted,
}: {
  projectId: string;
  choices: Choices;
  onAccepted: () => Promise<void>;
}) {
  const [language, setLanguage] = useState<"zh" | "en">("zh");
  const [papers, setPapers] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [result, setResult] = useState<Drafts | null>(null);
  const [rows, setRows] = useState<Row[]>([]);

  async function generate() {
    setBusy(true);
    setError(null);
    setResult(null);
    setRows([]);
    try {
      const data = await sendJson<Drafts>(`/projects/${projectId}/task-drafts`, "POST", {
        language,
        paper_ids: papers,
      });
      setResult(data);
      setRows(data.drafts.map((draft) => ({ draft, fields: fieldsOf(draft), state: "open" })));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const visible = rows
    .map((row, index) => ({ row, index }))
    .filter((x) => x.row.state !== "ignored");
  return (
    <details className="stack" data-testid="drafts-panel">
      <summary>AI 任务草案</summary>
      <p className="muted small" data-testid="drafts-privacy">
        生成时，项目目标、背景、未完成任务的标题和所选文献的全部解析文本会发送给 Anthropic
        的模型服务。草案由模型生成，不会自动保存，逐条确认后才会加入任务。
      </p>
      {choices.papers.length > 0 && (
        <label>
          参考文献（可不选，按住 Ctrl 或 ⌘ 多选）
          <select
            multiple
            data-testid="drafts-papers"
            value={papers}
            onChange={(event) =>
              setPapers([...event.target.selectedOptions].map((option) => option.value))
            }
          >
            {choices.papers.map((paper) => (
              <option key={paper.id} value={paper.id}>
                {paper.title}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="row">
        <select
          aria-label="草案语言"
          value={language}
          onChange={(event) => setLanguage(event.target.value as "zh" | "en")}
          style={{ width: "auto" }}
        >
          <option value="zh">中文</option>
          <option value="en">English</option>
        </select>
        <button data-testid="drafts-generate" disabled={busy} onClick={() => void generate()}>
          {busy ? "生成中…" : "生成任务草案"}
        </button>
      </div>
      {error && (
        <div data-testid="drafts-error">
          <ErrorNotice error={error} />
        </div>
      )}
      {result && (
        <div className="stack" data-testid="drafts-result">
          {result.drafts.length === 0 && <div className="empty">模型这次没有提出任务草案</div>}
          {result.tasks_open > result.tasks_sent && (
            <span className="muted small">
              未完成任务共 {result.tasks_open} 个，只发送了最紧要的 {result.tasks_sent} 个。
            </span>
          )}
          {result.dropped_drafts > 0 && (
            <span className="muted small" data-testid="drafts-dropped">
              另有 {result.dropped_drafts} 条草案不合要求或与已有任务重名，已舍弃。
            </span>
          )}
          <ul className="list">
            {visible.map(({ row, index }) => (
              <DraftCard
                key={index}
                row={row}
                index={index}
                projectId={projectId}
                choices={choices}
                onChange={(next) =>
                  setRows((current) => current.map((item, at) => (at === index ? next : item)))
                }
                onAccepted={onAccepted}
              />
            ))}
          </ul>
        </div>
      )}
    </details>
  );
}
