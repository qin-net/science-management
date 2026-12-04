"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";

import { ErrorNotice, formatBytes, formatTime } from "@/components/ui";
import { type ApiFailure, importWebDownload, readWebPage } from "@/lib/api";
import type { BrowserArtifact, BrowserFetch } from "@/lib/types";

const EXCERPT_CHARS = 1200;

const IMPORT_LABELS: Record<string, string> = {
  staged: "待导入",
  imported: "已导入文献库",
  rejected: "已拒绝（不是 PDF）",
};

function DownloadRow({
  projectId,
  fetchId,
  download,
  canWrite,
  importing,
  onImport,
}: {
  projectId: string;
  fetchId: string;
  download: BrowserArtifact;
  canWrite: boolean;
  importing: boolean;
  onImport: () => void;
}) {
  const base = `/api/v1/projects/${projectId}/browser-fetches/${fetchId}`;
  return (
    <li className="list-item" data-testid="browser-download" data-status={download.import_status}>
      <div className="row-between">
        <a href={`${base}/downloads/${download.id}/file`} target="_blank" rel="noopener noreferrer">
          {download.filename ?? "下载文件"}
        </a>
        <span className="small muted">{formatBytes(download.size_bytes)}</span>
      </div>
      <span className="small muted" data-testid="browser-download-status">
        {download.import_status ? IMPORT_LABELS[download.import_status] : ""}
      </span>
      {download.import_status === "imported" && download.paper_id && (
        <Link href={`/projects/${projectId}/papers/${download.paper_id}`}>
          打开已导入文献
        </Link>
      )}
      {download.import_status === "staged" && canWrite && (
        <div>
          <button type="button" disabled={importing} onClick={onImport} data-testid="browser-import">
            {importing ? "导入中…" : "导入文献库并解析"}
          </button>
        </div>
      )}
    </li>
  );
}

export function BrowserWorkerPanel({
  projectId,
  canWrite,
}: {
  projectId: string;
  canWrite: boolean;
}) {
  const [url, setUrl] = useState("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<BrowserFetch | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [importing, setImporting] = useState<string | null>(null);
  const [importError, setImportError] = useState<ApiFailure | null>(null);
  const [expanded, setExpanded] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const target = url.trim();
    if (!target) return;
    setLoading(true);
    setError(null);
    setResult(null);
    setImportError(null);
    setExpanded(false);
    try {
      setResult(await readWebPage(projectId, target));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setLoading(false);
    }
  }

  async function importDownload(download: BrowserArtifact) {
    if (!result) return;
    setImporting(download.id);
    setImportError(null);
    try {
      const imported = await importWebDownload(projectId, result.id, download.id);
      setResult({
        ...result,
        downloads: result.downloads.map((item) =>
          item.id === download.id
            ? { ...item, import_status: "imported", paper_id: imported.paper_id }
            : item,
        ),
      });
    } catch (failure) {
      setImportError(failure as ApiFailure);
    } finally {
      setImporting(null);
    }
  }

  const text = result?.text ?? "";
  const excerpt = expanded ? text : text.slice(0, EXCERPT_CHARS);
  const screenshotUrl = result
    ? `/api/v1/projects/${projectId}/browser-fetches/${result.id}/screenshot`
    : null;

  return (
    <section className="panel" id="project-web-materials" aria-labelledby="browser-worker-heading">
      <div className="row-between">
        <h2 id="browser-worker-heading">网页资料</h2>
        {result && (
          <span className="small muted" data-testid="browser-fetched-at">
            抓取于 {formatTime(result.fetched_at)}（UTC 记录）
          </span>
        )}
      </div>
      <p className="small muted">
        读取你输入的公开 http/https URL。失败只表示本次没有取得内容，不代表没有相关研究。
        下载文件需要显式导入并解析后，才能作为文献使用。
      </p>
      <form className="row" onSubmit={submit}>
        <label style={{ flex: 1 }}>
          <span className="small muted">网页地址</span>
          <input
            type="url"
            value={url}
            onChange={(event) => setUrl(event.target.value)}
            placeholder="https://example.org/page"
            maxLength={2048}
            disabled={!canWrite || loading}
            data-testid="browser-url-input"
            aria-label="网页地址"
          />
        </label>
        <button
          className="primary"
          disabled={!canWrite || loading || url.trim() === ""}
          data-testid="browser-read-button"
        >
          {loading ? "正在读取网页…" : "读取网页"}
        </button>
      </form>
      {!canWrite && (
        <p className="small muted">只读成员或已归档项目不能读取网页。</p>
      )}
      <div aria-live="polite" aria-busy={loading}>
        {loading && <p className="muted">正在读取网页…</p>}
        {error && (
          <div className="stack" data-testid="browser-error">
            <ErrorNotice error={error} />
            <p className="small muted">可以换一个公开页面重试。</p>
          </div>
        )}
        {result && (
          <article className="stack" data-testid="browser-result" data-status={result.status}>
            <div className="row-between">
              <h3 data-testid="browser-title">{result.title || "（无标题）"}</h3>
              <a
                href={result.final_url ?? result.requested_url}
                target="_blank"
                rel="noopener noreferrer"
                data-testid="browser-final-url"
              >
                打开最终页面
              </a>
            </div>
            <span className="small muted mono" data-testid="browser-final-url-text">
              {result.final_url ?? result.requested_url}
            </span>
            {screenshotUrl && result.screenshot && (
              <a href={screenshotUrl} target="_blank" rel="noopener noreferrer">
                <img
                  src={screenshotUrl}
                  alt={`${result.title || "网页"}的截图`}
                  data-testid="browser-screenshot"
                  style={{ maxWidth: "100%", border: "1px solid var(--line)", borderRadius: 8 }}
                />
              </a>
            )}
            {text ? (
              <div className="stack">
                <p className="note-body small" data-testid="browser-text">
                  {excerpt}
                </p>
                {text.length > EXCERPT_CHARS && (
                  <div>
                    <button type="button" onClick={() => setExpanded((value) => !value)}>
                      {expanded ? "收起正文" : "展开正文"}
                    </button>
                  </div>
                )}
                {result.text_truncated && (
                  <span className="small muted">正文过长，服务器已截断到上限。</span>
                )}
              </div>
            ) : (
              <p className="muted small">本次未提取到正文。</p>
            )}
            {result.downloads.length > 0 && (
              <section className="stack" aria-label="网页下载">
                <h4>下载（{result.downloads.length}）</h4>
                <ul className="list">
                  {result.downloads.map((download) => (
                    <DownloadRow
                      key={download.id}
                      projectId={projectId}
                      fetchId={result.id}
                      download={download}
                      canWrite={canWrite}
                      importing={importing === download.id}
                      onImport={() => void importDownload(download)}
                    />
                  ))}
                </ul>
              </section>
            )}
            {importError && <ErrorNotice error={importError} />}
          </article>
        )}
        {!loading && !error && !result && (
          <div className="empty" data-testid="browser-empty">
            还没有读取网页。输入一个公开页面地址开始。
          </div>
        )}
      </div>
    </section>
  );
}
