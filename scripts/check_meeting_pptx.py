"""Check the actual editable slide and notes XML emitted by the meeting export."""

import re
import sys
import xml.etree.ElementTree as ET
from zipfile import ZipFile

NS = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main",
      "p": "http://schemas.openxmlformats.org/presentationml/2006/main"}


def check(path: str, schedule: bool = False, report_version: int = 1) -> None:
    with ZipFile(path) as deck:
        slides = [ET.fromstring(deck.read(name)) for name in deck.namelist()
                  if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)]
        notes = [ET.fromstring(deck.read(name)) for name in deck.namelist()
                 if re.fullmatch(r"ppt/notesSlides/notesSlide\d+\.xml", name)]
    assert len(slides) >= 6
    assert all(slide.findall(".//p:sp/p:txBody", NS) for slide in slides)
    assert all(not slide.findall(".//p:pic", NS) for slide in slides)
    text = "\n".join(node.text or "" for slide in slides for node in slide.findall(".//a:t", NS))
    assert f"周报第 {report_version} 版" in text
    if report_version == 1:
        assert len(slides) > 6, "long Chinese content should span multiple slides"
        assert "已完成基线验证" in text and "末尾内容保留" in text
        assert "Baseline replicated" not in text
    else:
        assert "Baseline replicated" in text and "已完成基线验证" not in text
    assert "创建任务：1" in text
    note_text = "\n".join(node.text or "" for slide in notes for node in slide.findall(".//a:t", NS))
    assert re.search(r"[0-9a-f-]{36} · 创建任务", note_text), note_text
    chart = [slide for slide in slides if any(
        node.text and node.text.startswith("任务排期快照") for node in slide.findall(".//a:t", NS)
    )]
    if schedule:
        assert len(chart) == 1
        chart_text = "\n".join(node.text or "" for node in chart[0].findall(".//a:t", NS))
        assert "Calibration across window" in chart_text and "起点裁切" in chart_text
        assert "Deadline only control" in chart_text
        assert "区间内 2 项 · 未排期 1 项 · 区间外 1 项" in chart_text
        assert "未安排日期" in text and "Run control experiment" in text
        assert "Outside validation" not in text and "Outside validation" not in note_text
        timestamp_note = "采集于" if report_version == 1 else "来源更新于"
        assert f"排期快照 · {timestamp_note}" in note_text
        assert "Calibration across window · 待办 · 开始 1970-01-01 · 期限" in note_text
        bars = []
        for shape in chart[0].findall(".//p:sp/p:spPr", NS):
            color = shape.find("./a:solidFill/a:srgbClr", NS)
            if color is not None and color.attrib.get("val") == "5D7189":
                geometry = shape.find("./a:prstGeom", NS)
                bounds = shape.find("./a:xfrm/a:ext", NS)
                assert geometry is not None and geometry.attrib["prst"] == "rect"
                assert bounds is not None
                bars.append(int(bounds.attrib["cx"]))
        assert len(bars) == 2 and max(bars) > min(bars) > 0, bars
    else:
        assert not chart, "the unchanged plain or archived deck must not include the live schedule"


if __name__ == "__main__":
    check(sys.argv[1], "--schedule" in sys.argv[2:])
