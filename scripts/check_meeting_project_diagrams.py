"""Check the editable project diagram slides downloaded by the browser fixture."""

import re
import sys
import xml.etree.ElementTree as ET
from zipfile import ZipFile

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
}


def slide_text(slide: ET.Element) -> str:
    return "\n".join(node.text or "" for node in slide.findall(".//a:t", NS))


def check(path: str, expected: list[str]) -> None:
    with ZipFile(path) as deck:
        slides = [ET.fromstring(deck.read(name)) for name in deck.namelist()
                  if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)]
        notes = [ET.fromstring(deck.read(name)) for name in deck.namelist()
                 if re.fullmatch(r"ppt/notesSlides/notesSlide\d+\.xml", name)]
    (roadmap,) = [slide for slide in slides if slide_text(slide).startswith("里程碑路线图")]
    (dependencies,) = [slide for slide in slides if slide_text(slide).startswith("任务依赖结构")]
    assert all(not slide.findall(".//p:pic", NS) for slide in slides)
    if expected == ["--empty"]:
        assert "当前项目没有非归档里程碑" in slide_text(roadmap)
        assert "当前项目还没有任务" in slide_text(dependencies)
        assert not dependencies.findall(".//a:tailEnd[@type='triangle']", NS)
        return

    project, report, early, late, undated, prerequisite, successor = expected
    (without_date,) = [slide for slide in slides if slide_text(slide).startswith("未设日期的里程碑")]
    roadmap_text = slide_text(roadmap)
    assert "2028-02-12" in roadmap_text and "2028-08-31" in roadmap_text
    assert roadmap_text.index("Pilot accepted") < roadmap_text.index("Publication gate")
    assert "已验收 · v2" in roadmap_text
    assert "日期未设" in slide_text(without_date) and "Exploration milestone" in slide_text(without_date)
    assert "Hidden milestone" not in "\n".join(map(slide_text, slides))
    assert len(roadmap.findall(".//a:prstGeom[@prst='ellipse']", NS)) == 2
    assert roadmap.find(".//p:cNvPr[@name='Milestone timeline']", NS) is not None

    dependency_text = slide_text(dependencies)
    assert dependency_text.index("Collect raw data") < dependency_text.index("Report pilot results")
    assert "完成 · v2" in dependency_text and "待办 · v1" in dependency_text
    assert len(dependencies.findall(".//a:tailEnd[@type='triangle']", NS)) == 1
    assert len(dependencies.findall(".//a:prstGeom[@prst='rect']", NS)) >= 2
    note_text = "\n".join(map(slide_text, notes))
    assert f"项目 {project} · 周报 {report} · 第 1 版" in note_text
    assert f"{early} · 第 2 版" in note_text
    for identifier in (late, undated):
        assert f"{identifier} · 第 1 版" in note_text
    (edge,) = [line for line in note_text.splitlines() if f"前置 {prerequisite} · 第 2 版" in line]
    assert f"→ 后续 {successor} · 第 1 版" in edge
    assert "任务排期快照" in "\n".join(map(slide_text, slides))


if __name__ == "__main__":
    check(sys.argv[1], sys.argv[2:])
