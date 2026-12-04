"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorNotice, formatTime, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import type { LabCorpus, LabReport, LabScore } from "@/lib/types";
import { useResource } from "@/lib/useResource";

const KIND_LABELS = {
  stated_limitation: "作者陈述的局限",
  missing_comparison: "矩阵缺少的比较",
};
const REASON_LABELS: Record<string, string> = {
  no_linked_gap: "未关联到已校验的空白",
  no_parsed_evidence: "没有可用的解析证据",
};
const INPUT_LABELS: Record<string, string> = {
  gap_evidence_papers: "空白证据论文",
  support_papers: "证据论文",
  corpus_papers: "纳入论文",
  parsed_support_papers: "已解析证据论文",
  matrix_cells_filled: "已填矩阵字段",
  matrix_cells_total: "矩阵字段总数",
  limitation_cells: "写了局限的论文",
};

function titleOf(item: { title: string | null; paper_id: string }): string {
  return item.title?.trim() || `未命名文献（${item.paper_id.slice(0, 8)}）`;
}

function paperHref(projectId: string, paperId: string): string {
  return `/projects/${projectId}/papers/${paperId}`;
}

function scoreText(score: LabScore): string {
  if (score.score === null) {
    return "证据不足";
  }
  return `${score.score} / 5`;
}

function ScoreView({ label, score }: { label: string; score: LabScore }) {
  return (
    <div className="stack" data-testid="lab-rubric">
      <p>
        <strong>{label}：{scoreText(score)}</strong>
        {score.reason && <span className="muted"> · {REASON_LABELS[score.reason] ?? score.reason}</span>}
      </p>
      <p className="muted small">{score.rationale}</p>
      <ul className="small muted">
        {Object.entries(score.inputs).map(([key, value]) => (
          <li key={key}>
            {INPUT_LABELS[key] ?? key}：{Number.isFinite(value) ? value : "—"}
          </li>
        ))}
      </ul>
    </div>
  );
}

function markdown(report: LabReport, projectId: string): string {
  const lines = [
    "# Research Opportunity Report",
    "",
    `生成时间：${report.generated_at}（UTC）`,
    `纳入论文：${report.scope.included_papers}；已解析：${report.scope.parsed_paper_count}；矩阵字段：${report.scope.matrix_cell_count}`,
    report.scope.truncated ? "注意：只分析了前 40 篇论文。" : "",
    "",
    "## 研究方向",
  ];
  for (const direction of report.directions) {
    lines.push(`### ${direction.name}`, "", direction.summary, "", "代表论文：");
    for (const paper of direction.representative_papers) {
      lines.push(
        `- [${titleOf(paper)}](/projects/${projectId}/papers/${paper.paper_id})：${paper.reason}`,
      );
    }
    if (direction.evolution.length) {
      lines.push("", "技术演进：");
      for (const item of direction.evolution) {
        lines.push(`- ${item.year} · ${titleOf(item)}：${item.contribution}`);
      }
    }
    lines.push("");
  }
  lines.push("## 空白与开放问题");
  for (const gap of report.gaps) {
    lines.push(`### ${KIND_LABELS[gap.kind]}`, "", gap.description, "", "证据：");
    for (const item of gap.evidence) {
      lines.push(
        `- [${titleOf(item)}](/projects/${projectId}/papers/${item.paper_id})` +
          (item.page_no === null ? "" : `（第 ${item.page_no} 页）`) +
          `：「${item.quote}」`,
      );
    }
  }
  lines.push("", "## 候选研究问题");
  for (const question of report.candidate_questions) {
    lines.push(
      `### ${question.rank}. ${question.question}`,
      "",
      question.rationale,
      "",
      `创新性：${scoreText(question.novelty)}；可行性：${scoreText(question.feasibility)}；` +
        `排序分：${question.rank_score ?? "—"}`,
      `未知项：${question.unknowns.length ? question.unknowns.join("；") : "未记录"}`,
      `验证路径：${question.validation_path}`,
      "",
    );
  }
  lines.push("## 风险", ...report.risks.map((risk) => `- ${risk}`), "");
  lines.push("## 下一步", ...report.next_actions.map((action) => `- ${action}`), "");
  lines.push(
    "## 评分说明",
    report.rubric.novelty_formula,
    report.rubric.feasibility_formula,
    report.rubric.note,
  );
  return lines.filter((line) => line !== "").join("\n");
}

function download(report: LabReport, projectId: string) {
  const blob = new Blob([markdown(report, projectId)], {
    type: "text/markdown;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "research-opportunity-report.md";
  link.click();
  URL.revokeObjectURL(url);
}

function ReportView({ report, projectId }: { report: LabReport; projectId: string }) {
  if (report.status === "insufficient_corpus") {
    return (
      <div className="empty" data-testid="lab-empty">
        <strong>{report.empty?.message ?? "语料不足，无法生成报告。"}</strong>
        <span className="muted small">
          需要 {report.empty?.required_parsed_papers ?? 3} 篇已解析文献，当前{" "}
          {report.empty?.available_parsed_papers ?? 0} 篇。
        </span>
      </div>
    );
  }
  return (
    <div className="stack" data-testid="lab-report">
      <div className="notice info">
        <strong>模型生成，已校验引用，请人工核对</strong>
        <span>
          纳入 {report.scope.included_papers} 篇（已解析 {report.scope.parsed_paper_count} 篇，
          矩阵字段 {report.scope.matrix_cell_count} 个）
          {report.scope.truncated ? "；只分析了前 40 篇" : ""}
          {report.dropped_references > 0
            ? `；已丢弃 ${report.dropped_references} 条无法校验的引用或年份`
            : ""}
        </span>
        <span className="muted small">
          {formatTime(report.generated_at)} · {report.model ?? "模型未知"}
          {report.usage
            ? ` · 输入 ${report.usage.input_tokens ?? "—"} / 输出 ${report.usage.output_tokens ?? "—"} tokens`
            : ""}
        </span>
      </div>

      <section aria-label="研究方向">
        <h3>研究方向</h3>
        {report.directions.map((direction) => (
          <article className="list-item stack" key={direction.name} data-testid="lab-direction">
            <h4>{direction.name}</h4>
            <p>{direction.summary}</p>
            <div>
              <strong className="small">代表论文</strong>
              <ul>
                {direction.representative_papers.map((paper) => (
                  <li key={paper.paper_id}>
                    <Link
                      href={paperHref(projectId, paper.paper_id)}
                      data-testid="lab-representative-paper"
                    >
                      {titleOf(paper)}
                    </Link>
                    {paper.year !== null && <span className="muted small"> · {paper.year}</span>}
                    <span className="muted small">：{paper.reason}</span>
                  </li>
                ))}
              </ul>
            </div>
            {direction.evolution.length > 0 && (
              <div>
                <strong className="small">技术演进（按真实年份）</strong>
                <ol>
                  {direction.evolution.map((item) => (
                    <li key={`${item.paper_id}:${item.year}`}>
                      <span className="muted">{item.year}</span>{" "}
                      <Link href={paperHref(projectId, item.paper_id)}>{titleOf(item)}</Link>
                      ：{item.contribution}
                    </li>
                  ))}
                </ol>
              </div>
            )}
          </article>
        ))}
      </section>

      <section aria-label="空白与开放问题">
        <h3>空白与开放问题</h3>
        {report.gaps.map((gap, index) => (
          <article className="list-item stack" key={`${gap.kind}:${index}`}>
            <span className="badge queued">{KIND_LABELS[gap.kind]}</span>
            <p>{gap.description}</p>
            <ul>
              {gap.evidence.map((item) => (
                <li key={`${item.paper_id}:${item.quote}`}>
                  <Link href={paperHref(projectId, item.paper_id)}>{titleOf(item)}</Link>
                  {item.page_no !== null && (
                    <span className="muted small">（第 {item.page_no} 页）</span>
                  )}
                  <blockquote className="small muted">「{item.quote}」</blockquote>
                </li>
              ))}
            </ul>
          </article>
        ))}
      </section>

      <section aria-label="候选研究问题">
        <h3>候选研究问题（按 Rubric 排名）</h3>
        {report.candidate_questions.map((question) => (
          <article className="list-item stack" key={question.question} data-testid="lab-question">
            <h4>
              #{question.rank} {question.question}
            </h4>
            <p>{question.rationale}</p>
            {question.gap_description && (
              <p className="muted small">关联空白：{question.gap_description}</p>
            )}
            <p className="small">
              排序分：{question.rank_score ?? "—"} · 证据论文：
              {question.evidence.map((paper, index) => (
                <span key={paper.paper_id}>
                  {index > 0 ? " · " : ""}
                  <Link href={paperHref(projectId, paper.paper_id)}>{titleOf(paper)}</Link>
                </span>
              ))}
            </p>
            <ScoreView label="创新性" score={question.novelty} />
            <ScoreView label="可行性" score={question.feasibility} />
            <p className="small">
              未知项：{question.unknowns.length ? question.unknowns.join("；") : "未记录"}
            </p>
            <p className="small">验证路径：{question.validation_path}</p>
          </article>
        ))}
      </section>

      <section aria-label="风险">
        <h3>风险</h3>
        {report.risks.length ? (
          <ul>{report.risks.map((risk) => <li key={risk}>{risk}</li>)}</ul>
        ) : (
          <p className="muted">模型未列出风险，请自行评估。</p>
        )}
      </section>

      <section aria-label="下一步">
        <h3>下一步</h3>
        {report.next_actions.length ? (
          <ul>{report.next_actions.map((action) => <li key={action}>{action}</li>)}</ul>
        ) : (
          <p className="muted">模型未列出下一步。</p>
        )}
      </section>

      <details>
        <summary>评分规则（{report.rubric.version}）</summary>
        <p className="small">创新性：{report.rubric.novelty_formula}</p>
        <p className="small">可行性：{report.rubric.feasibility_formula}</p>
        <p className="small muted">{report.rubric.note}</p>
      </details>

      <button type="button" data-testid="lab-export" onClick={() => download(report, projectId)}>
        导出 Markdown
      </button>
    </div>
  );
}

export function LabOpportunityPanel({
  projectId,
  canWrite,
}: {
  projectId: string;
  canWrite: boolean;
}) {
  const corpus = useResource(
    () => api<LabCorpus>(`/projects/${projectId}/lab/corpus`),
    projectId,
  );
  const [report, setReport] = useState<LabReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiFailure | null>(null);

  async function generate() {
    setBusy(true);
    setError(null);
    try {
      setReport(
        await sendJson<LabReport>(`/projects/${projectId}/lab/opportunity-report`, "POST", {}),
      );
      await corpus.reload();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      className="panel stack"
      id="lab-opportunity"
      aria-label="研究方向与机会报告"
      data-testid="lab-panel"
    >
      <div className="row-between">
        <h2>研究方向与机会报告</h2>
        <button type="button" onClick={() => void corpus.reload()} disabled={corpus.loading}>
          刷新语料
        </button>
      </div>
      <p className="muted small">
        只使用本项目的文献与矩阵。论文引用和引文会按当前解析文本校验；分数是启发式排序，需人工判断。
      </p>

      {corpus.loading && <Loading />}
      {corpus.error && <ErrorNotice error={corpus.error} onRetry={corpus.reload} />}
      {corpus.data && (
        <div className="small muted" data-testid="lab-readiness">
          文献 {corpus.data.paper_count} 篇 · 已解析 {corpus.data.parsed_paper_count} 篇 · 矩阵字段{" "}
          {corpus.data.matrix_cell_count} 个
          {corpus.data.truncated ? " · 只分析前 40 篇" : ""}
        </div>
      )}
      {corpus.data?.unavailable.length ? (
        <details>
          <summary className="small muted">
            {corpus.data.unavailable.length} 篇没有可用解析文本
          </summary>
          <ul className="small muted">
            {corpus.data.unavailable.map((item) => (
              <li key={item.paper_id}>
                {titleOf(item)} · {item.reason === "no_file" ? "没有 PDF" : "尚未解析"}
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      {corpus.data && !corpus.data.ready && (
        <div className="empty" data-testid="lab-empty">
          <strong>{corpus.data.empty?.message ?? "语料不足，无法生成报告。"}</strong>
          <span className="muted small">
            至少需要 {corpus.data.minimum_parsed_papers} 篇已解析文献；当前{" "}
            {corpus.data.parsed_paper_count} 篇。此状态不会调用模型。
          </span>
        </div>
      )}

      {corpus.data?.ready &&
        (canWrite ? (
          <button type="button" data-testid="lab-generate" onClick={() => void generate()} disabled={busy}>
            {busy ? "正在生成…" : report ? "重新生成研究机会报告" : "生成研究机会报告"}
          </button>
        ) : (
          <p className="muted">只读成员可以查看语料状态；生成报告需要项目成员权限。</p>
        ))}

      {error && <ErrorNotice error={error} onRetry={() => void generate()} />}
      {report && <ReportView report={report} projectId={projectId} />}
    </section>
  );
}
