"use client";

import { type FormEvent, useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type {
  ExperimentMemoriesPage,
  ExperimentMemory,
  ExperimentMemoryCategory,
  ExperimentMemoryRemindersPage,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const CATEGORY_LABELS: Record<ExperimentMemoryCategory, string> = {
  tried: "尝试与配置",
  outcome: "结果",
  lesson: "经验教训",
  decision: "决定与结论",
};

const CATEGORIES = Object.keys(CATEGORY_LABELS) as ExperimentMemoryCategory[];

type RunSummary = {
  id: string;
  title: string;
  outcome?: "pending" | "completed" | "failed";
  created_at: string;
};

type RunPage = { items: RunSummary[]; has_more: boolean };

type InputVersion = { id: string; name: string; version: string };

type Fields = {
  category: ExperimentMemoryCategory;
  title: string;
  body: string;
  run_id: string;
  dataset_input_id: string;
  environment_input_id: string;
};

const EMPTY: Fields = {
  category: "tried",
  title: "",
  body: "",
  run_id: "",
  dataset_input_id: "",
  environment_input_id: "",
};

function fieldsFrom(memory: ExperimentMemory): Fields {
  return {
    category: memory.category,
    title: memory.title,
    body: memory.body,
    run_id: memory.run.id,
    dataset_input_id: memory.dataset_input?.id ?? "",
    environment_input_id: memory.environment_input?.id ?? "",
  };
}

function EntryForm({
  value,
  onChange,
  runs,
  datasets,
  environments,
  disabled,
  prefix,
  submitLabel,
  submitTestId,
  onSubmit,
  onCancel,
}: {
  value: Fields;
  onChange: (next: Fields) => void;
  runs: RunSummary[];
  datasets: InputVersion[];
  environments: InputVersion[];
  disabled: boolean;
  prefix: string;
  submitLabel: string;
  submitTestId?: string;
  onSubmit: (event: FormEvent) => void;
  onCancel?: () => void;
}) {
  const set = <K extends keyof Fields>(key: K, next: Fields[K]) =>
    onChange({ ...value, [key]: next });
  return (
    <form className="stack" onSubmit={onSubmit}>
      <label>
        类别
        <select
          data-testid={`${prefix}-category`}
          value={value.category}
          disabled={disabled}
          onChange={(event) =>
            set("category", event.target.value as ExperimentMemoryCategory)
          }
        >
          {CATEGORIES.map((category) => (
            <option key={category} value={category}>
              {CATEGORY_LABELS[category]}
            </option>
          ))}
        </select>
      </label>
      <label>
        关联实验运行
        <select
          data-testid={`${prefix}-run`}
          value={value.run_id}
          disabled={disabled}
          required
          onChange={(event) => set("run_id", event.target.value)}
        >
          <option value="">选择一条实验运行</option>
          {runs.map((run) => (
            <option key={run.id} value={run.id}>
              {run.title}
              {run.outcome === "completed"
                ? "（已完成）"
                : run.outcome === "failed"
                  ? "（失败）"
                  : run.outcome === "pending"
                    ? "（待观察）"
                    : "（状态未知）"}
            </option>
          ))}
        </select>
      </label>
      <label>
        标题
        <input
          data-testid={`${prefix}-title`}
          value={value.title}
          maxLength={200}
          required
          disabled={disabled}
          onChange={(event) => set("title", event.target.value)}
        />
      </label>
      <label>
        记录
        <textarea
          data-testid={`${prefix}-body`}
          value={value.body}
          maxLength={5000}
          required
          rows={3}
          disabled={disabled}
          onChange={(event) => set("body", event.target.value)}
        />
      </label>
      <label>
        数据版本（可选）
        <select
          data-testid={`${prefix}-dataset`}
          value={value.dataset_input_id}
          disabled={disabled}
          onChange={(event) => set("dataset_input_id", event.target.value)}
        >
          <option value="">不关联数据版本</option>
          {datasets.map((input) => (
            <option key={input.id} value={input.id}>
              {input.name} · {input.version}
            </option>
          ))}
        </select>
      </label>
      <label>
        环境版本（可选）
        <select
          data-testid={`${prefix}-environment`}
          value={value.environment_input_id}
          disabled={disabled}
          onChange={(event) => set("environment_input_id", event.target.value)}
        >
          <option value="">不关联环境版本</option>
          {environments.map((input) => (
            <option key={input.id} value={input.id}>
              {input.name} · {input.version}
            </option>
          ))}
        </select>
      </label>
      <div className="row">
        <button
          className="primary"
          data-testid={submitTestId ?? `${prefix}-add`}
          disabled={
            disabled ||
            value.run_id === "" ||
            value.title.trim() === "" ||
            value.body.trim() === ""
          }
        >
          {submitLabel}
        </button>
        {onCancel && (
          <button type="button" disabled={disabled} onClick={onCancel}>
            取消
          </button>
        )}
      </div>
    </form>
  );
}

function MemoryItem({
  memory,
  projectId,
  runs,
  datasets,
  environments,
  onChanged,
}: {
  memory: ExperimentMemory;
  projectId: string;
  runs: RunSummary[];
  datasets: InputVersion[];
  environments: InputVersion[];
  onChanged: () => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Fields>(fieldsFrom(memory));
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const url = `/projects/${projectId}/experiment-memories/${memory.id}`;

  async function run(action: () => Promise<unknown>): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      await action();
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
    const ok = await run(() =>
      sendJson(url, "PATCH", {
        expected_version: memory.version,
        category: draft.category,
        title: draft.title,
        body: draft.body,
        run_id: draft.run_id,
        dataset_input_id: draft.dataset_input_id || null,
        environment_input_id: draft.environment_input_id || null,
      }),
    );
    if (ok) setEditing(false);
  }

  const editRuns = runs.some((run) => run.id === memory.run.id)
    ? runs
    : [
        ...runs,
        {
          id: memory.run.id,
          title: memory.run.title,
          outcome: memory.run.outcome ?? undefined,
          created_at: memory.created_at,
        },
      ];

  return (
    <li
      className="list-item"
      data-testid="experiment-memory-item"
      data-category={memory.category}
    >
      {editing ? (
        <EntryForm
          value={draft}
          onChange={setDraft}
          runs={editRuns}
          datasets={datasets}
          environments={environments}
          disabled={busy}
          prefix="experiment-memory-edit"
          submitLabel="保存"
          submitTestId="experiment-memory-save"
          onSubmit={(event) => void save(event)}
          onCancel={() => {
            setEditing(false);
            setError(null);
          }}
        />
      ) : (
        <>
          <div className="row">
            <span className="badge succeeded" data-testid="experiment-memory-category-label">
              {CATEGORY_LABELS[memory.category]}
            </span>
            <strong className="note-body" data-testid="experiment-memory-item-title">
              {memory.title}
            </strong>
          </div>
          <p
            className="note-body"
            data-testid="experiment-memory-item-body"
            style={{ whiteSpace: "pre-wrap" }}
          >
            {memory.body}
          </p>
          <div className="muted small">
            {memory.run.available ? (
              <a
                data-testid="experiment-memory-run-link"
                href={`/projects/${projectId}/experiments#project-experiments`}
              >
                运行：{memory.run.title}
              </a>
            ) : (
              <span data-testid="experiment-memory-run-missing">
                运行：{memory.run.title}（运行记录不可用）
              </span>
            )}
            {memory.dataset_input && (
              <span data-testid="experiment-memory-dataset">
                {" "}
                · 数据：{memory.dataset_input.label}
                {memory.dataset_input.available ? "" : "（版本记录不可用）"}
              </span>
            )}
            {memory.environment_input && (
              <span data-testid="experiment-memory-environment">
                {" "}
                · 环境：{memory.environment_input.label}
                {memory.environment_input.available ? "" : "（版本记录不可用）"}
              </span>
            )}
          </div>
          <span className="muted small" data-testid="experiment-memory-updated">
            更新于 {formatTime(memory.updated_at)}
          </span>
        </>
      )}
      {error && <ErrorNotice error={error} />}
      {memory.editable && !editing && (
        <div className="row">
          <button
            data-testid="experiment-memory-edit"
            disabled={busy}
            onClick={() => {
              setDraft(fieldsFrom(memory));
              setEditing(true);
            }}
          >
            编辑
          </button>
          <button
            data-testid="experiment-memory-review"
            disabled={busy}
            onClick={() => void run(() => sendJson(`${url}/review`, "POST"))}
          >
            确认仍适用
          </button>
          {memory.deletable && (
            <button
              className="danger"
              data-testid="experiment-memory-delete"
              disabled={busy}
              onClick={() => {
                if (window.confirm("删除这条实验记忆？此操作不可恢复。")) {
                  void run(() => sendJson(url, "DELETE"));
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

/** Experiment memory over the existing project memory rows (specs BRAIN-09).
 * Nothing is inferred: every entry names a real run in this project, and empty states say so. */
export function ExperimentMemoryPanel({
  projectId,
  canWrite,
}: {
  projectId: string;
  canWrite: boolean;
}) {
  const base = `/projects/${projectId}`;
  const list = useResource(
    () =>
      api<ExperimentMemoriesPage>(`${base}/experiment-memories?limit=100`),
    `${projectId}:${canWrite}:experiment-memories`,
  );
  const reminders = useResource(
    () =>
      api<ExperimentMemoryRemindersPage>(
        `${base}/experiment-memories/reminders?stale_after_days=180`,
      ),
    `${projectId}:${canWrite}:experiment-memory-reminders`,
  );
  const runs = useResource(
    () => api<RunPage>(`${base}/experiment-runs?limit=50`),
    `${projectId}:experiment-runs`,
  );
  const datasets = useResource(
    () =>
      api<InputVersion[]>(
        `${base}/experiment-input-versions?kind=dataset`,
      ),
    `${projectId}:datasets`,
  );
  const environments = useResource(
    () =>
      api<InputVersion[]>(
        `${base}/experiment-input-versions?kind=environment`,
      ),
    `${projectId}:environments`,
  );
  const [draft, setDraft] = useState<Fields>(EMPTY);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  async function refresh() {
    await Promise.all([list.reload(), reminders.reload()]);
  }

  async function review(memoryId: string) {
    try {
      await sendJson(`${base}/experiment-memories/${memoryId}/review`, "POST");
      await refresh();
    } catch (failure) {
      setError(failure as ApiFailure);
    }
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(`${base}/experiment-memories`, "POST", {
        category: draft.category,
        title: draft.title,
        body: draft.body,
        run_id: draft.run_id,
        dataset_input_id: draft.dataset_input_id || null,
        environment_input_id: draft.environment_input_id || null,
      });
      setDraft({ ...EMPTY, run_id: draft.run_id });
      await refresh();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const items = list.data?.items ?? [];
  const runItems = runs.data?.items ?? [];
  const datasetItems = datasets.data ?? [];
  const environmentItems = environments.data ?? [];
  const remindersNow = reminders.data?.items ?? [];

  return (
    <section className="panel" id="experiment-memory" data-testid="experiment-memory">
      <h2>实验记忆</h2>
      <p className="muted small">
        记录试过什么、参数与配置、结果、经验教训和决定，并关联本项目已登记的真实实验运行。
        项目内可见；平台不会自动推断或伪造实验内容。
      </p>

      <div data-testid="experiment-memory-reminders">
        <h3>长期复查提醒</h3>
        <p className="muted small">
          超过 180 天未确认的记忆会在这里提醒；提醒在查询时计算，不发送通知。
        </p>
        {reminders.loading && <Loading />}
        {reminders.error && (
          <ErrorNotice error={reminders.error} onRetry={reminders.reload} />
        )}
        {reminders.data && remindersNow.length === 0 && (
          <div className="empty" data-testid="experiment-memory-reminders-empty">
            没有到期的实验复查提醒。
          </div>
        )}
        {remindersNow.length > 0 && (
          <ul className="list">
            {remindersNow.map((reminder) => (
              <li
                className="list-item"
                key={reminder.id}
                data-testid="experiment-memory-reminder"
              >
                <div className="row">
                  <span className="badge cancelled">已到期</span>
                  <strong
                    className="note-body"
                    data-testid="experiment-memory-reminder-title"
                  >
                    {reminder.title}
                  </strong>
                </div>
                <span className="muted small">
                  复查时间：{formatTime(reminder.next_review_at)} · 运行：
                  {reminder.run.title}
                </span>
                {canWrite && (
                  <button
                    data-testid="experiment-memory-reminder-review"
                    onClick={() => void review(reminder.id)}
                  >
                    确认仍适用
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      {canWrite && runs.error && (
        <ErrorNotice error={runs.error} onRetry={runs.reload} />
      )}
      {canWrite && runs.data && runItems.length === 0 && (
        <div className="empty" data-testid="experiment-memory-no-runs">
          项目还没有实验运行记录；请先在下方“实验运行记录”里登记一次实验，再写实验记忆。
        </div>
      )}
      {canWrite && runItems.length > 0 && (
        <div data-testid="experiment-memory-form">
          <h3>写一条实验记忆</h3>
          <EntryForm
            value={draft}
            onChange={setDraft}
            runs={runItems}
            datasets={datasetItems}
            environments={environmentItems}
            disabled={busy}
            prefix="experiment-memory"
            submitLabel="添加实验记忆"
            onSubmit={(event) => void create(event)}
          />
        </div>
      )}
      {error && <ErrorNotice error={error} />}
      {list.loading && <Loading />}
      {list.error && <ErrorNotice error={list.error} onRetry={list.reload} />}
      {list.data && items.length === 0 && (
        <div className="empty" data-testid="experiment-memory-empty">
          还没有实验记忆。
        </div>
      )}
      {items.length > 0 && (
        <ul className="list">
          {items.map((memory) => (
            <MemoryItem
              key={`${memory.id}-${memory.version}`}
              memory={memory}
              projectId={projectId}
              runs={runItems}
              datasets={datasetItems}
              environments={environmentItems}
              onChanged={refresh}
            />
          ))}
        </ul>
      )}
    </section>
  );
}
