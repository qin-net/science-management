"""Verify the browser fixture's editable charts, embedded data, and provenance."""

import re
import sys
import xml.etree.ElementTree as ET
from io import BytesIO
from zipfile import ZipFile

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
}


def check(path: str, provenance: list[str]) -> None:
    with ZipFile(path) as deck:
        slides, notes, charts = [], [], []
        for name in deck.namelist():
            if re.fullmatch(r"ppt/slides/slide\d+\.xml", name):
                slides.append(ET.fromstring(deck.read(name)))
            if re.fullmatch(r"ppt/notesSlides/notesSlide\d+\.xml", name):
                notes.append(ET.fromstring(deck.read(name)))
            if re.fullmatch(r"ppt/charts/chart\d+\.xml", name):
                charts.append(ET.fromstring(deck.read(name)))
        workbooks = []
        for name in deck.namelist():
            if name.startswith("ppt/embeddings/") and name.endswith(".xlsx"):
                with ZipFile(BytesIO(deck.read(name))) as book:
                    sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
                    workbooks.append(
                        {cell.attrib["r"]: cell.findtext("s:v", namespaces=NS)
                         for cell in sheet.findall(".//s:c", NS)}
                    )

    assert len(charts) == 2 and len(workbooks) == 2
    assert sum(len(slide.findall(".//c:chart", NS)) for slide in slides) == 2
    assert all(chart.find("c:externalData", NS) is not None for chart in charts)
    (bar,) = [item for chart in charts for item in chart.findall(".//c:barChart", NS)]
    (loss,) = [item for chart in charts for item in chart.findall(".//c:scatterChart", NS)]
    assert [float(point.text) for point in bar.findall(".//c:val/c:numRef/c:numCache/c:pt/c:v", NS)] == [82.5, 89.75]
    assert loss.find("c:scatterStyle", NS).get("val") == "lineMarker"
    assert loss.find(".//c:smooth", NS).get("val") == "0"
    for key, expected in [("xVal", [0, 3, 11]), ("yVal", [0.92, 0.61, 0])]:
        assert [float(point.text) for point in loss.findall(f".//c:{key}//c:pt/c:v", NS)] == expected
    assert any([book.get("B2"), book.get("B3")] == ["82.5", "89.75"] for book in workbooks)
    assert any([book.get(cell) for cell in ["A2", "A3", "A4", "B2", "B3", "B4"]]
               == ["0", "3", "11", "0.92", "0.61", "0"] for book in workbooks)
    assert "Loss（nats）" in [node.text for chart in charts for node in chart.findall(".//a:t", NS)]

    text = "\n".join(node.text or "" for slide in slides for node in slide.findall(".//a:t", NS))
    assert "实验性能对比" in text and "Accuracy（%）" in text and "Loss 曲线" in text
    assert "Latency" not in text
    note_text = "\n".join(node.text or "" for slide in notes for node in slide.findall(".//a:t", NS))
    for value in [*provenance, "第 1 版", "Frozen benchmark", "r3", "d" * 64,
                  "a" * 40, "b" * 40, "横轴单位 step", "纵轴单位 nats"]:
        assert value in note_text, value
    assert "private plain environment" not in note_text


def check_bundle(path: str) -> None:
    with ZipFile(path) as bundle:
        (file,) = [name for name in bundle.namelist() if name.endswith(".pptx")]
        with ZipFile(BytesIO(bundle.read(file))) as deck:
            assert not any(name.startswith("ppt/charts/") and name.endswith(".xml") for name in deck.namelist())


if __name__ == "__main__":
    if sys.argv[2:] == ["--bundle"]:
        check_bundle(sys.argv[1])
    else:
        check(sys.argv[1], sys.argv[2:])
