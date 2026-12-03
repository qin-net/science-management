"use client";

import { useDeferredValue, useId, useState } from "react";

import { ErrorNotice } from "@/components/ui";
import { api } from "@/lib/api";
import { STATUS_LABELS } from "@/lib/taskLabels";
import type { TaskReference } from "@/lib/types";
import { useResource } from "@/lib/useResource";

type Options = {
  projectId: string;
  excludeId?: string;
  value: TaskReference[];
  onChange: (value: TaskReference[]) => void;
  disabled: boolean;
};

function Candidates({ projectId, excludeId, value, onChange, disabled, query }: Options & {
  query: string;
}) {
  const search = new URLSearchParams({ q: query });
  if (excludeId) search.set("exclude_id", excludeId);
  const result = useResource(
    () => api<TaskReference[]>(`/projects/${projectId}/tasks/dependency-options?${search}`),
    query,
  );
  if (result.loading) return <span role="status" className="small muted">正在查找任务…</span>;
  if (result.error) return <ErrorNotice error={result.error} onRetry={result.reload} />;
  const offered = (result.data ?? []).filter((task) => !value.some((item) => item.id === task.id));
  if (!offered.length) return <span className="small muted">没有其他符合的任务</span>;
  return (
    <ul className="list">
      {offered.map((task) => (
        <li key={task.id} className="row-between small">
          <span className="note-body">{task.title}（{STATUS_LABELS[task.status]}）</span>
          <button type="button" aria-label={`添加前置任务 ${task.title}`} disabled={disabled || value.length >= 20}
            onClick={() => onChange([...value, task])}>
            添加
          </button>
        </li>
      ))}
    </ul>
  );
}

export function TaskDependencyPicker(props: Options) {
  const { value, onChange, disabled } = props;
  const fieldsId = useId();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const deferred = useDeferredValue(query);
  return (
    <div className="stack">
      {value.length > 0 && (
        <ul className="list" data-testid="task-prerequisite-selection" aria-label="已选前置任务">
          {value.map((task) => (
            <li className="row-between small" key={task.id}>
              <span className="note-body">{task.title}（{STATUS_LABELS[task.status]}）</span>
              <button type="button" aria-label={`移除前置任务 ${task.title}`} disabled={disabled}
                onClick={() => onChange(value.filter((item) => item.id !== task.id))}>
                移除
              </button>
            </li>
          ))}
        </ul>
      )}
      <div>
        <button type="button" aria-expanded={open} aria-controls={fieldsId} disabled={disabled}
          onClick={() => setOpen((value) => !value)}>
          {open ? "收起前置任务" : "添加前置任务"}
        </button>
      </div>
      {open && (
        <div className="stack" id={fieldsId}>
          <label>
            搜索前置任务
            <input value={query} maxLength={200} disabled={disabled}
              onChange={(event) => setQuery(event.target.value)} />
          </label>
          <Candidates key={deferred} {...props} query={deferred} />
        </div>
      )}
    </div>
  );
}

export function WaitingFor({ dependencies }: { dependencies: TaskReference[] }) {
  const pending = dependencies.filter((task) => task.status !== "done");
  if (!pending.length) return null;
  return (
    <p className="note-body small" data-testid="task-waiting">
      等待 {pending.map((task) => task.title).join("、")}
    </p>
  );
}
