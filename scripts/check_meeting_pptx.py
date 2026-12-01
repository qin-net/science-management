"""Check the actual editable slide and notes XML emitted by the meeting export."""

import re
import sys
import xml.etree.ElementTree as ET
from zipfile import ZipFile

NS = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main",
      "p": "http://schemas.openxmlformats.org/presentationml/2006/main"}


def check(path: str) -> None:
    with ZipFile(path) as deck:
        slides = [ET.fromstring(deck.read(name)) for name in deck.namelist()
                  if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)]
        notes = [ET.fromstring(deck.read(name)) for name in deck.namelist()
                 if re.fullmatch(r"ppt/notesSlides/notesSlide\d+\.xml", name)]
    assert len(slides) > 6, "long Chinese content should span multiple slides"
    assert all(slide.findall(".//p:sp/p:txBody", NS) for slide in slides)
    assert all(not slide.findall(".//p:pic", NS) for slide in slides)
    text = "\n".join(node.text or "" for slide in slides for node in slide.findall(".//a:t", NS))
    assert "周报第 1 版" in text and "已完成基线验证" in text and "末尾内容保留" in text
    assert "Baseline replicated" not in text
    assert "创建任务：1" in text
    note_text = "\n".join(node.text or "" for slide in notes for node in slide.findall(".//a:t", NS))
    assert re.search(r"[0-9a-f-]{36} · 创建任务", note_text), note_text


if __name__ == "__main__":
    check(sys.argv[1])
