"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useRef, useState } from "react";

import { ErrorNotice, Loading } from "@/components/ui";
import { api, ApiFailure, sendJson } from "@/lib/api";
import { useResource } from "@/lib/useResource";

// Monaco touches `window` and web workers, so it is loaded only in the browser. The dynamic
// chunk keeps the editor and its local worker out of the server bundle and the initial page.
const LatexSourceEditor = dynamic(() => import("./LatexSourceEditor"), {
  ssr: false,
  loading: () => <p className="muted small" data-testid="latex-editor-loading">
    正在加载 Monaco 编辑器…
  </p>,
});

type EditorHandle = {
  insertText: (text: string) => void;
  reveal: (line: number, column: number) => void;
};

type Diagnostic = {
  rule: string;
  severity: "error" | "warning";
  line: number;
  column: number;
  message: string;
};
type Summary = { id: string; version_no: number; template_id: string; created_at: string };
type Version = Summary & {
  manuscript_id: string;
  parameters: Record<string, string>;
  source: string;
};
type Listing = {
  manuscript_id: string | null;
  latest: Version | null;
  versions: Summary[];
  has_more: boolean;
};
type Bibliography = {
  key: string;
  title: string;
  authors: string[];
  year: number | null;
  paper_id: string;
  insert_text: string;
};
type Formula = { id: string; label: string; description: string; snippet: string };
type TemplateParameter = { name: string; values: string[]; default: string };
type Template = {
  id: string;
  label: string;
  description: string;
  document_class: string;
  parameters: TemplateParameter[];
};
type Completions = {
  bibliography: Bibliography[];
  bibliography_truncated: boolean;
  formulas: Formula[];
  templates: Template[];
};
type LintResult = {
  diagnostics: Diagnostic[];
  total: number;
  truncated: boolean;
};
type CompileResult = {
  status: "compiler_unavailable";
  available: false;
  configured: boolean;
  reason: string;
  diagnostics: Diagnostic[];
  total: number;
  truncated: boolean;
};
type Preview = {
  template_id: string;
  label: string;
  parameters: Record<string, string>;
  preamble: string;
};
type SwitchResult = {
  from_template: string;
  to_template: string;
  parameters: Record<string, string>;
  preamble: string;
  notes: string[];
};
const MAX_SOURCE = 200_000;
const LIMIT = 10;
const EMPTY_DIAGNOSTICS: Diagnostic[] = [];

const PARAMETER_LABEL: Record<string, string> = {
  fontsize: "字号",
  paper: "纸张",
  mode: "模式",
};

function Diagnostics({ items, truncated, onReveal }: {
  items: Diagnostic[];
  truncated: boolean;
  onReveal?: (item: Diagnostic) => void;
}) {
  if (!items.length) {
    return <p className="muted small" data-testid="latex-diagnostics-empty">未发现问题。</p>;
  }
  return <div>
    <ul aria-label="LaTeX 检查问题" data-testid="latex-diagnostics">
      {items.map((item, index) => {
        const body = <>
          <strong>{item.severity === "error" ? "错误" : "警告"}</strong>
          {" · "}第 {item.line} 行第 {item.column} 列 · {item.message}
        </>;
        return <li
          key={`${item.rule}:${item.line}:${item.column}:${index}`}
          data-testid="latex-diagnostic"
          data-rule={item.rule}
          data-severity={item.severity}
          data-line={item.line}
          title={onReveal ? "点击在编辑器中定位" : undefined}
          role={onReveal ? "button" : undefined}
          tabIndex={onReveal ? 0 : undefined}
          style={onReveal ? { cursor: "pointer" } : undefined}
          onClick={onReveal ? () => onReveal(item) : undefined}
          onKeyDown={onReveal ? (event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              onReveal(item);
            }
          } : undefined}
        >
          {body}
        </li>;
      })}
    </ul>
    {truncated && <p className="muted small">只显示前 {items.length} 条问题。</p>}
  </div>;
}

function History({ base, number }: { base: string; number: number }) {
  const item = useResource(
    () => api<Version>(`${base}/versions/${number}`),
    `${base}:history:${number}`,
  );
  return <section className="stack" aria-label={`LaTeX 第 ${number} 版历史内容`}>
    {item.loading && <Loading />}
    {item.error && <ErrorNotice error={item.error} onRetry={item.reload} />}
    {item.data && <>
      <p className="muted small">
        第 {item.data.version_no} 版 · 模板 {item.data.template_id} ·
        保存于 {new Date(item.data.created_at).toLocaleString("zh-CN", { hour12: false })}
      </p>
      <pre data-testid="latex-history-source"
        style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: 320, overflow: "auto" }}>
        {item.data.source}
      </pre>
    </>}
  </section>;
}

export function ManuscriptLatex({ projectId, questionId, canWrite, hasDraft, onSaved }: {
  projectId: string;
  questionId: string;
  canWrite: boolean;
  hasDraft: boolean;
  onSaved?: () => Promise<void>;
}) {
  const base = `/projects/${projectId}/research-questions/${questionId}/manuscript/latex`;
  const [offset, setOffset] = useState(0);
  const listing = useResource(() => api<Listing>(`${base}?offset=${offset}`), `${base}:${offset}`);
  const completions = useResource(
    () => api<Completions>(`${base}/completions`),
    `${base}:completions`,
  );

  const [source, setSource] = useState("");
  const [templateId, setTemplateId] = useState("article-en");
  const [parameters, setParameters] = useState<Record<string, string>>({});
  const [history, setHistory] = useState<number | "">("");
  const [targetTemplate, setTargetTemplate] = useState("article-zh");
  const [switched, setSwitched] = useState<SwitchResult | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [lint, setLint] = useState<LintResult | null>(null);
  const [compiled, setCompiled] = useState<CompileResult | null>(null);
  const [busy, setBusy] = useState<"save" | "lint" | "compile" | "preview" | "switch" | null>(null);
  const [error, setError] = useState<ApiFailure | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // Monaco owns the visible editing surface. The visually hidden textarea mirrors its value
  // for the legacy e2e contract and as a plain-text fallback while the editor chunk loads.
  const sourceMirrorRef = useRef<HTMLTextAreaElement | null>(null);
  const editorApi = useRef<EditorHandle | null>(null);
  const loadedLatest = useRef<string | null>(null);
  const handleEditorReady = useCallback((handle: EditorHandle | null) => {
    editorApi.current = handle;
  }, []);

  useEffect(() => {
    const latest = listing.data?.latest;
    if (!latest || loadedLatest.current === latest.id) {
      return;
    }
    loadedLatest.current = latest.id;
    setSource(latest.source);
    setTemplateId(latest.template_id);
    setParameters(latest.parameters ?? {});
  }, [listing.data]);

  const templates = completions.data?.templates ?? [];
  const current = templates.find((item) => item.id === templateId);
  const target = templates.find((item) => item.id === targetTemplate);

  useEffect(() => {
    if (!templates.length) return;
    const alternatives = templates.filter((item) => item.id !== templateId);
    if (!alternatives.some((item) => item.id === targetTemplate)) {
      setTargetTemplate(alternatives[0]?.id ?? "");
    }
  }, [templates, templateId, targetTemplate]);

  function handleSourceChange(next: string) {
    // Keep the backend's 200,000-character contract even though Monaco has no maxLength.
    setSource(next.length > MAX_SOURCE ? next.slice(0, MAX_SOURCE) : next);
    setNotice(null);
    setPreview(null);
    setLint(null);
    setCompiled(null);
  }

  function insert(text: string) {
    const api = editorApi.current;
    if (api) {
      // Real insertion at the Monaco cursor; the editor emits the change back to this panel.
      api.insertText(text);
      setNotice(null);
      return;
    }
    // The editor chunk has not mounted yet (or failed to load); keep the palette usable.
    const element = sourceMirrorRef.current;
    const start = element?.selectionStart ?? source.length;
    const end = element?.selectionEnd ?? source.length;
    handleSourceChange(source.slice(0, start) + text + source.slice(end));
    window.requestAnimationFrame(() => {
      element?.focus();
      const position = start + text.length;
      element?.setSelectionRange(position, position);
    });
  }

  function revealDiagnostic(item: Diagnostic) {
    editorApi.current?.reveal(item.line, item.column);
  }

  function chooseTemplate(id: string) {
    const template = templates.find((item) => item.id === id);
    setTemplateId(id);
    setParameters(template
      ? Object.fromEntries(template.parameters.map((item) => [item.name, item.default]))
      : {});
    setPreview(null);
  }

  function applyParameters(values: Record<string, string>) {
    setParameters((old) => ({ ...old, ...values }));
  }

  async function save() {
    setBusy("save");
    setError(null);
    setNotice(null);
    try {
      const saved = await sendJson<Version>(`${base}`, "PUT", {
        source,
        template_id: templateId,
        parameters,
        expected_version: listing.data?.latest?.version_no ?? 0,
      });
      // The new version is what the editor already shows; do not let the listing reload
      // overwrite a further edit typed before the reload finishes.
      loadedLatest.current = saved.id;
      setSource(saved.source);
      setTemplateId(saved.template_id);
      setParameters(saved.parameters ?? {});
      setHistory("");
      setLint(null);
      setCompiled(null);
      await listing.reload();
      setNotice("已保存为新的 LaTeX 版本；旧版本保持不变。");
      await onSaved?.();
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(null);
    }
  }

  async function runLint() {
    setBusy("lint");
    setError(null);
    try {
      setLint(await sendJson<LintResult>(`${base}/lint`, "POST", {
        source,
        template_id: templateId,
        parameters,
      }));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(null);
    }
  }

  async function compile() {
    setBusy("compile");
    setError(null);
    try {
      setCompiled(await sendJson<CompileResult>(`${base}/compile`, "POST", {
        source,
        template_id: templateId,
        parameters,
      }));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(null);
    }
  }

  async function previewPreamble() {
    setBusy("preview");
    setError(null);
    try {
      setPreview(await sendJson<Preview>(`${base}/templates/preview`, "POST", {
        template_id: templateId,
        parameters,
      }));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(null);
    }
  }

  async function previewSwitch() {
    setBusy("switch");
    setError(null);
    setSwitched(null);
    try {
      setSwitched(await sendJson<SwitchResult>(`${base}/templates/switch`, "POST", {
        from_template: templateId,
        template_id: targetTemplate,
        parameters,
      }));
    } catch (failure) {
      setError(failure as ApiFailure);
    } finally {
      setBusy(null);
    }
  }

  function applySwitch() {
    if (!switched) return;
    setTemplateId(switched.to_template);
    setParameters(switched.parameters);
    setPreview({ template_id: switched.to_template, label: switched.to_template,
      parameters: switched.parameters, preamble: switched.preamble });
    setSwitched(null);
    setNotice("模板参数已应用；保存新版本后才会成为正式稿。源文件内容不变。");
  }

  return <section className="stack" aria-label="LaTeX 写作区" data-testid="manuscript-latex">
    <div className="row">
      <h5>LaTeX 源码与 PDF 预览</h5>
      <span className="muted small">
        保存会新建版本，不覆盖旧版本。检查是离线、确定性的；未配置沙箱编译器时不会生成 PDF。
      </span>
    </div>
    {listing.loading && <Loading />}
    {listing.error && <ErrorNotice error={listing.error} onRetry={listing.reload} />}
    {listing.data && !hasDraft && <p className="muted" data-testid="latex-needs-draft">
      请先保存一次稿件草稿，LaTeX 版本归属于该稿件。
    </p>}
    {listing.data && hasDraft && <>
      {!listing.data.latest && <p className="muted" data-testid="latex-empty">
        还没有保存的 LaTeX 版本；在上方编辑源文件后可保存第 1 版。
      </p>}
      {listing.data.latest && <div className="row">
        <label>查看 LaTeX 历史版本
          <select value={history} onChange={(event) =>
            setHistory(event.target.value === "" ? "" : Number(event.target.value))}>
            <option value="">当前编辑内容</option>
            {listing.data.versions.map((item) => <option key={item.version_no} value={item.version_no}>
              第 {item.version_no} 版 · {item.template_id}
            </option>)}
          </select>
        </label>
        {history !== "" && <button type="button" onClick={() => setHistory("")}>返回当前编辑</button>}
      </div>}
      {history !== "" ? <History base={base} number={history} /> : <div className="stack">
        <span id="latex-source-label">
          <strong>LaTeX 源文件</strong>
          <span className="muted small">（Monaco 编辑器，带 LaTeX 语法高亮与内联检查标记）</span>
        </span>
        <div style={{ position: "relative" }}>
          {/* Value mirror for the existing e2e contract and a plain-text fallback before the
              client-only Monaco chunk mounts. It is never the visible editor. */}
          <textarea
            ref={sourceMirrorRef}
            aria-hidden="true"
            tabIndex={-1}
            data-testid="latex-source"
            maxLength={MAX_SOURCE}
            value={source}
            onChange={(event) => handleSourceChange(event.target.value)}
            style={{
              position: "absolute",
              left: 0,
              top: 0,
              width: 1,
              height: 1,
              padding: 0,
              margin: 0,
              border: 0,
              opacity: 0,
              overflow: "hidden",
              resize: "none",
              pointerEvents: "none",
            }}
          />
          <div
            data-testid="latex-monaco-editor"
            aria-labelledby="latex-source-label"
            style={{ border: "1px solid var(--line)", borderRadius: "var(--radius-sm)", overflow: "hidden" }}
          >
            <LatexSourceEditor
              value={source}
              onChange={handleSourceChange}
              diagnostics={lint?.diagnostics ?? EMPTY_DIAGNOSTICS}
              onReady={handleEditorReady}
            />
          </div>
        </div>
        <p className="muted small">字符数 {source.length} / {MAX_SOURCE}</p>

        <fieldset className="stack" data-testid="latex-template-panel">
          <legend>模板与前导</legend>
          {completions.loading && <Loading />}
          {completions.error && <ErrorNotice error={completions.error} onRetry={completions.reload} />}
          {completions.data && <>
            <div className="row">
              <label>当前模板
                <select value={templateId} onChange={(event) => chooseTemplate(event.target.value)}>
                  {templates.map((item) => <option value={item.id} key={item.id}>{item.label}</option>)}
                </select>
              </label>
              {current?.parameters.map((item) => <label key={item.name}>
                {PARAMETER_LABEL[item.name] ?? item.name}
                <select value={parameters[item.name] ?? item.default}
                  onChange={(event) => applyParameters({ [item.name]: event.target.value })}>
                  {item.values.map((value) => <option value={value} key={value}>{value}</option>)}
                </select>
              </label>)}
              <button type="button" disabled={busy !== null} onClick={() => void previewPreamble()}>
                {busy === "preview" ? "正在生成前导" : "预览当前模板前导"}
              </button>
            </div>
            <div className="row">
              <label>切换到模板
                <select value={targetTemplate} onChange={(event) => {
                  setTargetTemplate(event.target.value);
                  setSwitched(null);
                }}>
                  {templates.filter((item) => item.id !== templateId).map((item) =>
                    <option value={item.id} key={item.id}>{item.label}</option>)}
                </select>
              </label>
              <button type="button" disabled={busy !== null || !target || target.id === templateId}
                onClick={() => void previewSwitch()}>
                {busy === "switch" ? "正在映射参数" : "预览模板切换"}
              </button>
            </div>
            {switched && <div className="stack" data-testid="latex-switch-preview">
              <p className="muted small">
                {switched.from_template} → {switched.to_template} · 映射后参数：
                {Object.entries(switched.parameters).map(([name, value]) =>
                  `${PARAMETER_LABEL[name] ?? name}=${value}`).join("，") || "无"}
              </p>
              {switched.notes.length > 0 && <ul>
                {switched.notes.map((note, index) => <li key={index}>{note}</li>)}
              </ul>}
              <pre data-testid="latex-switch-preamble"
                style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                {switched.preamble}
              </pre>
              <button type="button" onClick={applySwitch}>应用目标模板参数</button>
            </div>}
            {preview && <div className="stack" data-testid="latex-preamble-preview">
              <p className="muted small">{preview.label} · 参数映射结果</p>
              <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{preview.preamble}</pre>
            </div>}
          </>}
        </fieldset>

        <div className="row">
          <button type="button" disabled={busy !== null || !source.trim() || !canWrite}
            onClick={() => void save()}>
            {busy === "save" ? "正在保存" : "保存 LaTeX 新版本"}
          </button>
          <button type="button" disabled={busy !== null || !source.trim()}
            onClick={() => void runLint()}>
            {busy === "lint" ? "正在检查" : "检查 LaTeX"}
          </button>
          <button type="button" disabled={busy !== null || !source.trim()}
            onClick={() => void compile()}>
            {busy === "compile" ? "正在请求编译" : "编译预览"}
          </button>
          {!canWrite && <span className="muted small">只读成员可以查看和检查，不能保存。</span>}
        </div>
        {error && <ErrorNotice error={error} />}
        {notice && <p className="muted" role="status">{notice}</p>}

        {lint && <section className="stack" aria-label="LaTeX 检查结果">
          <strong>检查结果 · {lint.total} 条</strong>
          <Diagnostics items={lint.diagnostics} truncated={lint.truncated}
            onReveal={revealDiagnostic} />
        </section>}
        {compiled && <section className="stack" aria-label="LaTeX 编译状态"
          data-testid="latex-compile-state">
          <strong>编译状态</strong>
          <p role="status">
            {compiled.status === "compiler_unavailable" ? "编译器不可用" : compiled.status}
            {compiled.configured ? "（服务器已记录沙箱编译器名称）" : "（未配置沙箱编译器）"}
          </p>
          <p className="muted small">{compiled.reason}</p>
          <Diagnostics items={compiled.diagnostics} truncated={compiled.truncated}
            onReveal={revealDiagnostic} />
        </section>}

        <fieldset className="stack" data-testid="latex-completion-palette">
          <legend>补全</legend>
          <div>
            <strong>BibTeX 引用键</strong>
            <span className="muted small">（来自本项目已保存文献的引用键，点击插入）</span>
            {completions.loading && <Loading />}
            {completions.error && <ErrorNotice error={completions.error} onRetry={completions.reload} />}
            {completions.data && (completions.data.bibliography.length
              ? <div className="row" role="group" aria-label="BibTeX 引用键补全">
                {completions.data.bibliography.map((item) => <button key={item.paper_id}
                  type="button" title={`${item.title}${item.year ? ` · ${item.year}` : ""}`}
                  data-testid="latex-bibtex-completion"
                  onClick={() => insert(item.insert_text)}>
                  <code>{item.key}</code>
                </button>)}
              </div>
              : <p className="muted small" data-testid="latex-bibtex-empty">
                项目还没有带引用键的文献；先导入文献并设置引用键。
              </p>)}
            {completions.data?.bibliography_truncated && <p className="muted small">
              只显示前 {completions.data.bibliography.length} 个引用键。
            </p>}
          </div>
          <div>
            <strong>公式片段</strong>
            <span className="muted small">（固定、已测试的片段，点击插入）</span>
            <div className="row" role="group" aria-label="公式片段补全">
              {completions.data?.formulas.map((item) => <button key={item.id} type="button"
                title={item.description}
                data-testid="latex-formula-completion"
                onClick={() => insert(item.snippet)}>
                {item.label}
              </button>)}
            </div>
          </div>
        </fieldset>
      </div>}
      <div className="row">
        <button type="button" onClick={() => void listing.reload()}>刷新 LaTeX 版本</button>
        {offset > 0 && <button type="button" onClick={() => setOffset(offset - LIMIT)}>上一批 LaTeX 版本</button>}
        {listing.data.has_more && <button type="button" onClick={() => setOffset(offset + LIMIT)}>下一批 LaTeX 版本</button>}
      </div>
    </>}
  </section>;
}
