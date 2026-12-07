"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";

import { ErrorNotice } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { CopilotAnswer, CopilotEvidence, Project } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const MAX_HISTORY = 4;
const MAX_ANSWER_CHARS = 2400;

const KIND_LABELS: Record<CopilotEvidence["kind"], string> = {
  project: "项目",
  paper: "文献",
  task: "任务",
  note: "笔记",
  meeting: "组会",
  event: "活动",
};

const TOOL_LABELS: Record<string, string> = {
  projects: "项目",
  papers: "文献",
  tasks: "任务",
  notes: "笔记",
  meetings: "组会",
  events: "活动",
};

type Turn = { question: string; answer: CopilotAnswer };

/** The workspace/project-level assistant. Conversation state lives only in this component. */
export function WorkspaceCopilot({
  workspaceId,
  project,
}: {
  workspaceId: string;
  project?: { id: string; name: string };
}) {
  const projects = useResource(
    () =>
      project
        ? Promise.resolve([] as Project[])
        : api<Project[]>(`/workspaces/${workspaceId}/projects`),
    `copilot-projects:${workspaceId}:${project?.id ?? ""}`,
  );
  const [projectId, setProjectId] = useState(project?.id ?? "");
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [activeTurn, setActiveTurn] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  const current = turns[activeTurn ?? turns.length - 1];

  function changeScope(value: string) {
    setProjectId(value);
    setTurns([]);
    setActiveTurn(null);
    setError(null);
  }

  function resetConversation() {
    setTurns([]);
    setActiveTurn(null);
    setError(null);
  }

  async function run(asked: string) {
    if (!asked) {
      return;
    }
    setBusy(true);
    setError(null);
    const history = turns.slice(-MAX_HISTORY).map((turn) => ({
      question: turn.question,
      answer: turn.answer.segments
        .filter((segment) => segment.supported)
        .map((segment) => segment.text)
        .join("\n")
        .slice(0, MAX_ANSWER_CHARS),
    }));
    try {
      const result = await sendJson<CopilotAnswer>(
        `/workspaces/${workspaceId}/copilot`,
        "POST",
        {
          question: asked,
          project_id: projectId || undefined,
          history: history.length > 0 ? history : undefined,
        },
      );
      setTurns([...turns, { question: asked, answer: result }].slice(-5));
      setActiveTurn(null);
      setQuestion("");
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void run(question.trim());
  }

  return (
    <section className="panel" data-testid="copilot-panel" aria-label="Research Copilot 全局助手">
      <h2>Research Copilot 全局助手</h2>
      <p className="muted small" data-testid="copilot-privacy">
        提问时，你的问题和这里的项目、文献、任务、笔记、组会与活动摘要会发送给配置的模型服务；
        追问还会发送最近四轮上下文。每个回答都附带服务端核对过的依据，请以依据为准。
      </p>
      {!project && projects.error && (
        <div data-testid="copilot-projects-error">
          <ErrorNotice error={projects.error} />
          <p className="muted small">项目列表加载失败；本次提问会按整个工作区检索。</p>
        </div>
      )}
      {!project && (projects.data?.length ?? 0) > 0 && (
        <label style={{ width: "auto" }}>
          范围（可选）
          <select
            data-testid="copilot-scope"
            value={projectId}
            disabled={busy}
            onChange={(event) => changeScope(event.target.value)}
          >
            <option value="">整个工作区</option>
            {projects.data?.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {project && (
        <p className="muted small" data-testid="copilot-scope">
          范围：{project.name}
        </p>
      )}
      <form className="stack" onSubmit={submit}>
        <label>
          {turns.length > 0 ? "追问" : "问题"}
          <textarea
            data-testid="copilot-question"
            value={question}
            maxLength={2000}
            disabled={busy}
            onChange={(event) => setQuestion(event.target.value)}
            placeholder="例如：这周有哪些任务还没完成？"
          />
        </label>
        <div className="row">
          <button
            className="primary"
            data-testid="copilot-submit"
            disabled={busy || !question.trim()}
          >
            {busy ? "等待回答…" : turns.length > 0 ? "继续追问" : "提问"}
          </button>
          {turns.length > 0 && (
            <button type="button" data-testid="copilot-new" disabled={busy} onClick={resetConversation}>
              新对话
            </button>
          )}
        </div>
      </form>
      {error && (
        <div data-testid="copilot-error">
          <ErrorNotice
            error={error}
            onRetry={question.trim() ? () => void run(question.trim()) : undefined}
          />
        </div>
      )}
      {turns.length > 1 && (
        <details data-testid="copilot-conversation">
          <summary>本次对话（{turns.length} 轮）</summary>
          <ol className="list">
            {turns.map((turn, index) => (
              <li key={index}>
                <button
                  type="button"
                  aria-pressed={index === (activeTurn ?? turns.length - 1)}
                  onClick={() => setActiveTurn(index)}
                >
                  {turn.question}
                </button>
              </li>
            ))}
          </ol>
        </details>
      )}
      {current && <CopilotAnswerView answer={current.answer} />}
    </section>
  );
}

function CopilotAnswerView({ answer }: { answer: CopilotAnswer }) {
  const scope =
    answer.scope.project_name ?? `${answer.scope.workspace_name}（整个工作区）`;
  const tools = answer.tools.filter((tool) => tool.count > 0);
  return (
    <div className="stack" data-testid="copilot-answer">
      <span className="muted small" data-testid="copilot-answer-scope">
        范围：{scope}
      </span>
      {answer.status === "empty" && (
        <div className="empty" data-testid="copilot-empty">
          这个工作区还没有可用的项目、文献、任务、笔记、组会或活动。
        </div>
      )}
      {answer.status === "completed" && !answer.answerable && (
        <div className="empty" data-testid="copilot-empty">
          工作区里没有找到能回答这个问题的依据。
        </div>
      )}
      {answer.segments.map((segment, index) => (
        <div className="list-item" key={index} data-testid="copilot-segment">
          <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{segment.text}</p>
          {segment.supported ? (
            <details data-testid="copilot-evidence">
              <summary>有依据（{segment.evidence.length} 条）</summary>
              <ul className="list">
                {segment.evidence.map((item) => (
                  <li className="list-item" key={`${item.kind}:${item.id}`} data-testid="copilot-evidence-item">
                    <span className="muted small">
                      {KIND_LABELS[item.kind]} · {item.project_name ?? "工作区"}
                      {item.occurred_at ? ` · ${new Date(item.occurred_at).toLocaleString("zh-CN", { hour12: false })}` : ""}
                    </span>
                    <strong>{item.title}</strong>
                    <span className="muted small" style={{ whiteSpace: "pre-wrap" }}>
                      {item.detail}
                    </span>
                    <Link href={item.route} data-testid="copilot-evidence-link">
                      打开
                    </Link>
                  </li>
                ))}
              </ul>
            </details>
          ) : (
            <span className="badge queued" data-testid="copilot-unsupported">
              无出处
            </span>
          )}
        </div>
      ))}
      {answer.dropped_citations > 0 && (
        <span className="muted small" data-testid="copilot-dropped">
          模型给出了 {answer.dropped_citations} 个无效的出处，已丢弃。
        </span>
      )}
      {tools.length > 0 && (
        <span className="muted small" data-testid="copilot-tools">
          已读取：{tools.map((tool) => `${TOOL_LABELS[tool.name] ?? tool.name} ${tool.count}`).join("、")}
          {tools.some((tool) => tool.truncated) ? "（部分内容超出上限未发送）" : ""}
        </span>
      )}
      {answer.status === "completed" && (
        <span className="muted small">
          模型：{answer.model}
          {answer.usage?.input_tokens != null && ` · 输入 ${answer.usage.input_tokens} token`}
          {answer.usage?.output_tokens != null && ` · 输出 ${answer.usage.output_tokens} token`}
        </span>
      )}
    </div>
  );
}
