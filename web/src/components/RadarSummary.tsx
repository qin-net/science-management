"use client";

import Link from "next/link";
import { ErrorNotice, Loading, formatTime } from "@/components/ui";
import { api } from "@/lib/api";
import { useResource } from "@/lib/useResource";

const SOURCE_LABELS: Record<string, string> = {
  arxiv: "arXiv", crossref: "Crossref", openalex: "OpenAlex", pubmed: "PubMed",
  dblp: "DBLP", semantic_scholar: "Semantic Scholar", ieee: "IEEE Xplore",
  acm: "ACM Digital Library",
  github: "GitHub 代码", zenodo: "Zenodo 数据集", conference: "会议论文",
};
type Summary = {
  id: string; project_id: string; project_name: string; created_at: string; complete: boolean;
  scope: { query: string; sources: string[]; year_from: number | null; year_to: number | null; limit: number };
  sources: Record<string, { status: string; cached: boolean }>;
  changes: { added: number; removed: number } | null;
  schedule?: { at: string } | null;
};

export function RadarSummary({ workspaceId }: { workspaceId: string }) {
  const endpoint = `/workspaces/${workspaceId}/radar`;
  const data = useResource(() => api<Summary[]>(endpoint), endpoint);
  return <section className="panel stack" aria-label="学术热点雷达">
    <h2>学术热点雷达</h2>
    {data.loading && <Loading />}
    {data.error && <ErrorNotice error={data.error} onRetry={data.reload} />}
    {data.data?.length === 0 && <p>工作区还没有文献快照。可在项目页手动采样或启用每日采样。</p>}
    {!!data.data?.length && <ul className="list">{data.data.map((item) => <li key={item.id} className="list-item">
      <Link href={`/projects/${item.project_id}/literature#literature-radar`}>{item.project_name} ·「{item.scope.query}」</Link>
      <div className="muted small">{formatTime(item.created_at)} · 年份 {item.scope.year_from ?? "不限"} 至 {item.scope.year_to ?? "不限"} · 每源最多 {item.scope.limit} 条
        {item.schedule && " · 定时采样"}
      </div>
      <div>{item.scope.sources.map((source) => {
        const value = item.sources[source];
        return `${SOURCE_LABELS[source] ?? source}：${value?.status === "ok" ? "成功" : "未成功"}${value?.cached ? "（缓存）" : ""}`;
      }).join(" · ")}</div>
      <div>{!item.complete ? "来源不完整，未比较" : item.changes ? `窗口新增 ${item.changes.added} · 移出 ${item.changes.removed}` : "此范围的基线，暂无差异"}</div>
    </li>)}</ul>}
  </section>;
}
