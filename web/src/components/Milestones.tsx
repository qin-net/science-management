"use client";

import { type FormEvent, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { Milestone, MilestonesPage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const PAGE_SIZE = 40;
const STATE = { planned: "待验收", accepted: "已验收", archived: "已归档" } as const;
const TRANSITION = { accept: "验收里程碑", reopen: "重新打开", archive: "归档", restore: "恢复" };
type Action = keyof typeof TRANSITION;

const draft = (item?: Milestone) => ({
  title: item?.title ?? "", criteria: item?.criteria ?? "", due_date: item?.due_date ?? "",
});

function MilestoneFields({ value, onChange, disabled }: {
  value: ReturnType<typeof draft>;
  onChange: (data: ReturnType<typeof draft>) => void;
  disabled: boolean;
}) {
  return (
    <>
      <div className="row">
        <label>里程碑标题
          <input value={value.title} required maxLength={200} disabled={disabled}
            onChange={(event) => onChange({ ...value, title: event.target.value })} />
        </label>
        <label>目标日期
          <input type="date" value={value.due_date} disabled={disabled}
            onChange={(event) => onChange({ ...value, due_date: event.target.value })} />
        </label>
      </div>
      <label>验收条件
        <textarea value={value.criteria} required maxLength={2000} rows={3} disabled={disabled}
          onChange={(event) => onChange({ ...value, criteria: event.target.value })} />
      </label>
    </>
  );
}

function MilestoneSummary({ item }: { item: Milestone }) {
  return (
    <>
      <div className="row">
        <strong className="note-body" data-testid="milestone-title">{item.title}</strong>
        <span className={`badge ${item.state === "accepted" ? "succeeded" : "queued"}`}
          data-testid="milestone-state">{STATE[item.state]}</span>
        <span className="muted small">v{item.version}{item.due_date && ` · 目标 ${item.due_date}`}</span>
      </div>
      <div>
        <span className="muted small">验收条件</span>
        <p className="note-body" data-testid="milestone-criteria">{item.criteria}</p>
      </div>
      {item.verification && (
        <div>
          <span className="muted small">核验记录</span>
          <p className="note-body" data-testid="milestone-verification">{item.verification}</p>
        </div>
      )}
    </>
  );
}

function History({ projectId, id, version }: { projectId: string; id: string; version: string }) {
  const result = useResource(
    () => api<Milestone>(`/projects/${projectId}/milestones/${encodeURIComponent(id)}?version=${encodeURIComponent(version)}`),
    `${projectId}:${id}:${version}`,
  );
  const node = useRef<HTMLElement>(null);
  useEffect(() => {
    if (result.data) node.current?.scrollIntoView({ block: "nearest" });
  }, [result.data]);
  return (
    <article className="panel stack" ref={node} data-testid="milestone-history">
      <h3>里程碑版本</h3>
      {result.loading && <Loading />}
      {result.error && <ErrorNotice error={result.error} onRetry={result.reload} />}
      {result.data && (
        <>
          <p className="muted small">
            {result.data.version === result.data.current_version
              ? `当前版本 v${result.data.version}`
              : `历史版本 v${result.data.version} · 当前 v${result.data.current_version}`}
          </p>
          <MilestoneSummary item={result.data} />
        </>
      )}
    </article>
  );
}

function MilestoneCard({ item, canWrite, reload }: {
  item: Milestone;
  canWrite: boolean;
  reload: () => Promise<void>;
}) {
  const path = `/projects/${item.project_id}/milestones/${item.id}`;
  const [mode, setMode] = useState<"view" | "edit" | "accept">("view");
  const [fields, setFields] = useState(() => draft(item));
  const [verification, setVerification] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function submit(method: "POST" | "PATCH", suffix: string, body: object) {
    setBusy(true);
    setError(null);
    try {
      await sendJson(path + suffix, method, { ...body, expected_version: item.version });
      setMode("view");
      await reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  async function transition(action: Action) {
    await submit("POST", "/transition", {
      action, ...(action === "accept" ? { verification } : {}),
    });
  }

  function save(event: FormEvent) {
    event.preventDefault();
    if (mode === "edit") {
      void submit("PATCH", "", { ...fields, due_date: fields.due_date || null });
    } else if (mode === "accept") {
      void transition("accept");
    }
  }

  return (
    <li className="list-item stack" data-testid="milestone-card">
      <MilestoneSummary item={item} />
      {canWrite && mode === "view" && (
        <div className="row">
          {item.state === "planned" && (
            <>
              <button type="button" disabled={busy}
                onClick={() => { setFields(draft(item)); setError(null); setMode("edit"); }}>
                编辑里程碑
              </button>
              <button type="button" disabled={busy}
                onClick={() => { setVerification(""); setError(null); setMode("accept"); }}>
                {TRANSITION.accept}
              </button>
            </>
          )}
          {item.state === "accepted" && (
            <button type="button" disabled={busy} onClick={() => void transition("reopen")}>
              {TRANSITION.reopen}
            </button>
          )}
          <button type="button" disabled={busy}
            onClick={() => void transition(item.state === "archived" ? "restore" : "archive")}>
            {item.state === "archived" ? TRANSITION.restore : TRANSITION.archive}
          </button>
        </div>
      )}
      {canWrite && mode !== "view" && (
        <form className="stack" onSubmit={save}>
          {mode === "edit" ? (
            <MilestoneFields value={fields} onChange={setFields} disabled={busy} />
          ) : (
            <label>核验记录
              <textarea required maxLength={2000} rows={3} disabled={busy} value={verification}
                onChange={(event) => setVerification(event.target.value)} />
            </label>
          )}
          <div className="row">
            <button className="primary" disabled={busy}>{mode === "edit" ? "保存里程碑" : "确认验收"}</button>
            <button type="button" disabled={busy}
              onClick={() => { setError(null); setMode("view"); }}>取消</button>
          </div>
        </form>
      )}
      {error && <ErrorNotice error={error} onRetry={reload} />}
    </li>
  );
}

export function Milestones({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const [fields, setFields] = useState(() => draft());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [archived, setArchived] = useState(false);
  const [offset, setOffset] = useState(0);
  const params = useSearchParams();
  const linkedId = params.get("milestone");
  const linkedVersion = params.get("milestone_version");
  const path = `/projects/${projectId}/milestones`;
  const list = useResource(
    () => api<MilestonesPage>(`${path}?included=${archived ? "all" : "active"}&offset=${offset}`),
    `${projectId}:${archived}:${offset}`,
  );

  async function create(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(path, "POST", { ...fields, due_date: fields.due_date || null });
      setFields(draft());
      if (offset > 0) setOffset(0);
      else await list.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel stack" id="milestones" data-testid="milestones-panel">
      <div className="row-between">
        <h2>里程碑</h2>
        <label className="row small">
          <input type="checkbox" style={{ width: "auto" }} checked={archived}
            onChange={(event) => { setOffset(0); setArchived(event.target.checked); }} />
          显示归档
        </label>
      </div>
      {linkedId && linkedVersion && (
        <History key={`${linkedId}:${linkedVersion}`} projectId={projectId}
          id={linkedId} version={linkedVersion} />
      )}
      {canWrite && (
        <form className="stack" data-testid="milestone-form" onSubmit={(event) => void create(event)}>
          <MilestoneFields value={fields} onChange={setFields} disabled={busy} />
          <div><button className="primary" disabled={busy}>新建里程碑</button></div>
        </form>
      )}
      {error && <ErrorNotice error={error} />}
      {list.loading && <Loading />}
      {list.error && <ErrorNotice error={list.error} onRetry={list.reload} />}
      {list.data && (
        <>
          {list.data.items.length === 0 && <div className="empty">这页没有里程碑。</div>}
          <ul className="list">
            {list.data.items.map((item) => (
              <MilestoneCard key={`${item.id}:${item.version}`} item={item}
                canWrite={canWrite} reload={list.reload} />
            ))}
          </ul>
          {(offset > 0 || list.data.total > PAGE_SIZE) && (
            <div className="row small">
              <button type="button" disabled={offset === 0}
                onClick={() => setOffset(offset - PAGE_SIZE)}>上一页</button>
              <span>第 {Math.floor(offset / PAGE_SIZE) + 1} 页，共 {list.data.total} 项</span>
              <button type="button" disabled={offset + PAGE_SIZE >= list.data.total}
                onClick={() => setOffset(offset + PAGE_SIZE)}>下一页</button>
            </div>
          )}
        </>
      )}
    </section>
  );
}
