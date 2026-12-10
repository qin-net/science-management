"use client";

import { useState } from "react";

import { Manuscript } from "@/components/Manuscript";
import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure } from "@/lib/api";
import { useResource } from "@/lib/useResource";

type Materials = {
  papers: number;
  hypotheses: number;
  experiments: number;
  meetings: number;
  manuscript_count: number;
  delivery_count: number;
  manuscripts: { question_id: string; question: string; title: string; version: number }[];
  deliveries: { report_id: string; start_date: string; end_date: string; timezone: string; version: number }[];
};

const PAGE_SIZE = 10;

type DeliveryManifest = {
  schema_version: number;
  project_id: string;
  project_name: string;
  generated_at: string;
  complete: boolean;
  members: { path: string; kind: string; size_bytes: number; sha256: string }[];
  missing: { item: string; reason: string }[];
};

const MISSING_LABEL: Record<string, string> = {
  manuscript: "最新稿件",
  weekly_report_archive: "周报成果归档",
  literature_matrix: "文献矩阵",
  literature_matrix_truncated: "文献矩阵（截断）",
  experiment_manifests: "实验记录清单",
  experiment_manifests_truncated: "实验记录清单（截断）",
};

/** Download a unified project delivery ZIP and surface any explicit missing items. */
function DeliveryPack({ projectId }: { projectId: string }) {
  const [busy, setBusy] = useState(false);
  const [manifest, setManifest] = useState<DeliveryManifest | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);
  const endpoint = `/projects/${projectId}/delivery-pack`;

  async function download() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const data = await api<DeliveryManifest>(`${endpoint}?manifest_only=true`);
      setManifest(data);
      const link = document.createElement("a");
      link.href = `/api/v1${endpoint}`;
      link.download = `project-delivery-${projectId.slice(0, 8)}.zip`;
      document.body.appendChild(link);
      link.click();
      link.remove();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack" aria-label="项目交付包">
      <div className="row">
        <button type="button" disabled={busy} onClick={() => void download()}>
          {busy ? "打包中…" : "下载项目交付包"}
        </button>
        <span className="small muted">ZIP 包含最新稿件、周报成果、实验记录清单和文献矩阵；运行时即时组装，不写入磁盘。</span>
      </div>
      {error && <ErrorNotice error={error} />}
      {manifest && (
        <div className="notice info" data-testid="delivery-pack-manifest">
          <p>
            包含 {manifest.members.length} 个文件
            {manifest.complete ? "，资料齐全。" : "，部分资料缺失。"}
          </p>
          {manifest.missing.length > 0 && (
            <ul>
              {manifest.missing.map((item) => (
                <li key={item.item}>
                  {MISSING_LABEL[item.item] ?? item.item}：{item.reason}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

function IndexPages({ label, offset, total, onChange }: {
  label: string;
  offset: number;
  total: number;
  onChange: (offset: number) => void;
}) {
  if (offset === 0 && total <= PAGE_SIZE) return null;
  return (
    <nav className="row" aria-label={`${label}分页`}>
      {offset > 0 && <button type="button" onClick={() => onChange(offset - PAGE_SIZE)}>上一页{label}</button>}
      <span className="small muted">第 {1 + offset / PAGE_SIZE} 页</span>
      {offset + PAGE_SIZE < total && (
        <button type="button" onClick={() => onChange(offset + PAGE_SIZE)}>下一页{label}</button>
      )}
    </nav>
  );
}

export function ProjectMaterials({ projectId, canWrite, refresh }: {
  projectId: string;
  canWrite: boolean;
  refresh: number;
}) {
  const [manuscriptOffset, setManuscriptOffset] = useState(0);
  const [deliveryOffset, setDeliveryOffset] = useState(0);
  const [open, setOpen] = useState<string | null>(null);
  const base = `/projects/${projectId}`;
  const url = `${base}/materials?manuscript_offset=${manuscriptOffset}&delivery_offset=${deliveryOffset}`;
  const resource = useResource(() => api<Materials>(url), `${url}:${refresh}`);
  const data = resource.data;

  function refreshIndex() {
    if (manuscriptOffset || deliveryOffset) {
      setManuscriptOffset(0);
      setDeliveryOffset(0);
    } else {
      void resource.reload();
    }
  }

  return (
    <section className="panel project-materials" aria-labelledby="project-materials-heading">
      <div className="row-between">
        <h2 id="project-materials-heading">项目资料</h2>
        <button type="button" disabled={resource.loading} onClick={refreshIndex}>刷新项目资料</button>
      </div>
      <nav className="row project-material-links" aria-label="项目资料入口">
        <a href="#project-information">研究目标与背景</a>
        <a href={`/projects/${projectId}/planning#project-questions`}>
          研究问题与假设{data && `（${data.hypotheses} 条假设）`}
        </a>
        <a href={`/projects/${projectId}/literature#project-papers`}>
          文献{data && `（${data.papers}）`}
        </a>
        <a href={`/projects/${projectId}/experiments#project-experiments`}>
          实验{data && `（${data.experiments}）`}
        </a>
        <a href={`/projects/${projectId}/meetings#project-meetings`}>
          组会{data && `（${data.meetings}）`}
        </a>
        <a href={`/projects/${projectId}/experiments#project-reports`}>项目周报</a>
      </nav>
      <DeliveryPack projectId={projectId} />
      {resource.loading && <Loading />}
      {resource.error && <ErrorNotice error={resource.error} onRetry={resource.reload} />}
      {data && (
        <div className="project-material-columns">
          <section className="stack" aria-label="稿件索引">
            <h3>稿件 · {data.manuscript_count}</h3>
            {!data.manuscripts.length && <p className="muted small">本页暂无稿件。</p>}
            <ul className="list">
              {data.manuscripts.map((item) => (
                <li key={item.question_id} className="list-item">
                  <div className="row-between">
                    <strong className="note-body">{item.title}</strong>
                    <span className="small muted">第 {item.version} 版</span>
                  </div>
                  <span className="note-body small muted">{item.question}</span>
                  <div>
                    <button type="button" aria-expanded={open === item.question_id}
                      onClick={() => setOpen(open === item.question_id ? null : item.question_id)}>
                      {open === item.question_id ? "收起稿件" : "查看稿件"}
                    </button>
                  </div>
                  {open === item.question_id && <Manuscript projectId={projectId} questionId={item.question_id}
                    canWrite={canWrite} onSaved={resource.reload} />}
                </li>
              ))}
            </ul>
            <IndexPages label="稿件" offset={manuscriptOffset} total={data.manuscript_count} onChange={setManuscriptOffset} />
          </section>
          <section className="stack" aria-label="归档成果索引">
            <h3>归档成果 · {data.delivery_count}</h3>
            {!data.deliveries.length && <p className="muted small">本页暂无归档成果。</p>}
            <ul className="list">
              {data.deliveries.map((item) => {
                const params = new URLSearchParams({
                  start: item.start_date, end: item.end_date, timezone: item.timezone, version: String(item.version),
                });
                return (
                  <li key={item.report_id} className="list-item">
                    <a href={`/api/v1${base}/weekly-report/archive/file?${params}`}>
                      下载成果包 · {item.start_date} ～ {item.end_date} · 第 {item.version} 版
                    </a>
                    <span className="small muted">{item.timezone === "Asia/Shanghai" ? "北京时间" : "UTC"}</span>
                  </li>
                );
              })}
            </ul>
            <IndexPages label="归档成果" offset={deliveryOffset} total={data.delivery_count} onChange={setDeliveryOffset} />
          </section>
        </div>
      )}
    </section>
  );
}
