"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";

import { MatrixTrend } from "@/components/MatrixTrend";
import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { BlocksPage } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const dimensions = [
  ["question", "研究问题"], ["method", "方法"], ["dataset", "数据集"],
  ["innovation", "创新"], ["limitations", "局限"],
] as const;
type Source = { block_id: string; page_no: number; status: "current" | "superseded_version" | "superseded_parse" | "missing" };
type Cell = { dimension: string; text: string; version: number; source: Source | null };
type MatrixClaim = { claim_id: string; kind: "question" | "hypothesis"; text: string; link: string; score: number };
type MatrixSentence = {
  index: number; text: string; start: number; end: number;
  claims: MatrixClaim[]; claim_reason: string | null;
};
type CellSentences = {
  paper_id: string; dimension: string; cell_version: number; text: string;
  source_status: "located" | "stale"; source_reason: string | null;
  block_id: string | null; page_no: number | null; block_start: number | null;
  sentences: MatrixSentence[]; reason: string | null; claims_reason: string | null;
};
type CustomDimension = { id: string; name: string; position: number; version: number; created_by: string; created_at: string; updated_at: string };
type Row = { paper_id: string; title: string | null; version_id: string | null; page_count: number | null; cells: Cell[] };
type Data = { rows: Row[]; has_more: boolean; dimensions: CustomDimension[] };
type Target = { key: string; label: string; customId?: string };
const LIMIT = 10;
const BLOCK_LIMIT = 100;
const stale = { superseded_version: "PDF 已换版", superseded_parse: "PDF 已重新解析", missing: "来源已不可用" };

const REASON_LABEL: Record<string, string> = {
  no_source: "该单元格没有附原文来源。",
  invalid_source: "来源记录无效。",
  source_block_missing: "来源原文块已不存在，无法定位句子。",
  cell_text_not_found: "单元格文字没有逐字出现在来源原文中，无法定位。",
  no_sentences: "来源中没有可拆分的句子。",
  no_claims: "项目里还没有可映射的研究问题或假设。",
  no_term_overlap: "该句与研究问题或假设没有可识别的词项重叠。",
  no_content_terms: "该句没有足够的内容词可用于映射。",
};

function CellSourcePanel({ projectId, row, target, cell }: {
  projectId: string; row: Row; target: Target; cell: Cell;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [data, setData] = useState<CellSentences | null>(null);

  async function load() {
    setBusy(true);
    setError(null);
    try {
      setData(await api<CellSentences>(
        `/projects/${projectId}/literature-matrix/${row.paper_id}/${encodeURIComponent(target.key)}/sentences`,
      ));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  const page = cell.source?.page_no;
  return (
    <div className="stack" data-testid="matrix-source-panel">
      <button
        type="button"
        data-testid="matrix-source"
        disabled={busy}
        aria-expanded={open}
        onClick={() => {
          if (open) {
            setOpen(false);
            return;
          }
          setOpen(true);
          if (!data) void load();
        }}
      >
        {busy
          ? "正在定位…"
          : `${cell.source?.status === "current" ? "查看原文来源" : "查看来源（可能过期）"}${page ? ` · 第 ${page} 页` : ""}`}
      </button>
      {open && error && <ErrorNotice error={error} onRetry={() => void load()} />}
      {open && data && (
        <div className="stack" data-testid="matrix-sentences" data-status={data.source_status}>
          <p className="muted small">
            {data.source_status === "located"
              ? `来源块第 ${data.page_no ?? "?"} 页 · 单元格起始字符 ${data.block_start ?? 0}`
              : `来源状态：${data.source_reason ?? "已过期"}`}
          </p>
          {data.reason && <p className="muted small">{REASON_LABEL[data.reason] ?? data.reason}</p>}
          {data.sentences.map((sentence) => (
            <div key={`${sentence.index}:${sentence.start}`} className="stack"
              data-testid="matrix-sentence">
              <span>
                {data.block_id && data.source_status === "located" ? (
                  <Link href={`/projects/${projectId}/papers/${row.paper_id}?block=${data.block_id}`}>
                    {sentence.text}
                  </Link>
                ) : sentence.text}
                <span className="muted small">
                  {" "}· 字符 {sentence.start}–{sentence.end}
                </span>
              </span>
              {sentence.claims.length > 0 ? (
                <ul className="list">
                  {sentence.claims.map((claim) => (
                    <li key={claim.claim_id} data-testid="matrix-claim" data-kind={claim.kind}>
                      <Link href={claim.link}>
                        {claim.kind === "question" ? "研究问题" : "研究假设"}：{claim.text}
                      </Link>
                    </li>
                  ))}
                </ul>
              ) : (
                <span className="muted small">
                  {sentence.claim_reason
                    ? REASON_LABEL[sentence.claim_reason] ?? sentence.claim_reason
                    : "没有可映射的论断。"}
                </span>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function EditCell({ projectId, row, target, current, onClose, onSave }: {
  projectId: string; row: Row; target: Target; current: Cell | undefined;
  onClose: () => void; onSave: () => Promise<void>;
}) {
  const [value, setValue] = useState(current?.text ?? "");
  const [citation, setCitation] = useState(current?.source?.status === "current" ? current.source.block_id : "");
  const [page, setPage] = useState(current?.source?.page_no ?? 1);
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const pages = row.page_count ?? 0;
  const blocks = useResource(
    () => row.version_id && pages && page >= 1 && page <= pages
      ? api<BlocksPage>(`/projects/${projectId}/papers/${row.paper_id}/versions/${row.version_id}/blocks?page=${page}&offset=${offset}&limit=${BLOCK_LIMIT}`)
      : Promise.resolve(null),
    `${row.version_id}:${pages}:${page}:${offset}`,
  );
  // Fixed dimensions keep the old path; custom cells are addressed by definition id.
  const path = target.customId
    ? `${row.paper_id}/custom/${target.customId}`
    : `${row.paper_id}/${target.key}`;

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/literature-matrix/${path}`, "PUT", {
        text: value.trim(), block_id: value.trim() ? citation || null : null,
        expected_version: current?.version ?? 0,
      });
      await onSave();
      onClose();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={save} aria-label="编辑矩阵单元格">
      <h3>{row.title ?? "未命名文献"} · {target.label}</h3>
      <label>对照内容<textarea value={value} maxLength={2000} onChange={(event) => setValue(event.target.value)} /></label>
      {current?.source && current.source.status !== "current" && (
        <p className="muted small">旧出处已过期；保存前可重新选择原文，或保存为未附证据。</p>
      )}
      {pages > 0 && (
        <>
          <label>证据页码<input type="number" min={1} max={pages} value={page || ""} onChange={(event) => { setPage(event.target.valueAsNumber || 0); setOffset(0); }} /></label>
          <label>原文片段<select value={citation} onChange={(event) => setCitation(event.target.value)}>
            <option value="">未附证据</option>
            {citation && !blocks.data?.items.some((item) => item.id === citation) && <option value={citation}>保留已选片段</option>}
            {blocks.data?.items.map((item) => <option key={item.id} value={item.id}>{item.text.slice(0, 160)}</option>)}
          </select></label>
          {blocks.error && <ErrorNotice error={blocks.error} onRetry={blocks.reload} />}
          <div className="row">
            {offset > 0 && <button type="button" onClick={() => setOffset((n) => Math.max(0, n - BLOCK_LIMIT))}>上一批片段</button>}
            {(blocks.data?.total ?? 0) > offset + BLOCK_LIMIT && <button type="button" onClick={() => setOffset((n) => n + BLOCK_LIMIT)}>下一批片段</button>}
          </div>
        </>
      )}
      {error && <ErrorNotice error={error} />}
      {error?.status === 409 && <p>请取消本次编辑并刷新矩阵，再基于最新内容修改。</p>}
      <div className="row">
        <button type="submit" disabled={busy}>保存矩阵内容</button>
        <button type="button" disabled={busy} onClick={onClose}>取消编辑</button>
      </div>
    </form>
  );
}

function DimensionManager({ projectId, items, onChanged }: {
  projectId: string; items: CustomDimension[]; onChanged: () => Promise<void>;
}) {
  const [name, setName] = useState("");
  const [renaming, setRenaming] = useState<{ id: string; draft: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const base = `/projects/${projectId}/matrix-dimensions`;

  async function run(action: () => Promise<unknown>): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      await action();
      await onChanged();
      return true;
    } catch (failure) {
      setError(failure as ApiFailure);
      return false;
    } finally {
      setBusy(false);
    }
  }

  function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) return;
    void run(async () => {
      await sendJson(base, "POST", { name: trimmed });
      setName("");
    });
  }

  async function saveRename(event: FormEvent<HTMLFormElement>, item: CustomDimension) {
    event.preventDefault();
    if (!renaming || renaming.id !== item.id) return;
    const next = renaming.draft.trim();
    if (!next) return;
    const saved = await run(() =>
      sendJson(`${base}/${item.id}`, "PATCH", { name: next, expected_version: item.version }),
    );
    if (saved) setRenaming(null);
  }

  async function move(index: number, delta: number) {
    const ordered = items.map((item) => item.id);
    const [moved] = ordered.splice(index, 1);
    if (!moved) return;
    ordered.splice(index + delta, 0, moved);
    await run(() => sendJson(`${base}/order`, "PUT", { ordered_ids: ordered }));
  }

  async function remove(item: CustomDimension) {
    if (!window.confirm(`删除维度「${item.name}」？该维度下所有文献的对照内容会一起删除，不可恢复。`)) {
      return;
    }
    await run(() => sendJson(`${base}/${item.id}`, "DELETE"));
  }

  return (
    <div className="stack" data-testid="matrix-dimension-manager">
      <h3>自定义维度</h3>
      <p className="muted small">固定五个维度始终排在最前；这里的维度按顺序追加到矩阵右侧。</p>
      {error && <ErrorNotice error={error} />}
      <form className="row" onSubmit={add}>
        <label style={{ width: "auto" }}>
          新维度名称
          <input
            data-testid="matrix-custom-name"
            aria-label="新维度名称"
            value={name}
            maxLength={40}
            placeholder="例如：可复现性"
            disabled={busy}
            onChange={(event) => setName(event.target.value)}
          />
        </label>
        <button className="primary" data-testid="matrix-custom-add" disabled={busy || !name.trim()}>
          添加自定义维度
        </button>
      </form>
      {items.length > 0 ? (
        <ul className="list">
          {items.map((item, index) => (
            <li className="list-item" key={item.id} data-testid="matrix-dimension-row">
              {renaming?.id === item.id ? (
                <form className="row" onSubmit={(event) => void saveRename(event, item)}>
                  <input
                    aria-label={`重命名${item.name}`}
                    maxLength={40}
                    value={renaming.draft}
                    disabled={busy}
                    onChange={(event) => setRenaming({ id: item.id, draft: event.target.value })}
                  />
                  <button className="primary" disabled={busy || !renaming.draft.trim()}>保存</button>
                  <button type="button" disabled={busy} onClick={() => setRenaming(null)}>取消</button>
                </form>
              ) : (
                <>
                  <span>{item.name}</span>
                  <div className="row">
                    <button
                      type="button"
                      data-testid="matrix-dimension-up"
                      aria-label={`上移${item.name}`}
                      disabled={busy || index === 0}
                      onClick={() => void move(index, -1)}
                    >
                      上移
                    </button>
                    <button
                      type="button"
                      data-testid="matrix-dimension-down"
                      aria-label={`下移${item.name}`}
                      disabled={busy || index === items.length - 1}
                      onClick={() => void move(index, 1)}
                    >
                      下移
                    </button>
                    <button type="button" disabled={busy} onClick={() => setRenaming({ id: item.id, draft: item.name })}>
                      重命名
                    </button>
                    <button
                      type="button"
                      className="danger"
                      data-testid="matrix-dimension-delete"
                      disabled={busy}
                      onClick={() => void remove(item)}
                    >
                      删除
                    </button>
                  </div>
                </>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted small">还没有自定义维度。</p>
      )}
    </div>
  );
}

export function LiteratureMatrix({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const [offset, setOffset] = useState(0);
  const [editing, setEditing] = useState<{ row: Row; target: Target; current: Cell | undefined } | null>(null);
  const data = useResource(() => api<Data>(`/projects/${projectId}/literature-matrix?offset=${offset}&limit=${LIMIT}`), `${projectId}:${offset}`);
  const custom = data.data?.dimensions ?? [];
  const targets: Target[] = [
    ...dimensions.map(([key, label]): Target => ({ key, label })),
    ...custom.map((item): Target => ({ key: `custom:${item.id}`, label: item.name, customId: item.id })),
  ];
  if (editing) return (
    <section className="panel stack" aria-label="文献矩阵">
      <h2>文献矩阵</h2>
      <EditCell {...editing} projectId={projectId} onSave={data.reload} onClose={() => setEditing(null)} />
    </section>
  );
  return (
    <section className="panel stack" aria-label="文献矩阵">
      <h2>文献矩阵</h2>
      {canWrite && <DimensionManager projectId={projectId} items={custom} onChanged={data.reload} />}
      {data.loading && <Loading />}
      {data.error && <ErrorNotice error={data.error} onRetry={data.reload} />}
      {data.data && !data.data.rows.length && <p className="muted">这一页没有文献。</p>}
      {!!data.data?.rows.length && (
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", minWidth: `${54 + custom.length * 9}rem`, textAlign: "left" }}>
            <thead><tr><th scope="col">文献</th>{dimensions.map(([key, label]) => <th key={key} scope="col">{label}</th>)}{custom.map((item) => <th key={item.id} scope="col" data-testid="matrix-custom-column">{item.name}</th>)}</tr></thead>
            <tbody>{data.data.rows.map((row) => (
              <tr key={row.paper_id}>
                <th scope="row" style={{ verticalAlign: "top" }}><Link href={`/projects/${projectId}/papers/${row.paper_id}`}>{row.title ?? "未命名文献"}</Link></th>
                {targets.map((target) => {
                  const cell = row.cells.find((item) => item.dimension === target.key);
                  return <td key={target.key} style={{ verticalAlign: "top", padding: ".5rem", minWidth: "8rem" }}>
                    <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{cell?.text || "未记录"}</p>
                    {cell?.source && (
                      <CellSourcePanel projectId={projectId} row={row} target={target} cell={cell} />
                    )}
                    {cell?.source && cell.source.status !== "current" && <p className="muted small">{stale[cell.source.status]}</p>}
                    {cell?.text && !cell.source && <p className="muted small">未附证据</p>}
                    {canWrite && <button type="button" onClick={() => setEditing({ row, target, current: cell })}>编辑{target.label}</button>}
                  </td>;
                })}
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      <div className="row">
        <button type="button" onClick={() => void data.reload()}>刷新矩阵</button>
        {offset > 0 && <button type="button" onClick={() => setOffset((n) => Math.max(0, n - LIMIT))}>上一页</button>}
        {data.data?.has_more && <button type="button" onClick={() => setOffset((n) => n + LIMIT)}>下一页</button>}
      </div>
      <MatrixTrend projectId={projectId} />
    </section>
  );
}
