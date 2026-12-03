"""Check the actual editable slide and notes XML emitted by the meeting export."""

import argparse
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile

NS = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main",
      "p": "http://schemas.openxmlformats.org/presentationml/2006/main"}

THEMES = {
    # background, title, body, heading font, native accent, to-do schedule bar
    "minimal-academic": ("F4F7FC", "123055", "182842", "Microsoft YaHei", None, "5D7189"),
    "dark-tech": ("0D1724", "E7F7FC", "E4EDF6", "Microsoft YaHei", "56DCEA", "A3B7CE"),
    "nature": ("FAF6ED", "642D3E", "332D2B", "SimSun", "954458", "5D7189"),
    "ieee": ("FFFFFF", "FFFFFF", "162844", "Microsoft YaHei", "083671", "5D7189"),
    "modern-business": ("EAF4EF", "153E34", "1B342D", "Microsoft YaHei", "207D5F", "5D7189"),
}


def check(
    path: str, schedule: bool = False, report_version: int = 1, theme: str = "minimal-academic"
) -> None:
    with ZipFile(path) as deck:
        slides = [ET.fromstring(deck.read(name)) for name in deck.namelist()
                  if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)]
        notes = [ET.fromstring(deck.read(name)) for name in deck.namelist()
                 if re.fullmatch(r"ppt/notesSlides/notesSlide\d+\.xml", name)]
    assert len(slides) >= 6
    assert all(slide.findall(".//p:sp/p:txBody", NS) for slide in slides)
    assert all(not slide.findall(".//p:pic", NS) for slide in slides)
    background, title, body, font, accent, todo_bar = THEMES[theme]
    for slide in slides:
        color = slide.find("./p:cSld/p:bg/p:bgPr/a:solidFill/a:srgbClr", NS)
        assert color is not None and color.attrib["val"] == background
    cover = slides[0]
    cover_text = cover.findall(".//p:sp/p:txBody", NS)
    cover_title, cover_body = cover_text[:2]
    assert "项目组会汇报" in [node.text for node in cover_title.findall(".//a:t", NS)]
    assert title in {node.attrib["val"] for node in cover_title.findall(".//a:srgbClr", NS)}
    assert font in {node.attrib["typeface"] for node in cover_title.findall(".//a:latin", NS)}
    assert body in {node.attrib["val"] for node in cover_body.findall(".//a:srgbClr", NS)}
    if accent:
        assert any(
            shape.find("./a:prstGeom[@prst='rect']", NS) is not None
            and shape.find(f"./a:solidFill/a:srgbClr[@val='{accent}']", NS) is not None
            for shape in cover.findall(".//p:sp/p:spPr", NS)
        )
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
            if color is not None and color.attrib.get("val") == todo_bar:
                geometry = shape.find("./a:prstGeom", NS)
                bounds = shape.find("./a:xfrm/a:ext", NS)
                assert geometry is not None and geometry.attrib["prst"] == "rect"
                assert bounds is not None
                bars.append(int(bounds.attrib["cx"]))
        assert len(bars) == 2 and max(bars) > min(bars) > 0, bars
    else:
        assert not chart, "the unchanged plain or archived deck must not include the live schedule"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("--schedule", action="store_true")
    parser.add_argument("--theme", choices=THEMES, default="minimal-academic")
    args = parser.parse_args()
    check(args.path, args.schedule, theme=args.theme)
