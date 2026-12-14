"""The Docling subprocess adapter, exercised with a minimal in-process Docling double.

Real Docling lives in a separate virtualenv (DOCLING_PYTHON), so the default environment
cannot import it. These tests inject the two modules the adapter touches and verify the
bbox conversion, block mapping and subprocess payloads without downloading any model.
"""

import importlib
import importlib.machinery
import json
import sys
import types
from types import SimpleNamespace

import pytest


class _ConversionStatus:
    SUCCESS = "success"
    PARTIAL_SUCCESS = "partial"
    FAILURE = "failure"


class _FakeDocumentConverter:
    result = None

    def convert(self, _path, *, raises_on_error=False):
        assert raises_on_error is False
        return self.result


def _module(name: str) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__spec__ = importlib.machinery.ModuleSpec(name, loader=None)
    module.__path__ = []
    return module


def _install_docling(monkeypatch):
    docling = _module("docling")
    datamodel = _module("docling.datamodel")
    base_models = _module("docling.datamodel.base_models")
    base_models.ConversionStatus = _ConversionStatus
    converter = _module("docling.document_converter")
    converter.DocumentConverter = _FakeDocumentConverter
    docling.datamodel = datamodel
    datamodel.base_models = base_models
    for name, module in {
        "docling": docling,
        "docling.datamodel": datamodel,
        "docling.datamodel.base_models": base_models,
        "docling.document_converter": converter,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    sys.modules.pop("researchos.parsers.docling_runner", None)
    runner = importlib.import_module("researchos.parsers.docling_runner")
    monkeypatch.setattr(runner, "version", lambda _name: "2.145.0")
    yield runner
    sys.modules.pop("researchos.parsers.docling_runner", None)


@pytest.fixture
def runner(monkeypatch):
    yield from _install_docling(monkeypatch)


def _box(left, top, right, bottom, origin="BOTTOMLEFT"):
    return SimpleNamespace(l=left, t=top, r=right, b=bottom, coord_origin=origin)


def _page(width=100.0, height=200.0):
    return SimpleNamespace(size=SimpleNamespace(width=width, height=height))


def _item(label, text, boxes=(), page_no=1):
    return SimpleNamespace(
        label=SimpleNamespace(value=label),
        text=text,
        prov=[SimpleNamespace(page_no=page_no, bbox=box) for box in boxes],
        export_to_markdown=lambda doc=None, _text=text: f"| {_text} |",
    )


def _document(items, pages=None):
    return SimpleNamespace(
        pages=pages or {1: _page()}, iterate_items=lambda: [(i, 0) for i in items]
    )


def test_bbox_converts_bottom_left_and_top_left(runner):
    bottom_left = _box(10, 150, 50, 50, "BOTTOMLEFT")
    top_left = _box(10, 50, 50, 150, "TOPLEFT")

    expected = [0.1, 0.25, 0.5, 0.75]
    assert runner._bbox(bottom_left, 100, 200) == expected
    assert runner._bbox(top_left, 100, 200) == expected


def test_bbox_rejects_degenerate_or_inverted_boxes(runner):
    assert runner._bbox(_box(50, 150, 50, 50), 100, 200) is None
    assert runner._bbox(_box(10, 50, 50, 40, "TOPLEFT"), 100, 200) is None


def test_blocks_skip_margins_use_table_markdown_and_page_fallback(runner):
    items = [
        _item("page_header", "header", [_box(0, 100, 10, 90)]),
        _item("text", " body ", [_box(10, 150, 50, 50)]),
        _item("table", "raw", [_box(10, 100, 90, 20)]),
        _item("text", "degenerate", [_box(10, 50, 10, 40)]),
        _item("text", "no-provenance", []),
        _item("page_footer", "footer", [_box(0, 20, 10, 10)]),
    ]

    blocks = runner._blocks(_document(items))

    assert [block.kind for block in blocks] == ["text", "table", "text"]
    assert blocks[0].text == "body"
    assert blocks[0].granularity == "block"
    assert blocks[1].text == "| raw |"
    assert blocks[2].text == "degenerate"
    assert blocks[2].bbox is None
    assert blocks[2].granularity == "page"


def test_parse_reports_success_partial_and_unreadable(runner):
    item = _item("text", "hello", [_box(10, 150, 50, 50)])
    document = _document([item])

    _FakeDocumentConverter.result = SimpleNamespace(
        status=_ConversionStatus.SUCCESS, document=document
    )
    success = runner.parse("paper.pdf")
    assert success.parser == "docling"
    assert success.parser_version == "docling 2.145.0"
    assert success.warnings == []
    assert success.blocks[0].text == "hello"

    _FakeDocumentConverter.result = SimpleNamespace(
        status=_ConversionStatus.PARTIAL_SUCCESS, document=document
    )
    partial = runner.parse("paper.pdf")
    assert partial.warnings == ["docling converted this document only partially"]

    _FakeDocumentConverter.result = SimpleNamespace(
        status=_ConversionStatus.FAILURE, document=document
    )
    assert runner.parse("paper.pdf") is None


def test_main_writes_result_and_error_payloads(tmp_path, runner):
    output = tmp_path / "parsed.json"
    _FakeDocumentConverter.result = SimpleNamespace(
        status=_ConversionStatus.SUCCESS,
        document=_document([_item("text", "hello", [_box(10, 150, 50, 50)])]),
    )

    assert runner.main(["paper.pdf", str(output)]) == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["result"]["parser"] == "docling"

    _FakeDocumentConverter.result = SimpleNamespace(
        status=_ConversionStatus.FAILURE, document=None
    )
    assert runner.main(["paper.pdf", str(output)]) == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["error"] == {
        "code": "pdf_unreadable",
        "message": "docling could not convert this file",
        "retryable": False,
    }
