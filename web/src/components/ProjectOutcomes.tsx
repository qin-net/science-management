"use client";

import { type FormEvent, useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type {
  ManuscriptVersionOption,
  ManuscriptVersionOptions,
  OutcomeStage,
  ProjectOutcome,
  ProjectOutcomesPage,
} from "@/lib/types";
import { useResource } from "@/lib/useResource";

const STAGES: OutcomeStage[] = [
  "draft",
  "submitted",
  "under_review",
  "revision",
  "accepted",
  "published",
  "withdrawn",
];

const STAGE_LABELS: Record<OutcomeStage, string> = {
  draft: "草稿",
  submitted: "已投稿",
  under_review: "审稿中",
  revision: "修回",
  accepted: "已录用",
  published: "已发表",
  withdrawn: "已撤回",
};

// The same explicit map the server enforces. The UI only offers valid edges; the server is
// still the authority and rejects anything else with invalid_transition.
const ALLOWED: Record<OutcomeStage, OutcomeStage[]> = {
  draft: ["submitted", "withdrawn"],
  submitted: ["under_review", "revision", "accepted", "withdrawn"],
  under_review: ["revision", "accepted", "withdrawn"],
  revision: ["submitted", "accepted", "withdrawn"],
  accepted: ["published", "withdrawn"],
  published: [],
  withdrawn: [],
};

type Fields = {
  title: string;
  venue: string;
  submitted: string;
  revised: string;
  accepted: string;
  published: string;
  doi: string;
  code: string;
  data: string;
  notes: string;
};

const EMPTY: Fields = {
  title: "",
  venue: "",
  submitted: "",
  revised: "",
  accepted: "",
  published: "",
  doi: "",
  code: "",
  data: "",
  notes: "",
};

function fieldsOf(item: ProjectOutcome): Fields {
  return {
    title: item.title,
    venue: item.venue,
    submitted: item.submitted_on ?? "",
    revised: item.revised_on ?? "",
    accepted: item.accepted_on ?? "",
    published: item.published_on ?? "",
    doi: item.doi ?? "",
    code: item.code_url ?? "",
    data: item.data_url ?? "",
    notes: item.notes,
  };
}

const textOrNull = (value: string): string | null => {
  const trimmed = value.trim();
  return trimmed === "" ? null : trimmed;
};
const dateOrNull = (value: string): string | null => (value === "" ? null : value);

/** Every field that is not the status itself; shared by create, edit and transition. */
function detailBody(value: Fields) {
  return {
    submitted_on: dateOrNull(value.submitted),
    revised_on: dateOrNull(value.revised),
    accepted_on: dateOrNull(value.accepted),
    published_on: dateOrNull(value.published),
    doi: textOrNull(value.doi),
    code_url: textOrNull(value.code),
    data_url: textOrNull(value.data),
    notes: value.notes,
  };
}

function DateInputs({ value, onChange, disabled }: {
  value: Fields;
  onChange: (next: Fields) => void;
  disabled: boolean;
}) {
  const set = <K extends keyof Fields>(key: K, next: Fields[K]) =>
    onChange({ ...value, [key]: next });
  return (
    <div className="row">
      <label>
        投稿日期
        <input type="date" value={value.submitted} disabled={disabled}
          onChange={(event) => set("submitted", event.target.value)} />
      </label>
      <label>
        修回日期
        <input type="date" value={value.revised} disabled={disabled}
          onChange={(event) => set("revised", event.target.value)} />
      </label>
      <label>
        录用日期
        <input type="date" value={value.accepted} disabled={disabled}
          onChange={(event) => set("accepted", event.target.value)} />
      </label>
      <label>
        发表日期
        <input type="date" value={value.published} disabled={disabled}
          onChange={(event) => set("published", event.target.value)} />
      </label>
    </div>
  );
}

function LinkInputs({ value, onChange, disabled }: {
  value: Fields;
  onChange: (next: Fields) => void;
  disabled: boolean;
}) {
  const set = <K extends keyof Fields>(key: K, next: Fields[K]) =>
    onChange({ ...value, [key]: next });
  return (
    <>
      <label>
        DOI（可选）
        <input value={value.doi} maxLength={255} placeholder="10.1234/example" disabled={disabled}
          onChange={(event) => set("doi", event.target.value)} />
      </label>
      <div className="row">
        <label>
          代码链接（可选，https）
          <input value={value.code} maxLength={500} placeholder="https://" disabled={disabled}
            onChange={(event) => set("code", event.target.value)} />
        </label>
        <label>
          数据链接（可选，https）
          <input value={value.data} maxLength={500} placeholder="https://" disabled={disabled}
            onChange={(event) => set("data", event.target.value)} />
        </label>
      </div>
      <label>
        备注
        <textarea value={value.notes} maxLength={2000} rows={2} disabled={disabled}
          onChange={(event) => set("notes", event.target.value)} />
      </label>
    </>
  );
}

function ManuscriptSelect({ options, value, onChange, disabled }: {
  options: ManuscriptVersionOption[];
  value: string;
  onChange: (next: string) => void;
  disabled: boolean;
}) {
  return (
    <label>
      最终稿版本
      <select value={value} disabled={disabled} onChange={(event) => onChange(event.target.value)}>
        <option value="">未绑定</option>
        {options.map((option) => (
          <option key={option.id} value={option.id}>
            第 {option.version_no} 版 · {option.title || "未命名"} · {option.question}
          </option>
        ))}
      </select>
    </label>
  );
}

function OutcomeRow({ item, projectId, canWrite, options, onChanged, reloadOptions }: {
  item: ProjectOutcome;
  projectId: string;
  canWrite: boolean;
  options: ManuscriptVersionOption[];
  onChanged: () => Promise<void>;
  reloadOptions: () => Promise<void>;
}) {
  const [mode, setMode] = useState<"none" | "edit" | "transition">("none");
  const [draft, setDraft] = useState<Fields>(EMPTY);
  const [manuscriptId, setManuscriptId] = useState("");
  const [target, setTarget] = useState<OutcomeStage | "">("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const allowed = ALLOWED[item.stage];
  const url = `/projects/${projectId}/outcomes/${item.id}`;

  async function send(path: string, method: "PATCH" | "POST", body: Record<string, unknown>) {
    setBusy(true);
    setError(null);
    try {
      await sendJson(path, method, body);
      await onChanged();
      setMode("none");
      return true;
    } catch (failure) {
      // Keep the draft so a version conflict or a missing field does not lose typed text.
      setError(failure as ApiFailure);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function saveEdit(event: FormEvent) {
    event.preventDefault();
    await send(url, "PATCH", {
      expected_version: item.version,
      title: draft.title,
      venue: draft.venue,
      manuscript_version_id: manuscriptId === "" ? null : manuscriptId,
      ...detailBody(draft),
    });
  }

  async function saveTransition(event: FormEvent) {
    event.preventDefault();
    if (target === "") {
      return;
    }
    await send(`${url}/transitions`, "POST", {
      expected_version: item.version,
      stage: target,
      reason: reason.trim() === "" ? undefined : reason.trim(),
      manuscript_version_id: manuscriptId === "" ? null : manuscriptId,
      ...detailBody(draft),
    });
  }

  function startEdit() {
    // Manuscripts may have been saved after this panel first loaded.
    void reloadOptions();
    setDraft(fieldsOf(item));
    setManuscriptId(item.manuscript_version_id ?? "");
    setError(null);
    setMode("edit");
  }

  function startTransition() {
    void reloadOptions();
    setDraft(fieldsOf(item));
    setManuscriptId(item.manuscript_version_id ?? "");
    setTarget(allowed[0] ?? "");
    setReason("");
    setError(null);
    setMode("transition");
  }

  const dates: [string, string][] = [];
  if (item.submitted_on) dates.push(["投稿", item.submitted_on]);
  if (item.revised_on) dates.push(["修回", item.revised_on]);
  if (item.accepted_on) dates.push(["录用", item.accepted_on]);
  if (item.published_on) dates.push(["发表", item.published_on]);

  return (
    <li className="list-item" data-testid="outcome" data-stage={item.stage}
      data-outcome-id={item.id} data-version={item.version}>
      <div className="row">
        <strong className="note-body" data-testid="outcome-title">{item.title}</strong>
        <span className={`badge ${item.stage === "accepted" || item.stage === "published"
          ? "succeeded" : item.stage === "submitted" || item.stage === "under_review"
            ? "running" : "queued"}`} data-testid="outcome-stage">
          {STAGE_LABELS[item.stage]}
        </span>
      </div>
      <span className="muted small" data-testid="outcome-venue">目标：{item.venue}</span>
      {dates.length > 0 && (
        <span className="muted small" data-testid="outcome-dates">
          {dates.map(([label, value]) => `${label} ${value}`).join(" · ")}
        </span>
      )}
      {item.manuscript ? (
        <span className="small" data-testid="outcome-manuscript">
          最终稿：
          <a href={`/projects/${projectId}/planning#project-questions`}>
            {item.manuscript.title || "未命名"} · 第 {item.manuscript.version_no} 版
          </a>
        </span>
      ) : (
        <span className="muted small" data-testid="outcome-manuscript">最终稿：未绑定</span>
      )}
      {item.doi ? (
        <span className="muted small" data-testid="outcome-doi">
          DOI：{item.doi}（{item.doi_status === "unverified" ? "未核验" : "未登记"}）
        </span>
      ) : (
        <span className="muted small" data-testid="outcome-doi">DOI 未登记</span>
      )}
      <div className="row" data-testid="outcome-links">
        {item.code_url && (
          <a href={item.code_url} target="_blank" rel="noreferrer">代码</a>
        )}
        {item.data_url && (
          <a href={item.data_url} target="_blank" rel="noreferrer">数据</a>
        )}
      </div>
      {item.notes && <p className="note-body small" data-testid="outcome-notes">{item.notes}</p>}
      <ol className="stack small" aria-label="状态历史" data-testid="outcome-history">
        {item.history.map((row) => (
          <li key={row.id} data-testid="outcome-history-item">
            <span className="muted">{formatTime(row.created_at)}</span>
            {" · "}
            <span>{row.actor_name || row.actor_id}</span>
            {" · "}
            <span>
              {row.from_stage
                ? `${STAGE_LABELS[row.from_stage]} → ${STAGE_LABELS[row.to_stage]}`
                : `创建 → ${STAGE_LABELS[row.to_stage]}`}
            </span>
            {row.reason && <span className="muted small"> · 原因：{row.reason}</span>}
          </li>
        ))}
      </ol>

      {error && <ErrorNotice error={error} />}

      {mode === "edit" && (
        <form className="stack" onSubmit={(event) => void saveEdit(event)}>
          <label>
            标题
            <input value={draft.title} maxLength={200} required disabled={busy}
              onChange={(event) => setDraft({ ...draft, title: event.target.value })} />
          </label>
          <label>
            目标会议或期刊
            <input value={draft.venue} maxLength={200} required disabled={busy}
              onChange={(event) => setDraft({ ...draft, venue: event.target.value })} />
          </label>
          <ManuscriptSelect options={options} value={manuscriptId} onChange={setManuscriptId}
            disabled={busy} />
          <DateInputs value={draft} onChange={setDraft} disabled={busy} />
          <LinkInputs value={draft} onChange={setDraft} disabled={busy} />
          <div className="row">
            <button className="primary" disabled={busy || draft.title.trim() === ""
              || draft.venue.trim() === ""}>保存信息</button>
            <button type="button" disabled={busy} onClick={() => { setMode("none"); setError(null); }}>
              取消
            </button>
          </div>
        </form>
      )}

      {mode === "transition" && (
        <form className="stack" onSubmit={(event) => void saveTransition(event)}>
          <label>
            变更为
            <select value={target} disabled={busy}
              onChange={(event) => setTarget(event.target.value as OutcomeStage)}>
              {allowed.map((stage) => (
                <option key={stage} value={stage}>{STAGE_LABELS[stage]}</option>
              ))}
            </select>
          </label>
          <label>
            变更原因（可选）
            <textarea value={reason} maxLength={1000} rows={2} disabled={busy}
              onChange={(event) => setReason(event.target.value)} />
          </label>
          <ManuscriptSelect options={options} value={manuscriptId} onChange={setManuscriptId}
            disabled={busy} />
          <DateInputs value={draft} onChange={setDraft} disabled={busy} />
          <LinkInputs value={draft} onChange={setDraft} disabled={busy} />
          <div className="row">
            <button className="primary" disabled={busy || target === ""}>确认变更</button>
            <button type="button" disabled={busy} onClick={() => { setMode("none"); setError(null); }}>
              取消
            </button>
          </div>
        </form>
      )}

      {canWrite && mode === "none" && (
        <div className="row">
          <button type="button" disabled={busy} onClick={startEdit}>编辑信息</button>
          {allowed.length > 0 ? (
            <button type="button" disabled={busy} onClick={startTransition}>变更状态</button>
          ) : (
            <span className="muted small">已结束，无可用的状态变更</span>
          )}
        </div>
      )}
    </li>
  );
}

export function ProjectOutcomes({ projectId, canWrite }: {
  projectId: string;
  canWrite: boolean;
}) {
  const [stage, setStage] = useState<OutcomeStage | "">("");
  const [draft, setDraft] = useState<Fields>(EMPTY);
  const [createStage, setCreateStage] = useState<"draft" | "submitted">("draft");
  const [error, setError] = useState<ApiFailure | null>(null);
  const [busy, setBusy] = useState(false);
  const query = stage === "" ? "" : `?stage=${stage}`;
  const page = useResource(
    () => api<ProjectOutcomesPage>(`/projects/${projectId}/outcomes${query}`),
    `${projectId}:${canWrite}:${stage}`,
  );
  const options = useResource(
    () => api<ManuscriptVersionOptions>(`/projects/${projectId}/outcomes/manuscript-options`),
    `${projectId}:manuscript-options`,
  );

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/outcomes`, "POST", {
        title: draft.title,
        venue: draft.venue,
        stage: createStage,
        ...detailBody(draft),
      });
      setDraft(EMPTY);
      setCreateStage("draft");
      await page.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const items = page.data?.items ?? [];
  const manuscriptOptions = options.data?.items ?? [];

  return (
    <section className="panel stack" id="project-outcomes" data-testid="outcomes-panel"
      aria-label="论文成果">
      <h2>论文成果</h2>
      <p className="muted small">
        登记投稿、修回、录用与发表状态；每次状态变更都会追加一条不可改写的历史。
      </p>
      <label>
        按阶段筛选
        <select value={stage} data-testid="outcomes-filter"
          onChange={(event) => setStage(event.target.value as OutcomeStage | "")}>
          <option value="">全部</option>
          {STAGES.map((value) => (
            <option key={value} value={value}>{STAGE_LABELS[value]}</option>
          ))}
        </select>
      </label>

      {canWrite && (
        <form className="stack" data-testid="outcome-form" onSubmit={(event) => void create(event)}>
          <label>
            标题
            <input value={draft.title} maxLength={200} required disabled={busy}
              onChange={(event) => setDraft({ ...draft, title: event.target.value })} />
          </label>
          <label>
            目标会议或期刊
            <input value={draft.venue} maxLength={200} required disabled={busy}
              onChange={(event) => setDraft({ ...draft, venue: event.target.value })} />
          </label>
          <label>
            初始阶段
            <select value={createStage} disabled={busy}
              onChange={(event) => setCreateStage(event.target.value as "draft" | "submitted")}>
              <option value="draft">草稿</option>
              <option value="submitted">已投稿</option>
            </select>
          </label>
          <DateInputs value={draft} onChange={setDraft} disabled={busy} />
          <LinkInputs value={draft} onChange={setDraft} disabled={busy} />
          <div>
            <button className="primary" disabled={busy || draft.title.trim() === ""
              || draft.venue.trim() === ""
              || (createStage === "submitted" && draft.submitted === "")}>
              登记成果
            </button>
          </div>
        </form>
      )}
      {error && <ErrorNotice error={error} />}
      {page.loading && <Loading />}
      {page.error && <ErrorNotice error={page.error} onRetry={page.reload} />}
      {options.error && <ErrorNotice error={options.error} onRetry={options.reload} />}
      {page.data && items.length === 0 && (
        <div className="empty" data-testid="outcomes-empty">还没有论文成果。</div>
      )}
      {page.data?.truncated && (
        <p className="muted small" data-testid="outcomes-truncated">
          仅显示最近 {items.length} 条，共 {page.data.total} 条；更早的成果暂未列出。
        </p>
      )}
      {page.data && items.length > 0 && (
        <ul className="list">
          {items.map((item) => (
            <OutcomeRow key={item.id} item={item} projectId={projectId}
              canWrite={canWrite && item.editable} options={manuscriptOptions}
              onChanged={page.reload} reloadOptions={options.reload} />
          ))}
        </ul>
      )}
    </section>
  );
}
