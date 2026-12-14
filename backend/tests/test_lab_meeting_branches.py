"""Branch coverage for lab_flow normalization/validation and meeting_ppt parsing.

Pure helpers are driven with crafted structures; presentation tests build tiny in-memory zip
archives and one real PDF. No database, network or sleeps are involved.
"""

import io
import math
import uuid
import zipfile
from types import SimpleNamespace

import pytest

from researchos import lab_flow, meeting_ppt
from researchos.meeting_ppt import PresentationError


def _codes(issues: list[dict]) -> set[str]:
    return {issue["code"] for issue in issues}


def _canonical(key: str, kind: str, **kwargs) -> dict:
    return {
        "node_key": key,
        "node_type": kind,
        "label": kwargs.get("label", "Node"),
        "params": kwargs.get("params", {"source": "s"}),
        "input_ports": [],
        "output_ports": [],
        "position": kwargs.get("position", {"x": 0, "y": 0}),
    }


# --- lab_flow._validate_param ---------------------------------------------------------------


def test_validate_param_key_bool_int_float_and_object_branches():
    issue = lab_flow._validate_param("Bad Key", 1, "n")[0]
    assert issue["code"] == "flow_params_bounds"
    assert issue["field"] == "Bad Key"
    assert "[a-z][a-z0-9_]{0,63}" in issue["message"]

    issue = lab_flow._validate_param(1, 1, "n")[0]
    assert issue["code"] == "flow_params_bounds" and "field" not in issue

    assert lab_flow._validate_param("flag", True, "n") == []

    issue = lab_flow._validate_param("big", 10**13, "n")[0]
    assert issue["code"] == "flow_params_bounds"
    assert issue["field"] == "big" and "10^12" in issue["message"]

    issue = lab_flow._validate_param("ratio", math.nan, "n")[0]
    assert issue["code"] == "flow_params_bounds" and "finite" in issue["message"]

    issue = lab_flow._validate_param("values", [1, 2], "n")[0]
    assert issue["code"] == "flow_params_bounds"
    assert "strings, numbers or booleans" in issue["message"]


# --- lab_flow.normalize_nodes ---------------------------------------------------------------


def test_normalize_unknown_type_and_non_mapping_position():
    nodes = lab_flow.normalize_nodes(
        [{"node_key": "mystery", "node_type": "bogus", "position": "kept-as-is"}]
    )
    assert nodes[0]["node_type"] == "bogus"
    assert nodes[0]["input_ports"] == [] and nodes[0]["output_ports"] == []
    assert nodes[0]["label"] == "" and nodes[0]["position"] == "kept-as-is"

    known = lab_flow.normalize_nodes(
        [{"node_key": "data", "node_type": "dataset", "params": {"source": "s"},
          "position": "not-a-mapping"}]
    )[0]
    assert known["position"] == {"x": 0, "y": 0}
    assert known["output_ports"] == [{"name": "dataset", "data_type": "dataset"}]


# --- lab_flow.validate_flow -----------------------------------------------------------------


def test_validate_empty_and_count_bounds():
    assert _codes(lab_flow.validate_flow([], [])) == {"flow_empty"}

    nodes = lab_flow.normalize_nodes(
        [{"node_key": f"d{index}", "node_type": "dataset", "params": {"source": "s"}}
         for index in range(lab_flow.MAX_NODES + 1)]
    )
    assert "flow_too_many_nodes" in _codes(lab_flow.validate_flow(nodes, []))

    pair = lab_flow.normalize_nodes(
        [
            {"node_key": "d0", "node_type": "dataset", "params": {"source": "s"}},
            {"node_key": "p0", "node_type": "preprocess", "params": {"method": "m"}},
        ]
    )
    edge = {"source_node_key": "d0", "source_port": "dataset",
            "target_node_key": "p0", "target_port": "data"}
    many_edges = [dict(edge) for _ in range(lab_flow.MAX_EDGES + 1)]
    assert "flow_too_many_edges" in _codes(lab_flow.validate_flow(pair, many_edges))


def test_validate_node_key_duplicate_unknown_type_and_label():
    assert "flow_node_key_invalid" in _codes(
        lab_flow.validate_flow([_canonical("Bad Key", "dataset")], [])
    )

    duplicate = _canonical("dup", "dataset")
    assert "flow_node_duplicate" in _codes(
        lab_flow.validate_flow([duplicate, dict(duplicate)], [])
    )

    issues = lab_flow.validate_flow(
        lab_flow.normalize_nodes([{"node_key": "u", "node_type": "bogus"}]), []
    )
    assert "flow_node_type" in _codes(issues)
    assert next(i for i in issues if i["code"] == "flow_node_type")["field"] == "node_type"

    unlabeled = _canonical("blank", "dataset", label="   ")
    assert "flow_node_label" in _codes(lab_flow.validate_flow([unlabeled], []))


def test_validate_param_container_and_position_branches():
    assert "flow_params_bounds" in _codes(
        lab_flow.validate_flow([_canonical("obj", "dataset", params=[])], [])
    )

    too_many = _canonical("many", "dataset", params={f"p{i}": 1 for i in range(33)})
    assert "flow_params_bounds" in _codes(lab_flow.validate_flow([too_many], []))

    string_position = _canonical("pos1", "dataset", position="left")
    assert "flow_position" in _codes(lab_flow.validate_flow([string_position], []))

    extra_axis = _canonical("pos2", "dataset", position={"x": 0, "y": 0, "z": 1})
    assert "flow_position" in _codes(lab_flow.validate_flow([extra_axis], []))

    bad_axis = _canonical("pos3", "dataset", position={"x": "left", "y": 0})
    issues = lab_flow.validate_flow([bad_axis], [])
    assert "flow_position" in _codes(issues)
    assert sum(item["code"] == "flow_position" for item in issues) == 1


def test_validate_edge_with_unknown_endpoint_reports_that_endpoint():
    node = lab_flow.normalize_nodes(
        [{"node_key": "data", "node_type": "dataset", "params": {"source": "s"}}]
    )[0]
    edge = {"source_node_key": "data", "source_port": "dataset",
            "target_node_key": "ghost", "target_port": "data"}
    issues = lab_flow.validate_flow([node], [edge])
    assert next(i for i in issues if i["code"] == "flow_edge_node_unknown")[
        "node_key"
    ] == "ghost"


# --- meeting_ppt helpers --------------------------------------------------------------------


def _zip_bytes(files: dict[str, str | bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return output.getvalue()


def _rels(*relationships: str) -> str:
    return f'<Relationships xmlns="{meeting_ppt.REL_NS}">{"".join(relationships)}</Relationships>'


def test_parse_presentation_refuses_empty_body_and_unknown_format():
    with pytest.raises(PresentationError) as empty:
        meeting_ppt.parse_presentation(b"", "pptx")
    assert (empty.value.status, empty.value.code) == (422, "presentation_empty")

    with pytest.raises(PresentationError) as unsupported:
        meeting_ppt.parse_presentation(b"x", "docx")
    assert (unsupported.value.status, unsupported.value.code) == (
        415, "unsupported_presentation_format",
    )


def test_xml_read_failure_is_a_structured_refusal():
    class BrokenRead:
        def read(self, name):
            raise zipfile.BadZipFile("truncated entry")

    with pytest.raises(PresentationError) as failure:
        meeting_ppt._xml(BrokenRead(), "ppt/slides/slide1.xml")
    assert failure.value.code == "pptx_parse_failed"
    assert failure.value.details == {"entry": "ppt/slides/slide1.xml"}


def test_slide_paths_skips_unresolved_relationship_targets():
    presentation = (
        f'<p:presentation xmlns:p="{meeting_ppt.P_NS}" xmlns:r="{meeting_ppt.R_NS}">'
        '<p:sldIdLst><p:sldId id="256" r:id="rId9"/></p:sldIdLst>'
        "</p:presentation>"
    )
    data = _zip_bytes(
        {"ppt/presentation.xml": presentation,
         "ppt/_rels/presentation.xml.rels": _rels()}
    )
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert meeting_ppt._slide_paths(archive) == []


def test_notes_lookup_skips_non_notes_and_targetless_relationships():
    slide = f'<p:sld xmlns:p="{meeting_ppt.P_NS}"/>'
    unrelated = _zip_bytes(
        {
            "ppt/slides/slide1.xml": slide,
            "ppt/slides/_rels/slide1.xml.rels": _rels(
                f'<Relationship Id="r1" Type="{meeting_ppt.R_NS}/slideLayout" '
                'Target="../slideLayouts/slideLayout1.xml"/>'
            ),
        }
    )
    with zipfile.ZipFile(io.BytesIO(unrelated)) as archive:
        assert meeting_ppt._notes_for(archive, "ppt/slides/slide1.xml") == ""

    targetless = _zip_bytes(
        {
            "ppt/slides/slide1.xml": slide,
            "ppt/slides/_rels/slide1.xml.rels": _rels(
                f'<Relationship Id="r1" Type="{meeting_ppt.R_NS}/notesSlide"/>'
            ),
        }
    )
    with zipfile.ZipFile(io.BytesIO(targetless)) as archive:
        assert meeting_ppt._notes_for(archive, "ppt/slides/slide1.xml") == ""


def test_pptx_rejects_too_many_entries_and_expanded_size(monkeypatch):
    too_many_entries = _zip_bytes({f"file{i}.bin": b"" for i in range(801)})
    with pytest.raises(PresentationError) as entries:
        meeting_ppt._parse_pptx(too_many_entries)
    assert entries.value.code == "presentation_too_large" and "800" in entries.value.message

    monkeypatch.setattr(meeting_ppt, "MAX_UNCOMPRESSED_BYTES", 10)
    with pytest.raises(PresentationError) as size:
        meeting_ppt._parse_pptx(_zip_bytes({"a.bin": b"0123456789ABCDEF"}))
    assert size.value.code == "presentation_too_large" and "expands" in size.value.message


def test_pptx_rejects_no_slides_and_a_missing_listed_slide(monkeypatch):
    no_slides = _zip_bytes(
        {"ppt/presentation.xml": f'<p:presentation xmlns:p="{meeting_ppt.P_NS}"/>'}
    )
    with pytest.raises(PresentationError) as empty:
        meeting_ppt._parse_pptx(no_slides)
    assert empty.value.code == "pptx_parse_failed" and "no slide XML" in empty.value.message

    monkeypatch.setattr(meeting_ppt, "_slide_paths",
                        lambda archive: ["ppt/slides/missing.xml"])
    with pytest.raises(PresentationError) as missing:
        meeting_ppt._parse_pptx(_zip_bytes({"other.bin": b"x"}))
    assert missing.value.code == "pptx_parse_failed"
    assert missing.value.details == {"entry": "ppt/slides/missing.xml"}


def test_pptx_infolist_failure_is_structured(monkeypatch):
    class InfoFailingZip:
        def __init__(self, body):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def infolist(self):
            raise zipfile.BadZipFile("unreadable")

    monkeypatch.setattr(
        meeting_ppt, "zipfile",
        SimpleNamespace(ZipFile=InfoFailingZip, BadZipFile=zipfile.BadZipFile),
    )
    with pytest.raises(PresentationError) as failure:
        meeting_ppt._parse_pptx(b"anything")
    assert failure.value.code == "pptx_parse_failed"
    assert "not a readable PPTX" in failure.value.message


# --- meeting_ppt PDF / text parsing and evidence --------------------------------------------


def test_pdf_parsing_and_page_read_failure(monkeypatch):
    from tests.pdf_samples import text_pdf

    slides = meeting_ppt.parse_presentation(text_pdf("Deck title"), "pdf")
    assert slides[0].title == "Deck title" and slides[0].notes == ""

    import pypdfium2

    class BrokenDocument:
        closed = False

        def __len__(self):
            return 1

        def __getitem__(self, index):
            raise RuntimeError("page is unreadable")

        def close(self):
            self.closed = True

    document = BrokenDocument()
    monkeypatch.setattr(pypdfium2, "PdfDocument", lambda body: document)
    with pytest.raises(PresentationError) as failure:
        meeting_ppt.parse_presentation(b"%PDF-1.7 broken", "pdf")
    assert failure.value.code == "pptx_parse_failed"
    assert "could not be read" in failure.value.message
    assert document.closed is True


def test_text_parsing_single_chunk_decode_error_and_empty_slides():
    with pytest.raises(PresentationError) as bad_utf8:
        meeting_ppt.parse_presentation(b"\xff", "text")
    assert bad_utf8.value.code == "pptx_parse_failed"
    assert "not UTF-8" in bad_utf8.value.message

    slides = meeting_ppt.parse_presentation(b"# Only title\nbody line", "text")
    assert len(slides) == 1
    assert slides[0].title == "Only title" and slides[0].body == "body line"

    with pytest.raises(PresentationError) as blank:
        meeting_ppt.parse_presentation(b"\f", "text")
    assert blank.value.code == "presentation_empty"
    assert "no readable text" in blank.value.message


def test_collect_evidence_returns_early_for_a_termless_query():
    assert meeting_ppt.collect_evidence(None, uuid.uuid4(), "a") == []
