"use client";

import { type FormEvent, useState } from "react";

import { ErrorNotice, formatTime } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { SearchPlan, SearchPlanResult } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const LANGUAGE_LABELS = { en: "英文", zh: "中文" } as const;

function years(plan: SearchPlan): string {
  if (plan.year_from === null && plan.year_to === null) {
    return "不限";
  }
  return `${plan.year_from ?? "不限"} – ${plan.year_to ?? "不限"}`;
}

/** What the model made of one description. Everything in it came from the model and is shown
 * as text only. */
function PlanView({
  plan,
  dropped,
  busy,
  onSearch,
}: {
  plan: SearchPlan;
  dropped: { keywords: number; fields: number } | null;
  busy: boolean;
  onSearch: (words: string, from: number | null, to: number | null) => Promise<void>;
}) {
  return (
    <div className="stack" data-testid="plan-view" data-plan={plan.id}>
      <span className="small">
        主题：<span data-testid="plan-topic">{plan.topic || "（未解析出）"}</span>
      </span>
      <span className="small">
        领域：<span data-testid="plan-field">{plan.field || "（未解析出）"}</span>
      </span>
      <span className="small">
        年份：<span data-testid="plan-years">{years(plan)}</span>
      </span>
      {plan.keywords.length === 0 ? (
        <span className="muted small" data-testid="plan-no-keywords">
          没有解析出关键词，可以直接用原描述在下方检索。
        </span>
      ) : (
        <ul className="list">
          {plan.keywords.map((keyword) => (
            <li key={keyword.text} className="row small" data-testid="plan-keyword">
              <span className="badge queued">{LANGUAGE_LABELS[keyword.language]}</span>
              <span data-testid="keyword-text">{keyword.text}</span>
              <button
                type="button"
                data-testid="keyword-search"
                disabled={busy}
                onClick={() => void onSearch(keyword.text, plan.year_from, plan.year_to)}
              >
                用它检索
              </button>
            </li>
          ))}
        </ul>
      )}
      {dropped && dropped.keywords + dropped.fields > 0 && (
        <span className="muted small" data-testid="plan-dropped">
          舍弃了 {dropped.keywords} 个不可用的关键词、{dropped.fields} 项不可用的主题/领域/年份。
        </span>
      )}
    </div>
  );
}

/** A plain-language description turned into keywords and years by the model (specs/016). Each
 * keyword runs the ordinary search; the descriptions are kept as the project's search history. */
export function SearchPlans({
  projectId,
  busy,
  onSearch,
}: {
  projectId: string;
  busy: boolean;
  onSearch: (words: string, from: number | null, to: number | null) => Promise<void>;
}) {
  const history = useResource(
    () => api<{ items: SearchPlan[] }>(`/projects/${projectId}/search-plans`),
    projectId,
  );
  const [query, setQuery] = useState("");
  const [planning, setPlanning] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [shown, setShown] = useState<SearchPlan | null>(null);
  const [dropped, setDropped] = useState<{ keywords: number; fields: number } | null>(null);

  async function plan(event: FormEvent) {
    event.preventDefault();
    setPlanning(true);
    setError(null);
    setShown(null);
    try {
      const result = await sendJson<SearchPlanResult>(
        `/projects/${projectId}/search-plans`,
        "POST",
        { query },
      );
      setShown(result.plan);
      setDropped({ keywords: result.dropped_keywords, fields: result.dropped_fields });
      await history.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setPlanning(false);
    }
  }

  async function remove(item: SearchPlan) {
    setError(null);
    try {
      await sendJson(`/projects/${projectId}/search-plans/${item.id}`, "DELETE");
      if (shown?.id === item.id) {
        setShown(null);
      }
      await history.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    }
  }

  const items = history.data?.items ?? [];

  return (
    <details data-testid="search-plans">
      <summary>用一句话描述要找的文献（AI 解析）</summary>
      <div className="stack">
        <p className="muted small" data-testid="plan-privacy">
          描述会发给
          Anthropic，由模型解析出主题、领域、年份和中英文关键词；描述与解析结果保存在本项目的检索记录里，项目成员都能看到。
        </p>
        <form className="stack" onSubmit={(event) => void plan(event)}>
          <textarea
            aria-label="检索描述"
            data-testid="plan-query"
            rows={2}
            maxLength={500}
            required
            disabled={planning}
            value={query}
            placeholder="如：近五年用在手机上的轻量级叶片病害识别"
            onChange={(event) => setQuery(event.target.value)}
          />
          <div className="row">
            <button className="primary" data-testid="plan-submit" disabled={planning}>
              {planning ? "解析中…" : "解析"}
            </button>
          </div>
        </form>
        {error && (
          <div data-testid="plan-error">
            <ErrorNotice error={error} />
          </div>
        )}
        {history.error && (
          <div data-testid="plan-history-error">
            <ErrorNotice error={history.error} />
            <p className="muted small">检索记录加载失败；新解析仍可使用，重新打开面板会再次尝试。</p>
          </div>
        )}
        {history.loading && <p className="muted small">正在加载检索记录…</p>}
        {shown && <PlanView plan={shown} dropped={dropped} busy={busy} onSearch={onSearch} />}
        {items.length > 0 && (
          <div className="stack">
            <strong className="small">检索记录</strong>
            <ul className="list" data-testid="plan-history">
              {items.map((item) => (
                <li key={item.id} className="row small" data-testid="plan-item">
                  <span data-testid="plan-item-query">{item.query}</span>
                  <span className="muted">{formatTime(item.created_at)}</span>
                  <button
                    type="button"
                    data-testid="plan-show"
                    onClick={() => {
                      setShown(item);
                      setDropped(null);
                    }}
                  >
                    查看
                  </button>
                  {item.can_delete && (
                    <button
                      type="button"
                      className="danger"
                      data-testid="plan-delete"
                      onClick={() => void remove(item)}
                    >
                      删除
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </details>
  );
}
