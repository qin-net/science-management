"""Render fixed, versioned manuscript exports from inert text and saved citation anchors."""

import os
import re
import subprocess
from html import escape
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from typing import Literal
from zipfile import ZIP_DEFLATED, ZipFile

from researchos.config import get_settings
from researchos.errors import ApiError

ExportFormat = Literal["docx", "pdf", "tex"]
Style = Literal["Title", "Subtitle", "Heading1", "Normal"]
Paragraph = tuple[Style, str]
MEDIA_TYPES: dict[ExportFormat, str] = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
    "tex": "application/x-tex; charset=utf-8",
}
FONT = "Noto Serif CJK SC"
WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
_BAD_CHAR = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffe\uffff]")
_PDF_SLOT = BoundedSemaphore()
_MAX_PDF = 16 * 1024 * 1024

_CONTENT_TYPES = """+<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml"
    ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml"
    ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>"""
_TEX_ESCAPES = str.maketrans({
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "#": r"\#",
    "$": r"\$",
    "%": r"\%",
    "&": r"\&",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
})


def _styling() -> str:
    return f"""<w:styles xmlns:w="{WORD_NS}">
    <w:docDefaults><w:rPrDefault><w:rPr>
      <w:rFonts w:ascii="{FONT}" w:hAnsi="{FONT}" w:eastAsia="{FONT}" w:cs="{FONT}"/>
      <w:sz w:val="22"/><w:lang w:val="zh-CN" w:eastAsia="zh-CN"/>
    </w:rPr></w:rPrDefault></w:docDefaults>
    <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
      <w:name w:val="Normal"/><w:pPr><w:spacing w:after="100"/></w:pPr>
    </w:style>
    <w:style w:type="paragraph" w:styleId="Title">
      <w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/></w:pPr>
      <w:rPr><w:b/><w:sz w:val="38"/></w:rPr>
    </w:style>
    <w:style w:type="paragraph" w:styleId="Subtitle">
      <w:name w:val="Subtitle"/><w:basedOn w:val="Normal"/>
      <w:rPr><w:color w:val="526175"/><w:sz w:val="21"/></w:rPr>
    </w:style>
    <w:style w:type="paragraph" w:styleId="Heading1">
      <w:name w:val="heading 1"/><w:basedOn w:val="Normal"/>
      <w:pPr><w:keepNext/><w:spacing w:before="220" w:after="100"/><w:outlineLvl w:val="0"/></w:pPr>
      <w:rPr><w:b/><w:sz w:val="27"/></w:rPr>
    </w:style>
    </w:styles>"""


def _relationships(kind: str, target: str) -> str:
    return (
        f'<Relationships xmlns="{PACKAGE_RELS}">'
        f'<Relationship Id="rId1" Type="{RELS}/{kind}" Target="{target}"/>'
        "</Relationships>"
    )


def _clean_text(text: str) -> str:
    return _BAD_CHAR.sub("\ufffd", text).replace("\r\n", "\n").replace("\r", "\n").expandtabs(4)


def _docx(paragraphs: list[Paragraph]) -> bytes:
    body = "".join(
        f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>'
        f'<w:r><w:t xml:space="preserve">{escape(line, quote=False)}</w:t></w:r></w:p>'
        for style, value in paragraphs
        for line in _clean_text(value).split("\n")
    )
    document = (
        f'<w:document xmlns:w="{WORD_NS}"><w:body>{body}'
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" '
        'w:header="720" w:footer="720" w:gutter="0"/></w:sectPr>'
        "</w:body></w:document>"
    )
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
        archive.writestr("_rels/.rels", _relationships("officeDocument", "word/document.xml"))
        archive.writestr("word/document.xml", document)
        archive.writestr("word/styles.xml", _styling())
        archive.writestr("word/_rels/document.xml.rels", _relationships("styles", "styles.xml"))
    return output.getvalue()


def _tex(paragraphs: list[Paragraph]) -> bytes:
    lines = [
        r"\documentclass[11pt,a4paper]{article}",
        r"\usepackage[margin=25mm]{geometry}",
        r"\usepackage{fontspec}",
        r"\usepackage{xeCJK}",
        rf"\setmainfont{{{FONT}}}",
        rf"\setCJKmainfont{{{FONT}}}",
        r"\tracinglostchars=3",
        r"\begin{document}",
    ]
    for style, value in paragraphs:
        safe = _clean_text(value).translate(_TEX_ESCAPES)
        if style == "Title":
            lines.append(rf"{{\LARGE\bfseries {safe}}}\par")
        elif style == "Heading1":
            lines.append(rf"\section*{{{safe}}}")
        elif style == "Subtitle":
            lines.append(rf"{{\small {safe}}}\par")
        else:
            lines.extend(line + r"\par" for line in safe.split("\n"))
    lines.append(r"\end{document}")
    return ("\n".join(lines) + "\n").encode()


def _pdf_unavailable() -> ApiError:
    return ApiError(
        503, "manuscript_pdf_unavailable", "PDF needs local TeX Live XeLaTeX, xeCJK and CJK fonts"
    )


def _pdf_failed() -> ApiError:
    return ApiError(503, "manuscript_pdf_failed", "the compiled PDF could not be produced safely")


def _compile_pdf(tex: bytes) -> bytes:
    binary = get_settings().manuscript_xelatex_binary
    if not binary:
        raise _pdf_unavailable()
    if not _PDF_SLOT.acquire(blocking=False):
        raise ApiError(503, "manuscript_pdf_busy", "another PDF compilation is in progress")
    try:
        with TemporaryDirectory(prefix="researchos-manuscript-") as folder:
            path = Path(folder)
            env = {
                key: os.environ[key] for key in ("PATH", "SystemRoot", "WINDIR")
                if key in os.environ
            }
            env.update(TEXMFOUTPUT=folder, openin_any="p", openout_any="p")
            version = subprocess.run(
                [binary, "--version"], cwd=path, env=env, capture_output=True, timeout=5, check=True
            )
            if b"TeX Live" not in version.stdout:
                raise _pdf_unavailable()
            (path / "manuscript.tex").write_bytes(tex)
            log_path = path / "compiler.txt"
            with log_path.open("wb") as log:
                result = subprocess.run(
                    [
                        binary, "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode",
                        "manuscript.tex",
                    ],
                    cwd=path, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=30,
                    check=False,
                )
            if result.returncode:
                with log_path.open("rb") as log:
                    tail_size = min(8192, log_path.stat().st_size)
                    log.seek(-tail_size, os.SEEK_END)
                    diagnostic = log.read().lower()
                if b"fontspec error" in diagnostic or (
                    b".sty' not found" in diagnostic or b".cls' not found" in diagnostic
                ):
                    raise _pdf_unavailable()
                raise _pdf_failed()
            pdf = path / "manuscript.pdf"
            if not pdf.is_file() or pdf.stat().st_size > _MAX_PDF:
                raise _pdf_failed()
            result_bytes = pdf.read_bytes()
            if len(result_bytes) > _MAX_PDF or not result_bytes.startswith(b"%PDF-"):
                raise _pdf_failed()
            return result_bytes
    except (FileNotFoundError, subprocess.CalledProcessError) as error:
        raise _pdf_unavailable() from error
    except subprocess.TimeoutExpired as error:
        raise ApiError(
            503, "manuscript_pdf_timeout", "PDF compilation exceeded its time limit"
        ) from error
    except OSError as error:
        raise _pdf_failed() from error
    finally:
        _PDF_SLOT.release()


def render(paragraphs: list[Paragraph], format: ExportFormat) -> bytes:
    if format == "docx":
        return _docx(paragraphs)
    tex = _tex(paragraphs)
    return tex if format == "tex" else _compile_pdf(tex)
