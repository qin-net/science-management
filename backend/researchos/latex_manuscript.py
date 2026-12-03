"""Deterministic LaTeX linting, completion catalogs and template rendering (WRITE-03/04).

Nothing here invokes TeX, a shell or a network service. Source text is scanned as inert
characters, so the same input always produces the same diagnostics. Compilation is a separate
adapter seam in the API layer; this module only describes the catalogs and the offline checks.

The lint rules are intentionally small and explainable:

* balanced ``{}`` with the line and column of each unmatched brace,
* balanced ``\\begin{...}`` / ``\\end{...}`` pairs,
* a fixed allow-list of known commands (plus commands defined in the same source),
* exactly one ``\\begin{document}``.
* ``\\ref``-family keys against ``\\label`` keys in the same source,
* ``\\cite``-family keys against the project's persisted BibTeX keys.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from typing import Any, Literal

Severity = Literal["error", "warning"]

MAX_SOURCE_CHARS = 200_000
MAX_DIAGNOSTICS = 300
MAX_TEMPLATE_PARAMETERS = 8
MAX_PARAM_VALUE_CHARS = 40
MAX_FORMULA_SNIPPETS = 24
MAX_FORMULA_SNIPPET_CHARS = 300
MAX_BIBLIOGRAPHY_COMPLETIONS = 200
MAX_COMPLETION_QUERY_CHARS = 80

# Commands that the fixed templates and ordinary research papers use. A command that is not
# listed is reported as a warning; users can define their own with \newcommand or \def.
ALLOWED_COMMANDS = frozenset(
    """
    begin end documentclass usepackage RequirePackage
    title author date thanks maketitle affiliation affil
    IEEEauthorblockN IEEEauthorblockA IEEEoverridecommandlockouts and
    section subsection subsubsection paragraph subparagraph appendix
    label ref eqref autoref pageref cref Cref nameref
    cite citep citet citealp citeauthor nocite parencite textcite autocite footcite
    bibliography bibliographystyle addbibresource printbibliography
    item itemize enumerate description
    textbf textit emph underline texttt textsc textrm textsf textnormal footnote
    url href includegraphics caption centering hline toprule midrule bottomrule
    multicolumn multirow cmidrule addlinespace arraybackslash
    frac dfrac tfrac sqrt sum prod int iint lim log ln exp sin cos tan min max
    mathbb mathcal mathrm mathbf mathit mathsf mathtt operatorname
    left right big Big bigg Bigg middle
    text quad qquad ldots dots cdots vdots ddots
    alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu
    nu xi pi rho sigma tau upsilon phi varphi chi psi omega
    Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega
    times cdot pm mp leq geq neq le ge ne lt gt approx sim simeq equiv propto infty partial nabla
    forall exists neg land lor to gets mapsto rightarrow leftarrow Rightarrow Leftarrow
    leftrightarrow implies impliedby iff in notin subset supset subseteq supseteq cup cap
    setminus emptyset varnothing mod bmod pmod
    langle rangle lvert rvert lVert rVert mid colon ast star circ bullet oplus otimes
    overline hat bar vec dot ddot tilde widehat widetilde
    newline linebreak pagebreak newpage clearpage noindent par
    smallskip medskip bigskip vspace hspace setlength
    renewcommand newcommand providecommand def let DeclareMathOperator
    textwidth linewidth columnwidth
    setmainfont setCJKmainfont setCJKsansfont setCJKmonofont tracinglostchars
    sisetup SI num ang si unit
    abstract keywords tableofcontents
    """.split()
)

# Fixed catalogs. They are deliberately small: every entry is part of the tested slice.
FORMULAS: tuple[dict[str, str], ...] = (
    {
        "id": "fraction",
        "label": "分数",
        "description": "行内分数，替换分子和分母即可。",
        "snippet": r"\frac{a}{b}",
    },
    {
        "id": "square-root",
        "label": "平方根",
        "description": "行内根式。",
        "snippet": r"\sqrt{x}",
    },
    {
        "id": "sum",
        "label": "求和",
        "description": "带上下限的求和。",
        "snippet": r"\sum_{i=1}^{n} x_i",
    },
    {
        "id": "integral",
        "label": "积分",
        "description": "带上下限的定积分。",
        "snippet": r"\int_{a}^{b} f(x)\,dx",
    },
    {
        "id": "equation",
        "label": "编号公式",
        "description": "单行 equation 环境。",
        "snippet": "\\begin{equation}\n  E = mc^2\n\\end{equation}",
    },
    {
        "id": "align",
        "label": "多行对齐",
        "description": "align 环境，用 & 对齐等号。",
        "snippet": "\\begin{align}\n  a &= b + c \\\\\n  d &= e\n\\end{align}",
    },
    {
        "id": "cases",
        "label": "分段函数",
        "description": "cases 环境。",
        "snippet": "\\begin{cases}\n  x, & x \\ge 0 \\\\\n  -x, & x < 0\n\\end{cases}",
    },
    {
        "id": "matrix",
        "label": "矩阵",
        "description": "带圆括号的矩阵。",
        "snippet": "\\begin{pmatrix}\n  a & b \\\\\n  c & d\n\\end{pmatrix}",
    },
    {
        "id": "expectation",
        "label": "期望",
        "description": "随机变量的期望。",
        "snippet": r"\mathbb{E}[X]",
    },
    {
        "id": "bayes",
        "label": "贝叶斯公式",
        "description": "条件概率形式。",
        "snippet": r"P(A \mid B) = \frac{P(B \mid A)P(A)}{P(B)}",
    },
    {
        "id": "greek-alpha",
        "label": "希腊字母",
        "description": "常用小写希腊字母。",
        "snippet": r"\alpha, \beta, \gamma, \theta",
    },
    {
        "id": "vector",
        "label": "向量",
        "description": "带箭头的向量。",
        "snippet": r"\vec{x}",
    },
)

# Parameter mapping is explicit: a target key of None means the source parameter has no
# equivalent and the target template's default is used instead. No parameter is guessed.
SWITCH_MAP: dict[tuple[str, str], dict[str, str | None]] = {
    ("article-en", "article-zh"): {"paper": "paper", "fontsize": "fontsize"},
    ("article-zh", "article-en"): {"paper": "paper", "fontsize": "fontsize"},
    ("article-en", "ieee-conference"): {"paper": "paper", "fontsize": None},
    ("article-zh", "ieee-conference"): {"paper": "paper", "fontsize": None},
    ("ieee-conference", "article-en"): {"paper": "paper", "mode": None},
    ("ieee-conference", "article-zh"): {"paper": "paper", "mode": None},
}


class LatexTemplateError(ValueError):
    """A template or parameter the fixed catalog cannot map."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class LatexTemplate:
    id: str
    label: str
    description: str
    document_class: str
    options: dict[str, tuple[str, ...]]
    packages: tuple[str, ...]

    @property
    def defaults(self) -> dict[str, str]:
        return {name: values[0] for name, values in self.options.items()}

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "description": self.description,
            "document_class": self.document_class,
            "parameters": [
                {"name": name, "values": list(values), "default": values[0]}
                for name, values in self.options.items()
            ],
        }


TEMPLATES: dict[str, LatexTemplate] = {
    "article-en": LatexTemplate(
        id="article-en",
        label="英文 article",
        description="通用英文论文，article 文档类，A4 或 Letter，可调字号。",
        document_class="article",
        options={
            "fontsize": ("11pt", "10pt", "12pt"),
            "paper": ("a4paper", "letterpaper"),
        },
        packages=("geometry", "amsmath", "amssymb", "graphicx", "booktabs", "natbib"),
    ),
    "article-zh": LatexTemplate(
        id="article-zh",
        label="中文 ctexart",
        description="中文论文，ctexart 文档类，A4 或 Letter，可调字号。",
        document_class="ctexart",
        options={
            "fontsize": ("11pt", "10pt", "12pt"),
            "paper": ("a4paper", "letterpaper"),
        },
        packages=("geometry", "amsmath", "amssymb", "graphicx", "booktabs", "natbib"),
    ),
    "ieee-conference": LatexTemplate(
        id="ieee-conference",
        label="IEEE 会议/期刊",
        description="IEEEtran 文档类，会议或期刊模式。使用前请自行核对官方模板要求。",
        document_class="IEEEtran",
        options={
            "mode": ("conference", "journal"),
            "paper": ("letterpaper", "a4paper"),
        },
        packages=("amsmath", "amssymb", "graphicx", "booktabs", "cite"),
    ),
}
TEMPLATE_IDS = frozenset(TEMPLATES)

# A fixed set of commands whose keys are project bibliography data, never generated here.
_CITE_COMMANDS = (
    "cite|citep|citet|citealp|citeauthor|parencite|textcite|autocite|footcite"
)
_REFERENCE_COMMANDS = "ref|eqref|autoref|pageref|cref|Cref"

_COMMENT = "%"
_LABEL = re.compile(r"\\label\s*\{([^{}]*)\}")
_REFERENCE = re.compile(
    rf"\\(?:{_REFERENCE_COMMANDS})\*?\s*(?:\[[^\]]*\]\s*)?\{{([^{{}}]*)\}}"
)
_CITATION = re.compile(
    rf"\\(?:{_CITE_COMMANDS})\*?\s*(?:\[[^\]]*\]\s*){{0,2}}\{{([^{{}}]*)\}}"
)
_ENVIRONMENT = re.compile(r"\\(begin|end)\s*\{\s*([A-Za-z][A-Za-z0-9*]*)\s*\}")
_DOCUMENT = re.compile(r"\\begin\s*\{\s*document\s*\}")
_COMMAND = re.compile(r"\\([A-Za-z@]+)")
_DEFINED = re.compile(
    r"\\(?:re)?newcommand\*?\s*\{\s*\\([A-Za-z@]+)\s*\}"
    r"|\\(?:providecommand|DeclareMathOperator)\*?\s*\{\s*\\([A-Za-z@]+)\s*\}"
    r"|\\def\s*\\([A-Za-z@]+)"
)
_LINE_BREAK = re.compile(r"\n")


@dataclass(frozen=True)
class Diagnostic:
    rule: str
    severity: Severity
    line: int
    column: int
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "severity": self.severity,
            "line": self.line,
            "column": self.column,
            "message": self.message,
        }


@dataclass(frozen=True)
class LintResult:
    diagnostics: list[Diagnostic]
    truncated: bool

    def as_dicts(self) -> list[dict]:
        return [item.as_dict() for item in self.diagnostics]


def _mask_comments(source: str) -> str:
    """Replace comments with spaces while preserving offsets and newlines."""
    chars = list(source)
    in_comment = False
    for index, char in enumerate(source):
        if in_comment:
            if char == "\n":
                in_comment = False
            else:
                chars[index] = " "
            continue
        if char != _COMMENT:
            continue
        backslashes = 0
        cursor = index - 1
        while cursor >= 0 and source[cursor] == "\\":
            backslashes += 1
            cursor -= 1
        if backslashes % 2 == 0:
            in_comment = True
            chars[index] = " "
    return "".join(chars)


def _locator(source: str):
    starts = [0]
    starts.extend(match.end() for match in _LINE_BREAK.finditer(source))

    def line_column(offset: int) -> tuple[int, int]:
        offset = max(0, min(offset, len(source)))
        line = bisect.bisect_right(starts, offset)
        return line, offset - starts[line - 1] + 1

    return line_column


def _backslash_run(source: str, index: int) -> int:
    count = 0
    cursor = index - 1
    while cursor >= 0 and source[cursor] == "\\":
        count += 1
        cursor -= 1
    return count


def _brace_diagnostics(masked: str, locate) -> list[Diagnostic]:
    found: list[Diagnostic] = []
    stack: list[int] = []
    index = 0
    while index < len(masked):
        char = masked[index]
        if char == "\\":
            # An escaped character, such as \{ or \}, is not structural.
            index += 2
            continue
        if char == "{":
            stack.append(index)
        elif char == "}":
            if stack:
                stack.pop()
            else:
                line, column = locate(index)
                found.append(
                    Diagnostic(
                        rule="unbalanced_braces",
                        severity="error",
                        line=line,
                        column=column,
                        message="右花括号 } 没有对应的左花括号 {",
                    )
                )
        index += 1
    for offset in stack:
        line, column = locate(offset)
        found.append(
            Diagnostic(
                rule="unbalanced_braces",
                severity="error",
                line=line,
                column=column,
                message="左花括号 { 没有对应的右花括号 }",
            )
        )
    return found


def _environment_diagnostics(masked: str, locate) -> list[Diagnostic]:
    found: list[Diagnostic] = []
    stack: list[tuple[str, int]] = []
    for match in _ENVIRONMENT.finditer(masked):
        kind, name = match.group(1), match.group(2)
        if kind == "begin":
            stack.append((name, match.start()))
            continue
        if not stack:
            line, column = locate(match.start())
            found.append(
                Diagnostic(
                    rule="unbalanced_environments",
                    severity="error",
                    line=line,
                    column=column,
                    message=f"\\end{{{name}}} 没有对应的 \\begin{{{name}}}",
                )
            )
            continue
        open_name, open_at = stack[-1]
        if open_name == name:
            stack.pop()
            continue
        line, column = locate(match.start())
        found.append(
            Diagnostic(
                rule="unbalanced_environments",
                severity="error",
                line=line,
                column=column,
                message=(
                    f"环境结束不匹配：当前打开的是 {open_name}，这里却结束了 {name}"
                ),
            )
        )
    for name, offset in stack:
        line, column = locate(offset)
        found.append(
            Diagnostic(
                rule="unbalanced_environments",
                severity="error",
                line=line,
                column=column,
                message=f"\\begin{{{name}}} 没有对应的 \\end{{{name}}}",
            )
        )
    return found


def _missing_document_diagnostics(masked: str) -> list[Diagnostic]:
    if _DOCUMENT.search(masked):
        return []
    return [
        Diagnostic(
            rule="missing_document",
            severity="error",
            line=1,
            column=1,
            message="缺少 \\begin{document}；这不是可编译的完整文档",
        )
    ]


def _unknown_command_diagnostics(masked: str, locate) -> list[Diagnostic]:
    defined = {name for groups in _DEFINED.findall(masked) for name in groups if name}
    found: list[Diagnostic] = []
    for match in _COMMAND.finditer(masked):
        if _backslash_run(masked, match.start()) % 2 == 1:
            # The backslash itself was escaped by a preceding one, e.g. the second of \\.
            continue
        name = match.group(1)
        if name in ALLOWED_COMMANDS or name in defined:
            continue
        line, column = locate(match.start())
        found.append(
            Diagnostic(
                rule="unknown_command",
                severity="warning",
                line=line,
                column=column,
                message=f"未知命令 \\{name}；不在固定白名单中，也不是本文档自己定义的命令",
            )
        )
    return found


def _reference_diagnostics(masked: str, locate) -> list[Diagnostic]:
    labels = {value.strip() for value in _LABEL.findall(masked) if value.strip()}
    found: list[Diagnostic] = []
    for match in _REFERENCE.finditer(masked):
        for key in (value.strip() for value in match.group(1).split(",")):
            if not key or key in labels:
                continue
            line, column = locate(match.start())
            found.append(
                Diagnostic(
                    rule="undefined_reference",
                    severity="error",
                    line=line,
                    column=column,
                    message=f"引用目标 {key} 没有对应的 \\label",
                )
            )
    return found


def _citation_diagnostics(
    masked: str, locate, known_citation_keys: set[str]
) -> list[Diagnostic]:
    found: list[Diagnostic] = []
    for match in _CITATION.finditer(masked):
        for key in (value.strip() for value in match.group(1).split(",")):
            if not key or key in known_citation_keys:
                continue
            line, column = locate(match.start())
            found.append(
                Diagnostic(
                    rule="undefined_citation",
                    severity="error",
                    line=line,
                    column=column,
                    message=f"引用键 {key} 不在本项目已保存的 BibTeX 引用中",
                )
            )
    return found


def lint_latex(source: str, known_citation_keys: set[str] | None = None) -> LintResult:
    """Scan one saved or unsaved source. No database, clock or model is consulted."""
    keys = known_citation_keys or set()
    masked = _mask_comments(source)
    locate = _locator(source)
    diagnostics = [
        *_missing_document_diagnostics(masked),
        *_brace_diagnostics(masked, locate),
        *_environment_diagnostics(masked, locate),
        *_unknown_command_diagnostics(masked, locate),
        *_reference_diagnostics(masked, locate),
        *_citation_diagnostics(masked, locate, keys),
    ]
    # Stable order makes the endpoint deterministic even when rules discover issues in
    # different scanner passes.
    diagnostics.sort(key=lambda item: (item.line, item.column, item.rule, item.message))
    truncated = len(diagnostics) > MAX_DIAGNOSTICS
    return LintResult(diagnostics=diagnostics[:MAX_DIAGNOSTICS], truncated=truncated)


def get_template(template_id: str) -> LatexTemplate:
    template = TEMPLATES.get(template_id)
    if template is None:
        raise LatexTemplateError(
            "unsupported_template",
            f"模板 {template_id!r} 不在已测试的固定目录中",
        )
    return template


def validate_parameters(
    template_id: str, parameters: dict[str, str] | None = None
) -> dict[str, str]:
    """Return the effective parameters, rejecting unknown names and values."""
    template = get_template(template_id)
    supplied = dict(parameters or {})
    if len(supplied) > MAX_TEMPLATE_PARAMETERS:
        raise LatexTemplateError(
            "unsupported_template_parameter",
            f"模板参数最多 {MAX_TEMPLATE_PARAMETERS} 个",
        )
    unknown = sorted(set(supplied) - set(template.options))
    if unknown:
        raise LatexTemplateError(
            "unsupported_template_parameter",
            "模板 {} 不支持参数：{}".format(template_id, "、".join(unknown)),
        )
    effective = template.defaults
    for name, value in supplied.items():
        if not isinstance(value, str) or not value:
            raise LatexTemplateError(
                "unsupported_template_parameter",
                f"参数 {name} 的值必须是非空字符串",
            )
        if len(value) > MAX_PARAM_VALUE_CHARS:
            raise LatexTemplateError(
                "unsupported_template_parameter",
                f"参数 {name} 的值超过 {MAX_PARAM_VALUE_CHARS} 个字符",
            )
        if value not in template.options[name]:
            raise LatexTemplateError(
                "unsupported_template_parameter",
                "参数 {} 的值 {} 不受支持；可选值：{}".format(
                    name, value, "、".join(template.options[name])
                ),
            )
        effective[name] = value
    return effective


def _documentclass(template: LatexTemplate, parameters: dict[str, str]) -> str:
    options: list[str] = []
    if "mode" in parameters:
        options.append(parameters["mode"])
    if "fontsize" in parameters:
        options.append(parameters["fontsize"])
    if "paper" in parameters:
        options.append(parameters["paper"])
    suffix = f"[{','.join(options)}]" if options else ""
    return f"\\documentclass{suffix}{{{template.document_class}}}"


def build_preamble(template_id: str, parameters: dict[str, str] | None = None) -> str:
    """The fixed preamble for an effective template parameter set."""
    template = get_template(template_id)
    effective = validate_parameters(template_id, parameters)
    lines = [
        "% 由 ResearchOS 模板目录生成；请按目标期刊的官方要求自行核对。",
        _documentclass(template, effective),
    ]
    for package in template.packages:
        if package == "geometry":
            lines.append("\\usepackage[margin=25mm]{geometry}")
        elif package == "natbib":
            lines.append("\\usepackage[numbers]{natbib}")
        elif package == "cite":
            lines.append("\\usepackage{cite}")
        else:
            lines.append(f"\\usepackage{{{package}}}")
    lines += [
        "\\begin{document}",
        "\\end{document}",
    ]
    return "\n".join(lines) + "\n"


def switch_template(
    from_template: str,
    to_template: str,
    parameters: dict[str, str] | None = None,
) -> dict:
    """Map one template's effective parameters onto another and preview its preamble."""
    get_template(from_template)
    get_template(to_template)
    source = validate_parameters(from_template, parameters)
    if from_template == to_template:
        return {
            "from_template": from_template,
            "to_template": to_template,
            "parameters": source,
            "preamble": build_preamble(to_template, source),
            "notes": [],
        }
    mapping = SWITCH_MAP.get((from_template, to_template))
    if mapping is None:
        raise LatexTemplateError(
            "unsupported_template",
            f"没有从 {from_template} 到 {to_template} 的显式参数映射",
        )
    mapped: dict[str, str] = {}
    notes: list[str] = []
    for source_name, target_name in mapping.items():
        if source_name not in source:
            continue
        if target_name is None:
            notes.append(f"参数 {source_name} 在目标模板中没有对应项，使用目标默认值")
            continue
        mapped[target_name] = source[source_name]
    effective = validate_parameters(to_template, mapped)
    for name in effective:
        if name not in mapped:
            notes.append(f"参数 {name} 使用目标模板默认值 {effective[name]}")
    return {
        "from_template": from_template,
        "to_template": to_template,
        "parameters": effective,
        "preamble": build_preamble(to_template, effective),
        "notes": notes,
    }


def formula_catalog() -> list[dict[str, str]]:
    return [dict(item) for item in FORMULAS]


def template_catalog() -> list[dict]:
    return [TEMPLATES[key].as_dict() for key in TEMPLATES]
