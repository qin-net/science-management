"use client";

import { type FormEvent, useEffect, useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { meetingZoneLabel, toMeetingLocalInput, zonedInputToIso } from "@/lib/meetingTime";
import type { SubmissionDeadline, SubmissionDeadlinesPage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

type Fields = {
  venue: string;
  deadline: string;
  timezone: string;
  date_source: string;
  verified: string;
};

const EMPTY: Fields = {
  venue: "", deadline: "", timezone: "", date_source: "", verified: "",
};

// One server page; older plans are reachable with "load more" rather than being hidden.
const PAGE = 50;

const ZONES = [
  "Asia/Shanghai", "Asia/Tokyo", "Europe/London", "Europe/Berlin", "America/New_York",
  "America/Los_Angeles", "Australia/Sydney", "UTC",
];

function browserZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

function fieldsOf(item: SubmissionDeadline): Fields {
  return {
    venue: item.venue,
    deadline: toMeetingLocalInput(item.deadline_at, item.timezone),
    timezone: item.timezone,
    date_source: item.date_source,
    verified: item.verified_at ? toMeetingLocalInput(item.verified_at, item.timezone) : "",
  };
}

function body(draft: Fields) {
  const zone = draft.timezone.trim() || browserZone();
  return {
    venue: draft.venue,
    deadline_at: zonedInputToIso(draft.deadline, zone),
    timezone: zone,
    date_source: draft.date_source,
    verified_at: draft.verified ? zonedInputToIso(draft.verified, zone) : null,
  };
}

function FieldInputs({
  value,
  onChange,
  disabled,
}: {
  value: Fields;
  onChange: (next: Fields) => void;
  disabled: boolean;
}) {
  const set = <K extends keyof Fields>(key: K, next: Fields[K]) =>
    onChange({ ...value, [key]: next });
  return (
    <>
      <label>
        会议或期刊名称
        <input
          name="venue"
          value={value.venue}
          maxLength={200}
          required
          disabled={disabled}
          onChange={(event) => set("venue", event.target.value)}
        />
      </label>
      <div className="row">
        <label>
          截止时间（投稿时区）
          <input
            name="deadline"
            type="datetime-local"
            value={value.deadline}
            required
            disabled={disabled}
            onChange={(event) => set("deadline", event.target.value)}
          />
        </label>
        <label>
          投稿时区
          <input
            list="submission-timezones"
            value={value.timezone}
            maxLength={128}
            placeholder="浏览器时区"
            disabled={disabled}
            onChange={(event) => set("timezone", event.target.value)}
          />
        </label>
        <label>
          核实时间（可选）
          <input
            name="verified"
            type="datetime-local"
            value={value.verified}
            disabled={disabled}
            onChange={(event) => set("verified", event.target.value)}
          />
        </label>
      </div>
      <label>
        日期来源（官方链接或说明）
        <textarea
          name="date_source"
          value={value.date_source}
          maxLength={2000}
          required
          rows={2}
          disabled={disabled}
          onChange={(event) => set("date_source", event.target.value)}
        />
      </label>
    </>
  );
}

function SubmissionRow({
  item,
  projectId,
  onChanged,
}: {
  item: SubmissionDeadline;
  projectId: string;
  onChanged: () => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Fields>(EMPTY);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const url = `/projects/${projectId}/submissions/${item.id}`;

  async function send(method: "PATCH" | "DELETE", payload?: Record<string, unknown>) {
    setBusy(true);
    setError(null);
    try {
      await sendJson(url, method, payload);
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
    if (await send("PATCH", { expected_version: item.version, ...body(draft) })) {
      setEditing(false);
    }
  }

  async function remove() {
    if (window.confirm("删除这条投稿计划？此操作不可恢复。")) {
      await send("DELETE");
    }
  }

  return (
    <li className="list-item" data-testid="submission" data-past={item.past}>
      {editing ? (
        <form className="stack" onSubmit={(event) => void save(event)}>
          <FieldInputs value={draft} onChange={setDraft} disabled={busy} />
          <div className="row">
            <button
              className="primary"
              disabled={busy || draft.venue.trim() === "" || draft.deadline === ""
                || draft.date_source.trim() === ""}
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
          </div>
        </form>
      ) : (
        <>
          <div className="row">
            <strong className="note-body" data-testid="submission-venue">
              {item.venue}
            </strong>
            {item.past && (
              <span className="badge queued" data-testid="submission-past">
                已截止
              </span>
            )}
          </div>
          <span className="muted small" data-testid="submission-time">
            {meetingZoneLabel(item.deadline_at, item.timezone)}
          </span>
          <span className="muted small" data-testid="submission-source">
            日期来源：{item.date_source}
          </span>
          {item.verified_at && (
            <span className="muted small" data-testid="submission-verified">
              核实于 {formatTime(item.verified_at)}
            </span>
          )}
        </>
      )}
      {error && <ErrorNotice error={error} />}
      {item.editable && !editing && (
        <div className="row">
          <button
            disabled={busy}
            data-testid="submission-edit"
            onClick={() => {
              setDraft(fieldsOf(item));
              setEditing(true);
            }}
          >
            编辑
          </button>
          {item.deletable && (
            <button
              className="danger"
              disabled={busy}
              data-testid="submission-delete"
              onClick={() => void remove()}
            >
              删除
            </button>
          )}
        </div>
      )}
    </li>
  );
}

export function Submissions({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const [offset, setOffset] = useState(0);
  const [items, setItems] = useState<SubmissionDeadline[]>([]);
  // canWrite is part of the key: archiving on this page changes every row's editable flag.
  const page = useResource(
    () =>
      api<SubmissionDeadlinesPage>(
        `/projects/${projectId}/submissions?limit=${PAGE}&offset=${offset}`,
      ),
    `${projectId}:${canWrite}:${offset}`,
  );
  useEffect(() => {
    if (!page.data) return;
    setItems((previous) => {
      if (offset === 0) return page.data!.items;
      const seen = new Set(previous.map((item) => item.id));
      return [...previous, ...page.data!.items.filter((item) => !seen.has(item.id))];
    });
  }, [page.data, offset]);
  useEffect(() => {
    setOffset(0);
  }, [projectId]);
  const [draft, setDraft] = useState<Fields>(EMPTY);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/submissions`, "POST", body(draft));
      setDraft(EMPTY);
      // A new plan may sort anywhere; go back to the first page so it is visible.
      if (offset === 0) await page.reload();
      else setOffset(0);
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" id="project-submissions" data-testid="submissions-panel">
      <h2>投稿计划</h2>
      <datalist id="submission-timezones">
        {ZONES.map((zone) => <option key={zone} value={zone} />)}
      </datalist>
      {canWrite && (
        <form className="stack" data-testid="submission-form" onSubmit={(event) => void create(event)}>
          <FieldInputs value={draft} onChange={setDraft} disabled={busy} />
          <div>
            <button
              className="primary"
              disabled={busy || draft.venue.trim() === "" || draft.deadline === ""
                || draft.date_source.trim() === ""}
            >
              登记投稿
            </button>
          </div>
        </form>
      )}
      {error && <ErrorNotice error={error} />}
      {page.loading && <Loading />}
      {page.error && <ErrorNotice error={page.error} onRetry={page.reload} />}
      {page.data && items.length === 0 && (
        <div className="empty" data-testid="submissions-empty">
          还没有投稿计划。
        </div>
      )}
      {page.data && items.length > 0 && (
        <ul className="list">
          {items.map((item) => (
            <SubmissionRow
              key={item.id}
              item={item}
              projectId={projectId}
              onChanged={async () => {
                if (offset === 0) await page.reload();
                else setOffset(0);
              }}
            />
          ))}
        </ul>
      )}
      {page.data && items.length > 0 && (
        <p className="muted small" data-testid="submissions-count">
          已显示 {items.length} / {page.data.total} 条。
        </p>
      )}
      {page.data && page.data.total > items.length && (
        <div className="row small" data-testid="submissions-truncated">
          <button
            type="button"
            data-testid="submissions-load-more"
            disabled={page.loading}
            onClick={() => setOffset(items.length)}
          >
            {page.loading ? "加载中…" : "加载更多"}
          </button>
        </div>
      )}
    </section>
  );
}
