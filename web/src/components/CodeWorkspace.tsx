"use client";

import { type FormEvent, type ReactNode, useEffect, useState } from "react";

import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { ApiFailure, api, describeCode, fetchFile, sendJson } from "@/lib/api";
import type {
  CodeAssistAction,
  CodeAssistResult,
  CodeDiff,
  CodeFileContent,
  CodeFileSummary,
  CodeFileTree,
  CodeGitCommitPage,
  CodeGitStatus,
  CodeTestCommandLabel,
  CodeTestCommands,
  CodeTestRun,
  CodeTestRunPage,
  CodeTestRunStatus,
  CodeVersionPage,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const ACTIONS: Record<CodeAssistAction, string> = {
  generate: "生成代码",
  explain: "解释代码",
  debug: "调试分析",
  optimize: "优化建议",
};

const ACTION_HINT: Record<CodeAssistAction, string> = {
  generate: "描述要新增或改写的行为；输出只是未验证草案。",
  explain: "说明这段代码做什么，并逐条引用原文。",
  debug: "根据当前文件定位可能的问题，不假设已经运行过。",
  optimize: "提出可审阅的改动建议，不承诺性能或正确性。",
};

type MonacoProps = {
  height?: string | number;
  language?: string;
  value?: string;
  onChange?: (value: string | undefined) => void;
  options?: Record<string, unknown>;
};

type MonacoComponent = (props: MonacoProps) => ReactNode;

/** Monaco is loaded on demand so the rest of the workspace stays usable while it initialises. */
function CodeEditor({
  language,
  value,
  onChange,
}: {
  language: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const [Editor, setEditor] = useState<MonacoComponent | null>(null);
  const [failed, setFailed] = useState(false);
  const [plain, setPlain] = useState(false);
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const react = await import("@monaco-editor/react");
        const monaco = await import("monaco-editor");
        react.loader.config({ monaco });
        if (!cancelled) {
          setEditor(() => react.default as unknown as MonacoComponent);
        }
      } catch {
        if (!cancelled) {
          setFailed(true);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  if (!Editor || plain) {
    return (
      <div className="stack">
        {failed && (
          <p className="muted small">
            Monaco 编辑器未加载，已使用纯文本编辑器；保存与版本功能不受影响。
          </p>
        )}
        {Editor && (
          <div>
            <button type="button" onClick={() => setPlain(false)}>
              使用 Monaco 编辑器
            </button>
          </div>
        )}
        <textarea
          aria-label="文件内容"
          data-testid="code-editor-fallback"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          rows={20}
          spellCheck={false}
          style={{ fontFamily: "ui-monospace, monospace", width: "100%" }}
        />
      </div>
    );
  }
  return (
    <div data-testid="code-editor" className="stack">
      <div>
        <button type="button" onClick={() => setPlain(true)}>
          使用纯文本编辑器
        </button>
      </div>
      <Editor
        height="420px"
        language={language}
        value={value}
        onChange={(next) => onChange(next ?? "")}
        options={{
          ariaLabel: "文件内容",
          minimap: { enabled: false },
          fontSize: 13,
          scrollBeyondLastLine: false,
          wordWrap: "on",
          automaticLayout: true,
        }}
      />
    </div>
  );
}

type TreeDir = {
  name: string;
  dirs: TreeDir[];
  files: CodeFileSummary[];
};

function buildTree(items: CodeFileSummary[]): TreeDir {
  const root: TreeDir = { name: "", dirs: [], files: [] };
  for (const file of items) {
    const parts = file.path.split("/");
    let cursor = root;
    for (const part of parts.slice(0, -1)) {
      let next = cursor.dirs.find((dir) => dir.name === part);
      if (!next) {
        next = { name: part, dirs: [], files: [] };
        cursor.dirs.push(next);
      }
      cursor = next;
    }
    cursor.files.push(file);
  }
  const sort = (dir: TreeDir) => {
    dir.dirs.sort((left, right) => left.name.localeCompare(right.name));
    dir.files.sort((left, right) => left.path.localeCompare(right.path));
    dir.dirs.forEach(sort);
  };
  sort(root);
  return root;
}

function FileTree({
  dir,
  selected,
  onSelect,
}: {
  dir: TreeDir;
  selected: string;
  onSelect: (path: string) => void;
}) {
  return (
    <ul className="stack" style={{ listStyle: "none", margin: 0, padding: 0 }}>
      {dir.dirs.map((child) => (
        <li key={child.name}>
          <div className="mono small" style={{ opacity: 0.75 }}>
            {child.name}/
          </div>
          <div style={{ paddingLeft: 12 }}>
            <FileTree dir={child} selected={selected} onSelect={onSelect} />
          </div>
        </li>
      ))}
      {dir.files.map((file) => (
        <li key={file.path}>
          <button
            type="button"
            data-testid="code-file"
            aria-current={file.path === selected ? "true" : undefined}
            onClick={() => onSelect(file.path)}
            style={{
              textAlign: "left",
              width: "100%",
              fontWeight: file.path === selected ? 700 : 400,
            }}
            title={file.path}
          >
            {file.path.split("/").pop()}
            <span className="muted small"> v{file.version}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

function VersionHistory({
  versions,
  canWrite,
  onPreview,
  onRestore,
}: {
  versions: CodeVersionPage | null;
  canWrite: boolean;
  onPreview: (version: number) => void;
  onRestore: (version: number) => void;
}) {
  if (!versions) {
    return null;
  }
  return (
    <section aria-label="版本历史" className="stack">
      <h4>版本历史（不可变快照）</h4>
      <div style={{ overflowX: "auto" }}>
        <table>
          <thead>
            <tr>
              <th scope="col">版本</th>
              <th scope="col">说明</th>
              <th scope="col">SHA-256</th>
              <th scope="col">时间</th>
              <th scope="col">操作</th>
            </tr>
          </thead>
          <tbody>
            {versions.items.map((item) => (
              <tr key={item.version}>
                <th scope="row">v{item.version}</th>
                <td>{item.message}</td>
                <td className="mono small">{item.sha256.slice(0, 12)}</td>
                <td>{formatTime(item.created_at)}</td>
                <td className="row">
                  <button type="button" onClick={() => onPreview(item.version)}>
                    查看
                  </button>
                  {canWrite && (
                    <button type="button" onClick={() => onRestore(item.version)}>
                      恢复此版本
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {versions.has_more && <p className="muted small">只显示最近 50 个版本。</p>}
    </section>
  );
}

function AiPanel({
  result,
  error,
  busy,
  action,
  instruction,
  onAction,
  onInstruction,
  onSubmit,
}: {
  result: CodeAssistResult | null;
  error: ApiFailure | null;
  busy: boolean;
  action: CodeAssistAction;
  instruction: string;
  onAction: (action: CodeAssistAction) => void;
  onInstruction: (value: string) => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
}) {
  return (
    <section aria-label="AI 代码助手" data-testid="code-ai" className="stack">
      <h4>AI 代码助手（LAB-07）</h4>
      <p className="muted small">
        模型只读取当前选中的文件版本，所有引文由服务端逐字核对；不执行代码，不判断代码是否正确。
      </p>
      <form onSubmit={onSubmit} className="stack">
        <div className="row">
          <label>
            任务类型
            <select value={action} onChange={(event) => onAction(event.target.value as CodeAssistAction)}>
              {Object.entries(ACTIONS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <span className="muted small">{ACTION_HINT[action]}</span>
        </div>
        <label>
          AI 任务说明
          <textarea
            value={instruction}
            onChange={(event) => onInstruction(event.target.value)}
            rows={3}
            maxLength={2000}
            placeholder="例如：解释 compute_metric 的计算方式，并指出缺少的边界检查。"
          />
        </label>
        <button type="submit" disabled={busy || !instruction.trim()}>
          {busy ? "正在请求…" : "请求 AI 建议"}
        </button>
      </form>
      {error && <ErrorNotice error={error} />}
      {result && (
        <div className="stack" data-testid="code-ai-result">
          {!result.answerable && (
            <p className="notice error">模型认为当前文件内容不足以完成这次请求：{result.summary}</p>
          )}
          {result.answerable && <p>{result.summary}</p>}
          {result.suggestions.map((suggestion, index) => (
            <article key={`${suggestion.title}:${index}`} className="stack" data-testid="code-ai-suggestion">
              <strong>{suggestion.title}</strong>
              <p>{suggestion.explanation}</p>
              {suggestion.evidence.length > 0 && (
                <div>
                  <div className="muted small">逐字引文（已核对）</div>
                  <ul>
                    {suggestion.evidence.map((evidence) => (
                      <li key={`${evidence.line}:${evidence.quote}`}>
                        <span className="mono small">第 {evidence.line} 行</span>
                        <blockquote className="mono small">{evidence.quote}</blockquote>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {suggestion.proposed_code && (
                <pre className="mono small" style={{ whiteSpace: "pre-wrap", overflowX: "auto" }}>
                  {suggestion.proposed_code}
                </pre>
              )}
            </article>
          ))}
          {result.proposed_content && (
            <div className="stack">
              <strong>建议内容（未保存、未执行）</strong>
              <pre
                className="mono small"
                data-testid="code-ai-proposed"
                style={{ whiteSpace: "pre-wrap", overflowX: "auto" }}
              >
                {result.proposed_content}
              </pre>
            </div>
          )}
          {result.dropped_evidence > 0 && (
            <p className="muted small" data-testid="code-ai-dropped">
              已丢弃 {result.dropped_evidence} 条无法在当前文件版本中逐字核对的引文。
            </p>
          )}
          {result.caveats.map((caveat) => (
            <p key={caveat} className="muted small">
              {caveat}
            </p>
          ))}
          <p className="muted small" data-testid="code-ai-disclaimer">
            {result.disclaimer}
          </p>
          {result.model && (
            <p className="muted small">
              模型：{result.model}
              {result.usage?.input_tokens != null && ` · 输入 ${result.usage.input_tokens} tokens`}
              {result.usage?.output_tokens != null && ` · 输出 ${result.usage.output_tokens} tokens`}
            </p>
          )}
        </div>
      )}
    </section>
  );
}

const TEST_STATUS_LABELS: Record<CodeTestRunStatus, string> = {
  unavailable: "Runner 未配置，未执行",
  running: "运行中",
  succeeded: "测试通过",
  failed: "测试失败",
  timeout: "超时终止",
  error: "Runner 错误",
};

const TEST_STATUS_NOTICE: Record<CodeTestRunStatus, string> = {
  unavailable: "warn",
  running: "info",
  succeeded: "info",
  failed: "error",
  timeout: "error",
  error: "error",
};

function TestPanel({
  projectId,
  canWrite,
  commits,
}: {
  projectId: string;
  canWrite: boolean;
  commits: CodeGitCommitPage | null;
}) {
  const runs = useResource<CodeTestRunPage>(
    () => api<CodeTestRunPage>(`/projects/${projectId}/code/test/runs?limit=20`),
    `code-test-runs:${projectId}`,
  );
  const [changeSetId, setChangeSetId] = useState("");
  const [commands, setCommands] = useState<CodeTestCommands | null>(null);
  const [commandsLoading, setCommandsLoading] = useState(false);
  const [commandsError, setCommandsError] = useState<ApiFailure | null>(null);
  const [command, setCommand] = useState<CodeTestCommandLabel>("pytest");
  const [timeoutSeconds, setTimeoutSeconds] = useState(120);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [latest, setLatest] = useState<CodeTestRun | null>(null);

  useEffect(() => {
    if (!changeSetId && commits && commits.items.length > 0) {
      setChangeSetId(commits.items[0].change_set_id);
    }
  }, [commits, changeSetId]);

  useEffect(() => {
    if (!changeSetId) {
      setCommands(null);
      return;
    }
    let cancelled = false;
    setCommandsLoading(true);
    setCommandsError(null);
    void api<CodeTestCommands>(
      `/projects/${projectId}/code/test/commands?${new URLSearchParams({
        change_set_id: changeSetId,
      })}`,
    )
      .then((data) => {
        if (cancelled) return;
        setCommands(data);
        setTimeoutSeconds(data.default_timeout_seconds);
        setCommand((previous) => {
          const current = data.items.find((item) => item.label === previous);
          if (current?.available) return previous;
          return data.items.find((item) => item.available)?.label ?? previous;
        });
      })
      .catch((failure) => {
        if (!cancelled) setCommandsError(failure as ApiFailure);
      })
      .finally(() => {
        if (!cancelled) setCommandsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, changeSetId]);

  const selected = commands?.items.find((item) => item.label === command);
  const current = latest ?? runs.data?.items[0] ?? null;
  const caveat =
    current?.caveat ??
    commands?.caveat ??
    "测试通过只表示所选测试命令在该提交上的既定测试通过，不代表科研指标复现成功。";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canWrite || busy || !changeSetId || !selected?.available) return;
    setBusy(true);
    setError(null);
    try {
      const created = await sendJson<CodeTestRun>(
        `/projects/${projectId}/code/test/runs`,
        "POST",
        {
          change_set_id: changeSetId,
          command,
          timeout_seconds: Number(timeoutSeconds),
        },
      );
      setLatest(created);
      await runs.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label="代码测试" data-testid="code-test" className="stack">
      <h3>代码测试（AUDIT-06 / code.test）</h3>
      <p className="muted small">
        通过外部 Runner 执行项目已有的固定测试命令。测试代码和被测代码都绑定到所选
        commit；服务端不执行命令，也不把测试通过当作科研指标复现。
      </p>
      <p className="notice info small" data-testid="code-test-caveat">
        {caveat}
      </p>

      {!commits || commits.items.length === 0 ? (
        <p className="muted small">还没有保存的代码提交。先保存一个代码文件，再选择提交运行测试。</p>
      ) : (
        <form onSubmit={submit} className="stack">
          <div className="row" style={{ alignItems: "flex-end" }}>
            <label>
              代码提交（被测版本）
              <select
                value={changeSetId}
                onChange={(event) => {
                  setChangeSetId(event.target.value);
                  setLatest(null);
                  setError(null);
                }}
              >
                {commits.items.map((item) => (
                  <option key={item.change_set_id} value={item.change_set_id}>
                    {item.commit.slice(0, 12)} · {item.message}
                  </option>
                ))}
              </select>
            </label>
            <label>
              测试命令
              <select
                value={command}
                onChange={(event) =>
                  setCommand(event.target.value as CodeTestCommandLabel)
                }
                disabled={!commands || commandsLoading}
              >
                {(commands?.items ?? []).map((item) => (
                  <option
                    key={item.label}
                    value={item.label}
                    disabled={!item.available}
                  >
                    {item.label}（{item.command}）
                    {item.available ? "" : " — 不可用"}
                  </option>
                ))}
              </select>
            </label>
            <label>
              超时（秒）
              <input
                type="number"
                min={1}
                max={commands?.max_timeout_seconds ?? 600}
                value={timeoutSeconds}
                onChange={(event) => setTimeoutSeconds(Number(event.target.value))}
              />
            </label>
            <button
              type="submit"
              disabled={!canWrite || busy || !selected?.available}
            >
              {busy ? "正在运行…" : "运行测试"}
            </button>
          </div>
          {selected && !selected.available && selected.reason && (
            <p className="muted small">{selected.reason}</p>
          )}
          {commands && (
            <p className="muted small">
              绑定提交 <span className="mono">{commands.commit.slice(0, 12)}</span>；
              命令 <span className="mono">{selected?.command ?? command}</span>。
            </p>
          )}
          {!canWrite && <p className="muted small">只读成员可以查看结果，但不能运行测试。</p>}
        </form>
      )}

      {commandsLoading && <Loading />}
      {commandsError && <ErrorNotice error={commandsError} />}
      {error && <ErrorNotice error={error} />}
      {runs.error && <ErrorNotice error={runs.error} onRetry={runs.reload} />}

      {current && (
        <article className="stack" data-testid="code-test-result">
          <div
            className={`notice ${TEST_STATUS_NOTICE[current.status]}`}
            data-testid="code-test-status"
            data-status={current.status}
            role="status"
          >
            <strong>{TEST_STATUS_LABELS[current.status]}</strong>
            <span data-testid="code-test-message">
              {current.status === "unavailable" || current.status === "error"
                ? describeCode(current.error_code, current.error_message)
                : current.status === "timeout"
                  ? describeCode(current.error_code, current.error_message)
                  : current.status === "failed"
                    ? "存在失败的既定测试；这不代表科研指标失败或环境问题。"
                    : "所选测试命令在该提交上通过；不代表科研指标复现。"}
            </span>
          </div>
          <p className="muted small">
            命令 <span className="mono">{current.command_text}</span> · 语言 {current.language} ·
            commit <span className="mono">{current.commit.slice(0, 12)}</span> · 快照{" "}
            {current.input_file_count} 个文件 · 超时 {current.timeout_seconds}s · 耗时{" "}
            {current.duration_ms == null ? "未知" : `${current.duration_ms} ms`} · 退出码{" "}
            {current.exit_code == null ? "未知" : current.exit_code}
          </p>
          {[current.passed, current.failed, current.skipped].some(
            (value) => value !== null,
          ) ? (
            <div className="row" data-testid="code-test-counts">
              <span>通过 {current.passed ?? "未知"}</span>
              <span>失败 {current.failed ?? "未知"}</span>
              <span>跳过 {current.skipped ?? "未知"}</span>
            </div>
          ) : (
            <p className="muted small" data-testid="code-test-counts">
              计数未知：日志中没有可安全解析的数字，服务端没有推断。
            </p>
          )}
          {current.failed_cases.length > 0 && (
            <div data-testid="code-test-failed-cases">
              <strong className="small">失败用例</strong>
              <ul>
                {current.failed_cases.map((name) => (
                  <li key={name} className="mono small">
                    {name}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {current.failed_cases_note && (
            <p className="muted small" data-testid="code-test-failed-note">
              {current.failed_cases_note}
            </p>
          )}
          {current.log ? (
            <details data-testid="code-test-log-details">
              <summary>
                查看 Runner 日志
                {current.log_truncated ? "（已截断到 64 KiB）" : ""}
                {current.log_parsed ? "" : "（未能解析计数/失败用例）"}
              </summary>
              <pre
                className="mono small"
                data-testid="code-test-log"
                style={{ whiteSpace: "pre-wrap", overflowX: "auto", maxHeight: 320 }}
              >
                {current.log}
              </pre>
            </details>
          ) : (
            <p className="muted small">没有日志：测试未执行，或 Runner 没有返回文本。</p>
          )}
        </article>
      )}

      <section aria-label="测试运行历史" className="stack">
        <h4>运行历史</h4>
        {runs.loading && <Loading />}
        {runs.data && (
          <div style={{ overflowX: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th scope="col">时间</th>
                  <th scope="col">提交</th>
                  <th scope="col">命令</th>
                  <th scope="col">状态</th>
                  <th scope="col">通过/失败/跳过</th>
                  <th scope="col">耗时</th>
                </tr>
              </thead>
              <tbody>
                {runs.data.items.map((run) => (
                  <tr key={run.id} data-testid="code-test-run">
                    <td>{formatTime(run.created_at)}</td>
                    <td className="mono small">{run.commit.slice(0, 12)}</td>
                    <td className="mono small">{run.command_text}</td>
                    <td>
                      <span data-status={run.status}>{TEST_STATUS_LABELS[run.status]}</span>
                    </td>
                    <td>
                      {[run.passed, run.failed, run.skipped].some(
                        (value) => value !== null,
                      )
                        ? `${run.passed ?? "?"}/${run.failed ?? "?"}/${run.skipped ?? "?"}`
                        : "未知"}
                    </td>
                    <td>{run.duration_ms == null ? "未知" : `${run.duration_ms} ms`}</td>
                  </tr>
                ))}
                {runs.data.items.length === 0 && (
                  <tr>
                    <td colSpan={6}>还没有测试运行记录。</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
        {runs.data?.has_more && <p className="muted small">只显示最近 20 次运行。</p>}
      </section>
    </section>
  );
}

export function CodeWorkspace({
  projectId,
  canWrite,
}: {
  projectId: string;
  canWrite: boolean;
}) {
  const files = useResource<CodeFileTree>(
    () => api<CodeFileTree>(`/projects/${projectId}/code/files`),
    `code-files:${projectId}`,
  );
  const git = useResource<CodeGitStatus>(
    () => api<CodeGitStatus>(`/projects/${projectId}/code/git/status`),
    `code-git:${projectId}`,
  );
  const commits = useResource<CodeGitCommitPage>(
    () => api<CodeGitCommitPage>(`/projects/${projectId}/code/git/commits?limit=20`),
    `code-commits:${projectId}`,
  );

  const [selected, setSelected] = useState("");
  const [file, setFile] = useState<CodeFileContent | null>(null);
  const [draft, setDraft] = useState("");
  const [versions, setVersions] = useState<CodeVersionPage | null>(null);
  const [preview, setPreview] = useState<CodeFileContent | null>(null);
  const [diff, setDiff] = useState<CodeDiff | null>(null);
  const [fromVersion, setFromVersion] = useState(1);
  const [toVersion, setToVersion] = useState(1);
  const [message, setMessage] = useState("");
  const [newPath, setNewPath] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  const [action, setAction] = useState<CodeAssistAction>("explain");
  const [instruction, setInstruction] = useState("");
  const [assistBusy, setAssistBusy] = useState(false);
  const [assistError, setAssistError] = useState<ApiFailure | null>(null);
  const [assist, setAssist] = useState<CodeAssistResult | null>(null);

  async function loadVersions(path: string) {
    setVersions(
      await api<CodeVersionPage>(
        `/projects/${projectId}/code/files/versions?path=${encodeURIComponent(path)}`,
      ),
    );
  }

  async function openFile(path: string) {
    setBusy(true);
    setError(null);
    setPreview(null);
    setDiff(null);
    setAssist(null);
    try {
      const query = new URLSearchParams({ path });
      const data = await api<CodeFileContent>(
        `/projects/${projectId}/code/files/content?${query}`,
      );
      setSelected(path);
      setFile(data);
      setDraft(data.content);
      setMessage("");
      await loadVersions(path);
      setFromVersion(Math.max(1, data.version - 1));
      setToVersion(data.version);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function showVersion(version: number) {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const query = new URLSearchParams({
        path: file.path,
        version: String(version),
      });
      setPreview(
        await api<CodeFileContent>(
          `/projects/${projectId}/code/files/content?${query}`,
        ),
      );
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function createFile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const created = await sendJson<CodeFileContent>(
        `/projects/${projectId}/code/files`,
        "POST",
        { path: newPath, content: "", message: "创建文件" },
      );
      setNewPath("");
      setShowCreate(false);
      await files.reload();
      await git.reload();
      await commits.reload();
      await openFile(created.path);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function saveFile() {
    if (!file || busy) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await sendJson<CodeFileContent>(
        `/projects/${projectId}/code/files`,
        "PUT",
        {
          path: file.path,
          content: draft,
          expected_version: file.version,
          message,
        },
      );
      setFile(updated);
      setDraft(updated.content);
      setMessage("");
      setPreview(null);
      setFromVersion(Math.max(1, updated.version - 1));
      setToVersion(updated.version);
      await files.reload();
      await loadVersions(updated.path);
      await git.reload();
      await commits.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function restoreVersion(version: number) {
    if (!file || busy) return;
    setBusy(true);
    setError(null);
    try {
      const restored = await sendJson<CodeFileContent>(
        `/projects/${projectId}/code/files/restore`,
        "POST",
        {
          path: file.path,
          version,
          expected_version: file.version,
          message: `恢复 ${file.path} 到 v${version}`,
        },
      );
      setFile(restored);
      setDraft(restored.content);
      setPreview(null);
      setFromVersion(Math.max(1, restored.version - 1));
      setToVersion(restored.version);
      await files.reload();
      await loadVersions(restored.path);
      await git.reload();
      await commits.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function viewDiff() {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const query = new URLSearchParams({
        path: file.path,
        from_version: String(fromVersion),
        to_version: String(toVersion),
      });
      setDiff(await api<CodeDiff>(`/projects/${projectId}/code/diff?${query}`));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function exportPatch(changeSetId: string) {
    setBusy(true);
    setError(null);
    try {
      const { blob } = await fetchFile(
        `/projects/${projectId}/code/git/commits/${changeSetId}/patch`,
      );
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `code-${changeSetId}.patch`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function runAssist(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || assistBusy) return;
    setAssistBusy(true);
    setAssistError(null);
    setAssist(null);
    try {
      setAssist(
        await sendJson<CodeAssistResult>(
          `/projects/${projectId}/code/assist`,
          "POST",
          {
            path: file.path,
            version: file.version,
            action,
            instruction,
          },
        ),
      );
    } catch (failure) {
      setAssistError(failure as ApiFailure);
    } finally {
      setAssistBusy(false);
    }
  }

  const tree = buildTree(files.data?.items ?? []);
  const versionOptions = versions?.items ?? [];

  return (
    <section className="panel" aria-label="代码工作区" data-testid="code-workspace">
      <h2>代码工作区（LAB-06 / 10）</h2>
      <p className="muted">
        项目内文件以不可变快照保存；保存、恢复都追加新版本。服务端不执行代码，也不运行 Git
        命令；补丁导出后可交给外部 Git 托管。
      </p>
      {error && <ErrorNotice error={error} />}
      {files.loading && <Loading />}
      {files.error && <ErrorNotice error={files.error} onRetry={files.reload} />}

      <div className="row" style={{ alignItems: "flex-start", gap: 16 }}>
        <aside aria-label="文件树" style={{ minWidth: 220 }}>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h3>文件</h3>
            {canWrite && (
              <button type="button" onClick={() => setShowCreate((value) => !value)}>
                新建文件
              </button>
            )}
          </div>
          {showCreate && (
            <form onSubmit={createFile} className="stack">
              <label>
                新文件路径
                <input
                  value={newPath}
                  onChange={(event) => setNewPath(event.target.value)}
                  placeholder="src/train.py"
                  required
                  maxLength={300}
                />
              </label>
              <button type="submit" disabled={busy}>
                创建文件
              </button>
            </form>
          )}
          {files.data && files.data.items.length === 0 && (
            <p className="muted small">还没有代码文件。{canWrite ? "新建一个文件开始。" : ""}</p>
          )}
          <FileTree dir={tree} selected={selected} onSelect={(path) => void openFile(path)} />
        </aside>

        <div className="stack" style={{ flex: 1, minWidth: 320 }}>
          {!file && <p className="muted">从左侧选择文件，或新建一个文件。</p>}
          {file && (
            <>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <div>
                  <h3 className="mono">{file.path}</h3>
                  <p className="muted small">
                    v{file.version} · {file.language} · SHA-256 {file.sha256.slice(0, 12)} ·{" "}
                    {file.size_bytes} 字节
                  </p>
                </div>
                {file.source_url && (
                  <p className="muted small">来源：{file.source_url}</p>
                )}
              </div>
              <CodeEditor language={file.language} value={draft} onChange={setDraft} />
              {canWrite && (
                <div className="row" style={{ alignItems: "flex-end" }}>
                  <label>
                    版本说明
                    <input
                      value={message}
                      onChange={(event) => setMessage(event.target.value)}
                      maxLength={200}
                      placeholder={`更新 ${file.path}`}
                    />
                  </label>
                  <button type="button" onClick={() => void saveFile()} disabled={busy}>
                    保存新版本
                  </button>
                </div>
              )}
              <VersionHistory
                versions={versions}
                canWrite={canWrite}
                onPreview={(version) => void showVersion(version)}
                onRestore={(version) => void restoreVersion(version)}
              />
              {preview && (
                <section aria-label="历史版本预览" className="stack">
                  <h4>历史版本预览 v{preview.version}</h4>
                  <pre className="mono small" style={{ whiteSpace: "pre-wrap", overflowX: "auto" }}>
                    {preview.content}
                  </pre>
                </section>
              )}
              {versionOptions.length > 1 && (
                <section aria-label="版本差异" className="stack">
                  <h4>版本差异</h4>
                  <div className="row">
                    <label>
                      起始版本
                      <select
                        value={fromVersion}
                        onChange={(event) => setFromVersion(Number(event.target.value))}
                      >
                        {versionOptions.map((item) => (
                          <option key={item.version} value={item.version}>
                            v{item.version}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      目标版本
                      <select
                        value={toVersion}
                        onChange={(event) => setToVersion(Number(event.target.value))}
                      >
                        {versionOptions.map((item) => (
                          <option key={item.version} value={item.version}>
                            v{item.version}
                          </option>
                        ))}
                      </select>
                    </label>
                    <button type="button" onClick={() => void viewDiff()} disabled={busy}>
                      查看差异
                    </button>
                  </div>
                  {diff && (
                    <div className="stack">
                      <p className="muted small">
                        v{diff.from_version} → v{diff.to_version} · +{diff.added_lines} / −
                        {diff.removed_lines}
                      </p>
                      <pre
                        data-testid="code-diff"
                        className="mono small"
                        style={{ whiteSpace: "pre-wrap", overflowX: "auto" }}
                      >
                        {diff.unified_diff || "两个版本内容相同。"}
                      </pre>
                    </div>
                  )}
                </section>
              )}
              <AiPanel
                result={assist}
                error={assistError}
                busy={assistBusy}
                action={action}
                instruction={instruction}
                onAction={setAction}
                onInstruction={setInstruction}
                onSubmit={runAssist}
              />
            </>
          )}
        </div>
      </div>

      <TestPanel
        projectId={projectId}
        canWrite={canWrite}
        commits={commits.data}
      />

      <section aria-label="Git 版本管理" data-testid="code-git" className="stack">
        <h3>Git 版本管理（LAB-10）</h3>
        {git.loading && <Loading />}
        {git.error && <ErrorNotice error={git.error} onRetry={git.reload} />}
        {git.data && (
          <p className="muted small">
            模式：{git.data.mode}；外部 Git {git.data.external_git_configured ? "已配置" : "未配置"}。
            {git.data.note} 共 {git.data.file_count} 个文件、{git.data.commit_count} 个变更集。
            {git.data.latest_commit && ` 最近提交 ${git.data.latest_commit.slice(0, 12)}。`}
          </p>
        )}
        {git.data && git.data.source_urls.length > 0 && (
          <p className="muted small">记录的来源地址：{git.data.source_urls.join("、")}</p>
        )}
        {commits.loading && <Loading />}
        {commits.error && <ErrorNotice error={commits.error} onRetry={commits.reload} />}
        {commits.data && (
          <div style={{ overflowX: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th scope="col">提交</th>
                  <th scope="col">说明</th>
                  <th scope="col">文件数</th>
                  <th scope="col">时间</th>
                  <th scope="col">补丁</th>
                </tr>
              </thead>
              <tbody>
                {commits.data.items.map((commit) => (
                  <tr key={commit.change_set_id}>
                    <th scope="row" className="mono small">
                      {commit.commit.slice(0, 12)}
                    </th>
                    <td>{commit.message}</td>
                    <td>{commit.file_count}</td>
                    <td>{formatTime(commit.created_at)}</td>
                    <td>
                      <button type="button" onClick={() => void exportPatch(commit.change_set_id)}>
                        导出 Git 补丁
                      </button>
                    </td>
                  </tr>
                ))}
                {commits.data.items.length === 0 && (
                  <tr>
                    <td colSpan={5}>还没有保存的变更集。</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </section>
  );
}
