"""XeLaTeX failure classification without a TeX installation."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from researchos import manuscript_export
from researchos.errors import ApiError


def _compile(monkeypatch, settings, **behaviour):
    settings.set(manuscript_xelatex_binary="/opt/fake/xelatex")

    def run(args, **kwargs):
        if "--version" in args:
            if behaviour.get("version_error"):
                raise behaviour["version_error"]
            return SimpleNamespace(stdout=behaviour.get("version_stdout", b"TeX Live 2024"))
        log = kwargs.get("stdout")
        if behaviour.get("diagnostic") and log is not None:
            log.write(behaviour["diagnostic"])
        if behaviour.get("create_pdf", True):
            Path(kwargs["cwd"], "manuscript.pdf").write_bytes(
                behaviour.get("pdf", b"%PDF-1.4\n%%EOF")
            )
        return SimpleNamespace(returncode=behaviour.get("returncode", 0))

    monkeypatch.setattr(manuscript_export.subprocess, "run", run)


def _code(exc: ApiError) -> str:
    return exc.code


def test_compile_pdf_classifies_each_failure(monkeypatch, settings):
    settings.set(manuscript_xelatex_binary="")
    with pytest.raises(ApiError) as unavailable:
        manuscript_export._compile_pdf(b"tex")
    assert _code(unavailable.value) == "manuscript_pdf_unavailable"

    settings.set(manuscript_xelatex_binary="/opt/fake/xelatex")
    original_acquire = manuscript_export._PDF_SLOT.acquire
    monkeypatch.setattr(manuscript_export._PDF_SLOT, "acquire", lambda blocking=False: False)
    with pytest.raises(ApiError) as busy:
        manuscript_export._compile_pdf(b"tex")
    assert _code(busy.value) == "manuscript_pdf_busy"
    monkeypatch.setattr(manuscript_export._PDF_SLOT, "acquire", original_acquire)

    _compile(monkeypatch, settings, version_stdout=b"SomeOtherTex")
    with pytest.raises(ApiError) as wrong_version:
        manuscript_export._compile_pdf(b"tex")
    assert _code(wrong_version.value) == "manuscript_pdf_unavailable"

    _compile(monkeypatch, settings, version_error=FileNotFoundError("missing"))
    with pytest.raises(ApiError) as missing:
        manuscript_export._compile_pdf(b"tex")
    assert _code(missing.value) == "manuscript_pdf_unavailable"

    _compile(monkeypatch, settings, version_error=subprocess.TimeoutExpired("xelatex", 5))
    with pytest.raises(ApiError) as slow:
        manuscript_export._compile_pdf(b"tex")
    assert _code(slow.value) == "manuscript_pdf_timeout"

    _compile(monkeypatch, settings, returncode=1, diagnostic=b"fontspec error: font not found")
    with pytest.raises(ApiError) as font:
        manuscript_export._compile_pdf(b"tex")
    assert _code(font.value) == "manuscript_pdf_unavailable"

    _compile(monkeypatch, settings, returncode=1, diagnostic=b"article.cls' not found")
    with pytest.raises(ApiError) as cls:
        manuscript_export._compile_pdf(b"tex")
    assert _code(cls.value) == "manuscript_pdf_unavailable"

    _compile(monkeypatch, settings, returncode=1, diagnostic=b"undefined control sequence")
    with pytest.raises(ApiError) as failed:
        manuscript_export._compile_pdf(b"tex")
    assert _code(failed.value) == "manuscript_pdf_failed"

    _compile(monkeypatch, settings, create_pdf=False)
    with pytest.raises(ApiError) as no_pdf:
        manuscript_export._compile_pdf(b"tex")
    assert _code(no_pdf.value) == "manuscript_pdf_failed"

    _compile(monkeypatch, settings, pdf=b"not a pdf")
    with pytest.raises(ApiError) as bad_pdf:
        manuscript_export._compile_pdf(b"tex")
    assert _code(bad_pdf.value) == "manuscript_pdf_failed"

    _compile(monkeypatch, settings)
    assert manuscript_export._compile_pdf(b"tex").startswith(b"%PDF-")


def test_compile_pdf_treats_os_errors_as_failed(monkeypatch, settings):
    settings.set(manuscript_xelatex_binary="/opt/fake/xelatex")

    def run(*_args, **_kwargs):
        raise OSError("permission denied")

    monkeypatch.setattr(manuscript_export.subprocess, "run", run)
    with pytest.raises(ApiError) as failed:
        manuscript_export._compile_pdf(b"tex")
    assert _code(failed.value) == "manuscript_pdf_failed"


def test_render_tex_and_docx_escape_content():
    paragraphs = [
        ("Title", "A & B"),
        ("Subtitle", "100%"),
        ("Heading1", "Methods_1"),
        ("Normal", "line $1\nline \\2"),
    ]
    tex = manuscript_export.render(paragraphs, "tex")
    assert b"\\&" in tex and b"\\%" in tex and b"\\_" in tex
    docx = manuscript_export.render(paragraphs, "docx")
    assert docx.startswith(b"PK")
