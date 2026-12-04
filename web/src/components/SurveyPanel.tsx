"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";

import { ErrorNotice, formatTime } from "@/components/ui";
import { ApiFailure, sendJson } from "@/lib/api";
import type { Paper, Survey, SurveyEvidence, SurveyResult, SurveySection } from "@/lib/types";

const MAX_PAPERS = 12;

const EMPTY_REASON: Record<string, string> = {
  no_papers: "还没有选择文献。请至少选择一篇已解析的文献。",
  no_parsed_papers: "所选文献都还没有解析文本，暂时不能生成综述。",
  no_text: "所选文献没有解析出可用文本，暂时不能生成综述。",
};

const UNAVAILABLE_REASON: Record<string, string> = {
  no_file: "没有 PDF",
  not_parsed: "尚未解析",
  no_text: "没有解析出文本",
};

function EvidenceQuote({ evidence, projectId }: { evidence: SurveyEvidence; projectId: string }) {
  const query = new URLSearchParams({
    block: evidence.block_id,
    version: evidence.version_id,
    start: String(evidence.range[0]),
    end: String(evidence.range[1]),
  });
  return (
    <li className="list-item" data-testid="survey-evidence">
      <span className="muted small">
        {evidence.paper_title ?? "（标题未知）"} · 第 {evidence.page_no} 页
      </span>
      <blockquote style={{ margin: 0, whiteSpace: "pre-wrap" }}>{evidence.quote}</blockquote>
      <Link
        data-testid="survey-evidence-link"
        href={`/projects/${projectId}/papers/${evidence.paper_id}?${query}`}
      >
        在阅读器中定位
      </Link>
    </li>
  );
}

function Section({
  section,
  label,
  projectId,
}: {
  section: SurveySection;
  label: string;
  projectId: string;
}) {
  return (
    <section className="list-item" data-testid="survey-section" aria-label={label}>
      <h3>{section.heading}</h3>
      <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{section.text}</p>
      <details>
        <summary>有依据（{section.evidence.length} 处原文）</summary>
        <ul className="list">
          {section.evidence.map((evidence) => (
            <EvidenceQuote
              key={JSON.stringify([evidence.block_id, evidence.range])}
              evidence={evidence}
              projectId={projectId}
            />
          ))}
        </ul>
      </details>
    </section>
  );
}

function SurveyView({ survey, projectId }: { survey: Survey; projectId: string }) {
  return (
    <div className="stack" data-testid="survey-result">
      <h3 data-testid="survey-title">{survey.title}</h3>
      <Section section={survey.introduction} label="引言" projectId={projectId} />
      {survey.sections.map((section, index) => (
        <Section
          key={`${index}-${section.heading}`}
          section={section}
          label={`主题章节 ${index + 1}`}
          projectId={projectId}
        />
      ))}
      <Section section={survey.future_directions} label="空白与未来方向" projectId={projectId} />
      <section data-testid="survey-references">
        <h3>参考文献</h3>
        <ol className="list">
          {survey.references.map((reference) => (
            <li key={reference.paper_id} className="list-item" data-testid="survey-reference">
              <Link
                href={`/projects/${projectId}/papers/${reference.paper_id}?version=${reference.version_id}`}
              >
                {reference.paper_title ?? "（标题未知）"}
              </Link>
              <span className="muted small">
                {reference.authors.join("，")}
                {reference.year !== null && ` · ${reference.year}`}
                {reference.doi && ` · DOI ${reference.doi}`}
                {reference.arxiv_id && ` · arXiv ${reference.arxiv_id}`}
              </span>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}

export function SurveyPanel({ projectId, papers }: { projectId: string; papers: Paper[] }) {
  const [selected, setSelected] = useState<string[]>([]);
  const [topic, setTopic] = useState("");
  const [language, setLanguage] = useState<"zh" | "en">("zh");
  const [sections, setSections] = useState(4);
  const [result, setResult] = useState<SurveyResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);
  const readable = papers.filter((paper) => paper.current_version?.current_parse_job_id);

  function toggle(id: string) {
    setResult(null);
    setError(null);
    setSelected((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    );
  }

  async function generate() {
    if (!selected.length || !topic.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const chosen = new Set(selected);
      const body = {
        papers: readable
          .filter((paper) => chosen.has(paper.id))
          .map((paper) => ({
            paper_id: paper.id,
            version_id: paper.current_version?.id,
          })),
        topic: topic.trim(),
        language,
        sections,
      };
      const answer = await sendJson<SurveyResult>(
        `/projects/${projectId}/papers/survey`,
        "POST",
        body,
      );
      setResult(answer);
    } catch (failure) {
      setResult(null);
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void generate();
  }

  const empty = readable.length === 0;
  const noSelection = !empty && selected.length === 0;

  return (
    <section className="panel" aria-labelledby="survey-heading" data-testid="survey-panel">
      <h2 id="survey-heading">自动综述</h2>
      <p className="muted small">
        只选择本项目已解析的文献。服务端从所选版本的解析文本生成结构化综述，并逐条核对引用和原文，
        不采用客户端提交的正文。生成会向配置的模型服务发送所选文献的原文，并计入模型额度。
      </p>
      {empty ? (
        <div className="empty" data-testid="survey-empty">
          还没有已解析的文献，无法生成综述。请先上传 PDF 并等待解析完成。
        </div>
      ) : (
        <form className="stack" onSubmit={submit}>
          <fieldset className="stack" style={{ border: "none", padding: 0, margin: 0 }}>
            <legend className="muted small">
              选择文献（已选 {selected.length} / 最多 {MAX_PAPERS} 篇）
            </legend>
            {readable.map((paper) => (
              <label key={paper.id} className="row" style={{ width: "auto" }}>
                <input
                  type="checkbox"
                  data-testid="survey-paper"
                  style={{ width: "auto" }}
                  checked={selected.includes(paper.id)}
                  disabled={busy || (!selected.includes(paper.id) && selected.length >= MAX_PAPERS)}
                  onChange={() => toggle(paper.id)}
                />
                <span>{paper.title ?? "（标题未知）"}</span>
              </label>
            ))}
          </fieldset>
          <label>
            综述主题或问题
            <textarea
              data-testid="survey-topic"
              value={topic}
              maxLength={500}
              disabled={busy}
              onChange={(event) => {
                setTopic(event.target.value);
                setResult(null);
              }}
            />
          </label>
          <div className="row">
            <label>
              语言
              <select
                value={language}
                disabled={busy}
                onChange={(event) => {
                  setLanguage(event.target.value as "zh" | "en");
                  setResult(null);
                }}
              >
                <option value="zh">中文</option>
                <option value="en">English</option>
              </select>
            </label>
            <label>
              主题章节数
              <select
                value={sections}
                disabled={busy}
                onChange={(event) => {
                  setSections(Number(event.target.value));
                  setResult(null);
                }}
              >
                {[1, 2, 3, 4, 5, 6].map((count) => (
                  <option key={count} value={count}>
                    {count}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="row">
            <button
              className="primary"
              data-testid="survey-submit"
              type="submit"
              disabled={busy || noSelection || !topic.trim()}
            >
              {busy ? "正在生成综述…" : "生成综述"}
            </button>
          </div>
        </form>
      )}
      {noSelection && (
        <div className="empty" data-testid="survey-empty">
          请至少选择一篇已解析的文献。
        </div>
      )}
      {error && (
        <div data-testid="survey-error">
          <ErrorNotice
            error={error}
            onRetry={selected.length > 0 && topic.trim() ? () => void generate() : undefined}
          />
        </div>
      )}
      {busy && <p className="muted" data-testid="survey-loading">正在生成综述，请稍候…</p>}
      {result?.status === "empty" && (
        <div className="empty" data-testid="survey-empty">
          <span>{EMPTY_REASON[result.empty_reason ?? ""] ?? "所选文献暂时不能生成综述。"}</span>
          {result.unavailable.length > 0 && (
            <span className="muted small">
              未使用的文献：
              {result.unavailable
                .map(
                  (item) =>
                    `${item.paper_title ?? "（标题未知）"}（${
                      UNAVAILABLE_REASON[item.reason] ?? item.reason
                    }）`,
                )
                .join("，")}
            </span>
          )}
        </div>
      )}
      {result?.status === "completed" && result.survey && (
        <>
          <div className="row-between small muted">
            <span>生成于 {result.generated_at ? formatTime(result.generated_at) : "未知"}</span>
            <span>模型：{result.model}</span>
          </div>
          <SurveyView survey={result.survey} projectId={projectId} />
          {result.dropped_references > 0 && (
            <span className="muted small" data-testid="survey-dropped-references">
              模型给出了 {result.dropped_references} 个不存在的参考文献编号，已丢弃。
            </span>
          )}
          {result.dropped_citations > 0 && (
            <span className="muted small" data-testid="survey-dropped-citations">
              模型给出了 {result.dropped_citations} 个无法对应所选文献的引用，已移除。
            </span>
          )}
          {result.unavailable.length > 0 && (
            <span className="muted small" data-testid="survey-unavailable">
              未用于综述：
              {result.unavailable
                .map(
                  (item) =>
                    `${item.paper_title ?? "（标题未知）"}（${
                      UNAVAILABLE_REASON[item.reason] ?? item.reason
                    }）`,
                )
                .join("，")}
            </span>
          )}
          {result.usage && (
            <span className="muted small">
              {result.usage.input_tokens !== null && `输入 ${result.usage.input_tokens} token`}
              {result.usage.output_tokens !== null &&
                ` · 输出 ${result.usage.output_tokens} token`}
            </span>
          )}
        </>
      )}
    </section>
  );
}
