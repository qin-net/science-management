"""Structured rich-text blocks stored inside an immutable manuscript version (WRITE-01).

The document lives in ``ManuscriptVersion.content["rich_doc"]`` so existing versions and the
export path stay untouched. This module only owns the portable schema and its deterministic
bounds. Reference ownership (papers, blocks, figures, artifacts) is checked by the API, because
that needs the database and the request project.

Schema (``schema_version`` 1)::

    {"schema_version": 1, "blocks": [<block>, ...]}

Every block has an ``id`` and a ``type``. Block order is the array order and is never sorted.
All text is inert. A formula is stored as a LaTeX string and is never compiled or rendered.
"""

import uuid
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

RICH_DOC_SCHEMA_VERSION = 1
MAX_BLOCKS = 100
MAX_DOC_CHARS = 60000
MAX_HEADING_CHARS = 300
MAX_PARAGRAPH_CHARS = 4000
MAX_CAPTION_CHARS = 500
MAX_TABLE_ROWS = 20
MAX_TABLE_COLS = 10
MAX_CELL_CHARS = 300
MAX_FORMULA_CHARS = 2000
MAX_QUOTE_CHARS = 1000
BLOCK_ID_PATTERN = r"^[a-zA-Z0-9_-]{1,40}$"
CITATION_KEY_PATTERN = r"^[a-zA-Z0-9_-]{1,96}$"

_ENGLISH_ERRORS = {
    "extra_forbidden": "包含不允许的字段",
    "missing": "缺少必填字段",
    "string_type": "必须是文本",
    "list_type": "必须是列表",
    "int_type": "必须是整数",
    "int_parsing": "必须是整数",
    "uuid_type": "必须是 UUID",
    "uuid_parsing": "ID 格式不正确",
    "literal_error": "取值不受支持",
    "string_pattern_mismatch": "格式不符合要求",
    "union_tag_invalid": "块类型不受支持",
    "union_tag_not_found": "缺少块类型",
    "too_long": "内容过长",
    "too_short": "内容过短",
    "greater_than_equal": "数值过小",
    "less_than_equal": "数值过大",
    "model_type": "必须是对象",
    "dict_type": "必须是对象",
    "json_invalid": "不是有效的 JSON",
}


def _has_cjk(value: str) -> bool:
    return any("一" <= char <= "鿿" for char in value)


def _check_uuid(value: str, label: str) -> str:
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError, TypeError) as error:
        raise ValueError(f"{label}必须是有效的 UUID") from error
    return value


def _check_text(
    value: str,
    label: str,
    *,
    max_length: int,
    required: bool,
    allow_newlines: bool,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是文本")
    if required and not value.strip():
        raise ValueError(f"{label}不能为空")
    if len(value) > max_length:
        raise ValueError(f"{label}过长（最多 {max_length} 字）")
    if not allow_newlines and ("\n" in value or "\r" in value):
        raise ValueError(f"{label}必须是单行文本")
    for char in value:
        if (ord(char) < 32 and char not in "\n\t") or ord(char) == 127:
            raise ValueError(f"{label}包含控制字符")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError(f"{label}不是有效的 UTF-8 文本") from error
    return value


class _Block(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=BLOCK_ID_PATTERN, max_length=40)


class HeadingBlock(_Block):
    type: Literal["heading"]
    level: int = Field(strict=True)
    text: str

    @field_validator("level")
    @classmethod
    def check_level(cls, level: int) -> int:
        if not 1 <= level <= 6:
            raise ValueError("标题级别必须为 1 到 6")
        return level

    @field_validator("text")
    @classmethod
    def check_text(cls, text: str) -> str:
        return _check_text(
            text,
            "标题文字",
            max_length=MAX_HEADING_CHARS,
            required=True,
            allow_newlines=False,
        )


class ParagraphBlock(_Block):
    type: Literal["paragraph"]
    text: str

    @field_validator("text")
    @classmethod
    def check_text(cls, text: str) -> str:
        return _check_text(
            text,
            "段落文字",
            max_length=MAX_PARAGRAPH_CHARS,
            required=True,
            allow_newlines=True,
        )


class TableBlock(_Block):
    type: Literal["table"]
    caption: str = ""
    rows: list[list[str]]

    @field_validator("caption")
    @classmethod
    def check_caption(cls, caption: str) -> str:
        return _check_text(
            caption,
            "表格说明",
            max_length=MAX_CAPTION_CHARS,
            required=False,
            allow_newlines=False,
        )

    @field_validator("rows")
    @classmethod
    def check_rows(cls, rows: list[list[str]]) -> list[list[str]]:
        if not 1 <= len(rows) <= MAX_TABLE_ROWS:
            raise ValueError(f"表格必须有 1 到 {MAX_TABLE_ROWS} 行")
        width = len(rows[0])
        if not 1 <= width <= MAX_TABLE_COLS:
            raise ValueError(f"表格必须有 1 到 {MAX_TABLE_COLS} 列")
        for row in rows:
            if len(row) != width:
                raise ValueError("表格每行的列数必须一致")
            for cell in row:
                _check_text(
                    cell,
                    "表格单元格",
                    max_length=MAX_CELL_CHARS,
                    required=False,
                    allow_newlines=False,
                )
        return rows


class ImageBlock(_Block):
    type: Literal["image"]
    source: Literal["figure", "artifact"]
    reference_id: str
    caption: str = ""
    paper_id: str | None = None
    version_id: str | None = None
    run_id: str | None = None

    @field_validator("reference_id")
    @classmethod
    def check_reference(cls, value: str) -> str:
        _check_text(
            value,
            "图片引用 ID",
            max_length=40,
            required=True,
            allow_newlines=False,
        )
        return _check_uuid(value, "图片引用 ID")

    @field_validator("caption")
    @classmethod
    def check_caption(cls, caption: str) -> str:
        return _check_text(
            caption,
            "图片说明",
            max_length=MAX_CAPTION_CHARS,
            required=False,
            allow_newlines=False,
        )

    @model_validator(mode="after")
    def check_locator(self) -> Self:
        for name in ("paper_id", "version_id", "run_id"):
            value = getattr(self, name)
            if value is not None:
                _check_text(
                    value,
                    "图片定位 ID",
                    max_length=40,
                    required=True,
                    allow_newlines=False,
                )
                _check_uuid(value, "图片定位 ID")
        if self.source == "figure":
            if not self.paper_id or not self.version_id:
                raise ValueError("文献图表必须同时提供 paper_id 和 version_id")
            if self.run_id:
                raise ValueError("文献图表不能带 run_id")
        else:
            if not self.run_id:
                raise ValueError("实验附件必须提供 run_id")
            if self.paper_id or self.version_id:
                raise ValueError("实验附件不能带 paper_id 或 version_id")
        return self


class FormulaBlock(_Block):
    type: Literal["formula"]
    latex: str
    caption: str = ""

    @field_validator("latex")
    @classmethod
    def check_latex(cls, latex: str) -> str:
        return _check_text(
            latex,
            "公式 LaTeX",
            max_length=MAX_FORMULA_CHARS,
            required=True,
            allow_newlines=True,
        )

    @field_validator("caption")
    @classmethod
    def check_caption(cls, caption: str) -> str:
        return _check_text(
            caption,
            "公式说明",
            max_length=MAX_CAPTION_CHARS,
            required=False,
            allow_newlines=False,
        )


class CitationBlock(_Block):
    type: Literal["citation"]
    key: str = Field(pattern=CITATION_KEY_PATTERN, max_length=96)

    @field_validator("key")
    @classmethod
    def check_key(cls, key: str) -> str:
        if not key.strip():
            raise ValueError("引用键不能为空")
        return key


class EvidenceBlock(_Block):
    type: Literal["evidence"]
    paper_id: str
    block_id: str
    quote: str
    # Server-derived snapshots. A client value is overwritten after validation.
    version_id: str | None = None
    page_no: int | None = None
    content_hash: str | None = None

    @field_validator("paper_id", "block_id")
    @classmethod
    def check_identifier(cls, value: str) -> str:
        _check_text(
            value,
            "证据定位 ID",
            max_length=40,
            required=True,
            allow_newlines=False,
        )
        return _check_uuid(value, "证据定位 ID")

    @field_validator("quote")
    @classmethod
    def check_quote(cls, quote: str) -> str:
        return _check_text(
            quote,
            "证据原文",
            max_length=MAX_QUOTE_CHARS,
            required=True,
            allow_newlines=True,
        )

    @field_validator("content_hash")
    @classmethod
    def check_hash(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _check_text(
            value,
            "证据哈希",
            max_length=71,
            required=True,
            allow_newlines=False,
        )


RichBlock = Annotated[
    HeadingBlock
    | ParagraphBlock
    | TableBlock
    | ImageBlock
    | FormulaBlock
    | CitationBlock
    | EvidenceBlock,
    Field(discriminator="type"),
]


def _string_chars(value: object) -> int:
    if isinstance(value, str):
        return len(value)
    if isinstance(value, list):
        return sum(_string_chars(item) for item in value)
    if isinstance(value, dict):
        return sum(_string_chars(item) for item in value.values())
    return 0


class RichDoc(BaseModel):
    """One ordered, schema-versioned block list."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    blocks: list[RichBlock]

    @model_validator(mode="after")
    def check_document(self) -> Self:
        if len(self.blocks) > MAX_BLOCKS:
            raise ValueError(f"富文本文档最多 {MAX_BLOCKS} 个块")
        ids = [block.id for block in self.blocks]
        if len(ids) != len(set(ids)):
            raise ValueError("块 ID 必须在文档内唯一")
        total = _string_chars(self.model_dump(mode="json"))
        if total > MAX_DOC_CHARS:
            raise ValueError(f"富文本文档过长（最多 {MAX_DOC_CHARS} 字）")
        return self


_DOC = TypeAdapter(RichDoc)


def saved_rich_doc(value: object) -> dict | None:
    """Return a clean snapshot for old or unrecognizable values as ``None``.

    Read paths must never fail because a historical JSONB payload predates this schema.
    """
    if value is None:
        return None
    try:
        return _DOC.validate_python(value).model_dump(mode="json")
    except (ValidationError, TypeError, ValueError):
        return None


def describe_validation(error: ValidationError) -> tuple[int | None, str, str | None]:
    """Turn the first schema error into a Chinese message and a zero-based block index."""
    first = error.errors()[0]
    location = first.get("loc", ())
    index = (
        location[1]
        if len(location) >= 2 and location[0] == "blocks" and isinstance(location[1], int)
        else None
    )
    message = str(first.get("msg") or "")
    for prefix in ("Value error, ", "Assertion failed, "):
        if message.startswith(prefix):
            message = message[len(prefix) :]
            break
    if not _has_cjk(message):
        message = _ENGLISH_ERRORS.get(str(first.get("type") or ""), "字段不符合要求")
    field = ".".join(str(part) for part in location) or None
    if index is not None:
        return index, f"第 {index + 1} 个富文本块：{message}", field
    return None, f"富文本文档：{message}", field
