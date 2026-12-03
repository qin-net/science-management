"""Inspect an actual version-one manuscript download from the browser fixture."""

import sys
from pathlib import Path
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring
from pypdf import PdfReader


def check(path: Path, format: str) -> None:
    if format == "docx":
        with ZipFile(path) as archive:
            word = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            body = fromstring(archive.read("word/document.xml"))
            text = " ".join(node.text or "" for node in body.findall(".//w:t", word))
        assert "\\input{private.txt}" in text
    elif format == "tex":
        text = path.read_text(encoding="utf-8")
        assert r"\documentclass" in text
        assert r"\begin{document}" in text and r"\end{document}" in text
        assert r"\textbackslash{}input\{private.txt\}" in text
    else:
        with path.open("rb") as file:
            assert file.read(5) == b"%PDF-"
            file.seek(0)
            text = "".join(page.extract_text() for page in PdfReader(file).pages)
    compact = "".join(text.split())
    assert "Originalparagraph" in compact and "Revisedparagraph" not in compact
    assert "实验结论" in compact and "[[cite:marker]]" in compact and "第2页" in compact
    assert "private.txt" in compact


if __name__ == "__main__":
    check(Path(sys.argv[1]), sys.argv[2])
