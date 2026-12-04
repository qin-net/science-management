"use client";

import { useState } from "react";

import { ErrorNotice } from "@/components/ui";
import { type ApiFailure, sendJson } from "@/lib/api";

type RelatedItem = {
  openalex_id: string;
  title: string | null;
  authors: string[];
  year: number | null;
  venue: string | null;
  doi: string | null;
  cited_by_count: number | null;
  url: string;
  buckets: string[];
  reasons: string[];
};

type RelatedBucket = {
  key: string;
  label: string;
  status: string;
  count: number;
  total: number | null;
  fetched: number;
  considered: number;
  truncated: boolean;
  message: string | null;
  items: RelatedItem[];
};

type RelatedResearch = {
  source: string;
  status: string;
  message: string | null;
  limit: number;
  root: { id: string; title: string | null; doi: string | null; url: string } | null;
  items: RelatedItem[];
  buckets: RelatedBucket[];
};

function doiHref(doi: string): string {
  return `https://doi.org/${doi}`;
}

function RelatedEntry({ item }: { item: RelatedItem }) {
  return (
    <li
      className="list-item"
      data-testid="related-item"
      data-openalex-id={item.openalex_id}
      data-buckets={item.buckets.join(",")}
    >
      <a
        data-testid="related-item-link"
        href={item.doi ? doiHref(item.doi) : item.url}
        target="_blank"
        rel="noopener noreferrer"
      >
        {item.title ?? item.openalex_id}
      </a>
      <span className="muted small">
        {item.authors.length > 0 ? item.authors.join("，") : "作者未知"}
        {" · "}
        {item.year ?? "年份未知"}
        {" · "}
        {item.venue ?? "期刊/会议未知"}
      </span>
      <span className="muted small" data-testid="related-reasons">
        {item.reasons.join(" · ")}
      </span>
      <span className="muted small">
        <a href={item.url} target="_blank" rel="noopener noreferrer">OpenAlex</a>
        {item.doi && (
          <>
            {" · "}
            <a href={doiHref(item.doi)} target="_blank" rel="noopener noreferrer">
              DOI {item.doi}
            </a>
          </>
        )}
      </span>
    </li>
  );
}

function RelatedGroup({ bucket, limit }: { bucket: RelatedBucket; limit: number }) {
  return (
    <section
      className="stack"
      aria-label={bucket.label}
      data-testid={`related-bucket-${bucket.key}`}
      data-count={bucket.count}
    >
      <h3>{bucket.label}</h3>
      <p className="muted small">
        返回 {bucket.count} 条
        {bucket.total !== null && ` / OpenAlex ${bucket.total} 条`}
        {bucket.truncated && ` · 本次查看窗口最多 ${limit} 条`}
      </p>
      {bucket.status !== "ok" && bucket.status !== "empty" && (
        <p className="muted small" role="status">
          {bucket.message ?? "OpenAlex 暂未返回该组的完整数据。"}
        </p>
      )}
      {bucket.status === "empty" && (
        <p className="muted small" role="status">
          {bucket.message ?? "OpenAlex 未返回该组所需的公开标识。"}
        </p>
      )}
      {bucket.status === "ok" && bucket.count === 0 && (
        <p className="muted small">OpenAlex 在本次查询中未返回该组候选。</p>
      )}
      {bucket.items.length > 0 && (
        <ul className="list">
          {bucket.items.map((item, index) => (
            <RelatedEntry key={`${bucket.key}-${item.openalex_id}-${index}`} item={item} />
          ))}
        </ul>
      )}
    </section>
  );
}

export function RelatedResearchPanel({ base, hasPublicId }: {
  base: string;
  hasPublicId: boolean;
}) {
  const [data, setData] = useState<RelatedResearch | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function load() {
    setBusy(true);
    setError(null);
    setData(null);
    try {
      setData(await sendJson<RelatedResearch>(`${base}/related-research`, "GET"));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel stack" aria-label="相关研究" data-testid="related-research">
      <h2>相关研究</h2>
      {hasPublicId ? (
        <div className="row">
          <button
            type="button"
            data-testid="related-research-load"
            onClick={() => void load()}
            disabled={busy}
          >
            {busy ? "正在查找相关研究…" : "查找相关研究"}
          </button>
          <span className="muted small">
            按 OpenAlex 作者、主题和参考文献推荐；使用公开 DOI 或 OpenAlex ID。
          </span>
        </div>
      ) : (
        <p className="muted small" data-testid="related-research-hint">
          填写公开 DOI 或 OpenAlex ID 后可查找相关研究。
        </p>
      )}
      {error && <ErrorNotice error={error} />}
      {data && !data.root && (
        <p className="muted" role="status" data-testid="related-research-status">
          {data.message ?? "OpenAlex 未返回可核对的中心文献。"}
        </p>
      )}
      {data?.root && (
        <>
          <p className="muted small">
            本次查询基于 OpenAlex 公开元数据。
            {" "}
            <a href={data.root.url} target="_blank" rel="noopener noreferrer">
              查看中心文献
            </a>
          </p>
          {data.items.length === 0 && (
            <p className="muted" role="status">
              OpenAlex 未返回可展示的相关研究。
            </p>
          )}
          {data.buckets.map((bucket) => (
            <RelatedGroup key={bucket.key} bucket={bucket} limit={data.limit} />
          ))}
        </>
      )}
    </section>
  );
}
