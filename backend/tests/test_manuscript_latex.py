"""WRITE-03/04: versioned LaTeX source, offline lint, compile seam and completions."""

from datetime import datetime, timedelta
from typing import Any

from researchos.latex_manuscript import (
    FORMULAS,
    TEMPLATES,
    build_preamble,
    lint_latex,
)
from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import text_pdf


def setup(owner) -> tuple[dict, str, str]:
    project = owner.new_project()
    qbase = f"/api/v1/projects/{project['id']}/research-questions"
    question = owner.client.post(qbase, json={"question": "How do we write?"}).json()["id"]
    return project, question, f"{qbase}/{question}/manuscript"


def save_draft(owner, question_base: str) -> dict:
    response = owner.client.put(
        question_base,
        json={
            "title": "Methods",
            "outline": "Introduction and methods",
            "draft": "Draft body.",
            "expected_version": 0,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def upload(owner, project_id: str, marker: str) -> dict:
    response = owner.upload(project_id, text_pdf(marker))
    assert response.status_code == 202, response.text
    assert Worker().run_once()
    items = owner.client.get(f"/api/v1/projects/{project_id}/papers").json()["items"]
    return next(item for item in items if item["id"] == response.json()["id"])


def set_key(
    owner, project_id: str, paper: dict, title: str, key: str, previous: str | None
) -> dict:
    response = owner.client.patch(
        f"/api/v1/projects/{project_id}/papers/{paper['id']}",
        json={
            "title": title,
            "citation_key": key,
            "expected_citation_key": previous,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def latex_url(project_id: str, question: str) -> str:
    return f"/api/v1/projects/{project_id}/research-questions/{question}/manuscript/latex"


def source(text: str = "Body") -> str:
    return "\n".join(
        [
            r"\documentclass{article}",
            r"\begin{document}",
            text,
            r"\end{document}",
        ]
    )


def test_every_fixed_formula_and_template_lints_clean():
    for template_id in TEMPLATES:
        result = lint_latex(build_preamble(template_id, {}))
        assert result.diagnostics == [], template_id
    for formula in FORMULAS:
        document = "\n".join(
            [
                r"\documentclass{article}",
                r"\begin{document}",
                formula["snippet"],
                r"\end{document}",
            ]
        )
        result = lint_latex(document)
        assert result.diagnostics == [], formula["id"]


def test_latex_versions_permissions_conflict_size_and_archived(owner, outsider):
    project, question, question_base = setup(owner)
    base = latex_url(project["id"], question)
    viewer = add_member(owner, "viewer")

    # LaTeX belongs to an existing manuscript draft.
    empty = viewer.client.get(base)
    assert empty.status_code == 200
    assert empty.json() == {
        "manuscript_id": None,
        "latest": None,
        "versions": [],
        "has_more": False,
    }
    payload = {
        "source": source(),
        "template_id": "article-en",
        "parameters": {"fontsize": "11pt", "paper": "a4paper"},
        "expected_version": 0,
    }
    assert owner.client.put(base, json=payload).status_code == 422
    assert owner.client.put(base, json=payload).json()["error"]["code"] == "manuscript_not_saved"

    save_draft(owner, question_base)
    assert outsider.client.get(base).status_code == 404
    assert outsider.client.put(base, json=payload).status_code == 404
    assert viewer.client.put(base, json=payload).status_code == 403

    first = owner.client.put(base, json=payload)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["version_no"] == 1
    assert body["template_id"] == "article-en"
    assert body["parameters"] == {"fontsize": "11pt", "paper": "a4paper"}
    assert body["source"] == source()
    created = datetime.fromisoformat(body["created_at"])
    assert created.utcoffset() == timedelta(0)

    # Reusing the old expected version cannot silently overwrite v1.
    assert owner.client.put(base, json=payload).status_code == 409
    second = owner.client.put(
        base,
        json={**payload, "source": source("Revised"), "expected_version": 1},
    )
    assert second.status_code == 200, second.text
    assert second.json()["version_no"] == 2
    assert second.json()["id"] != body["id"]
    audit = owner.client.get(f"/api/v1/projects/{project['id']}/events").json()
    saved_events = [item for item in audit if item["event_type"] == "manuscript.latex_saved"]
    assert {item["payload"]["version"] for item in saved_events} == {1, 2}
    assert all("source" not in item["payload"] for item in saved_events)
    assert viewer.client.get(f"{base}/versions/1").json()["source"] == source()
    assert viewer.client.get(f"{base}/versions/2").json()["source"] == source("Revised")
    assert viewer.client.get(f"{base}/versions/3").status_code == 404

    page = viewer.client.get(base, params={"limit": 1}).json()
    assert page["latest"]["version_no"] == 2
    assert page["has_more"] is True
    assert [item["version_no"] for item in page["versions"]] == [2]
    assert viewer.client.get(base).headers["cache-control"] == "private, no-store"

    too_long = "x" * 200_001
    assert (
        owner.client.put(
            base,
            json={**payload, "source": too_long, "expected_version": 2},
        ).status_code
        == 422
    )
    assert (
        owner.client.put(
            base,
            json={**payload, "template_id": "unknown-template", "expected_version": 2},
        ).json()["error"]["code"]
        == "unsupported_template"
    )
    assert (
        owner.client.put(
            base,
            json={
                **payload,
                "parameters": {"fontsize": "huge"},
                "expected_version": 2,
            },
        ).json()["error"]["code"]
        == "unsupported_template_parameter"
    )
    assert (
        owner.client.put(
            base,
            json={**payload, "source": "nul\x00", "expected_version": 2},
        ).status_code
        == 422
    )

    archived = owner.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200, archived.text
    assert viewer.client.get(base).status_code == 200
    rejected = owner.client.put(
        base,
        json={**payload, "source": source("After archive"), "expected_version": 2},
    )
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "project_archived"


def test_lint_exact_lines_is_deterministic_and_compile_never_fakes_pdf(
    owner, outsider, settings
):
    project, question, question_base = setup(owner)
    base = latex_url(project["id"], question)
    paper = upload(owner, project["id"], "Citable")
    set_key(owner, project["id"], paper, "Citable paper", "alpha2024", paper["citation_key"])
    viewer = add_member(owner, "viewer")

    text = "\n".join(
        [
            r"\documentclass{article}",
            r"\begin{document}",
            r"\section{Introduction",
            r"\cite{alpha2024}",
            r"\cite{unknown2024}",
            r"\ref{sec:missing}",
            r"\frobnicate{x}",
            r"\end{document}",
        ]
    )
    response = viewer.client.post(
        f"{base}/lint", json={"source": text, "template_id": "article-en"}
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["version_no"] is None
    diagnostics = result["diagnostics"]
    assert any(
        item["rule"] == "unbalanced_braces" and item["line"] == 3
        for item in diagnostics
    )
    assert any(
        item["rule"] == "undefined_citation"
        and item["line"] == 5
        and "unknown2024" in item["message"]
        for item in diagnostics
    )
    assert not any(
        item["rule"] == "undefined_citation" and item["line"] == 4
        for item in diagnostics
    )
    assert any(
        item["rule"] == "undefined_reference" and item["line"] == 6
        for item in diagnostics
    )
    assert any(
        item["rule"] == "unknown_command"
        and item["line"] == 7
        and "frobnicate" in item["message"]
        for item in diagnostics
    )
    # The same input always produces the same diagnostics.
    again = viewer.client.post(
        f"{base}/lint", json={"source": text, "template_id": "article-en"}
    )
    assert again.json() == result

    missing_document = viewer.client.post(
        f"{base}/lint", json={"source": r"\section{Only a fragment}"}
    ).json()
    assert any(item["rule"] == "missing_document" for item in missing_document["diagnostics"])

    commented = viewer.client.post(
        f"{base}/lint",
        json={
            "source": "\n".join(
                [
                    r"\documentclass{article}",
                    r"\begin{document}",
                    r"% \frobnicate{ignored}",
                    r"\end{document}",
                ]
            )
        },
    ).json()
    assert not any(item["rule"] == "unknown_command" for item in commented["diagnostics"])

    unauthorized = outsider.client.post(f"{base}/lint", json={"source": text})
    assert unauthorized.status_code == 404

    compiled = viewer.client.post(
        f"{base}/compile", json={"source": source(), "template_id": "article-en"}
    )
    assert compiled.status_code == 200
    assert compiled.headers["content-type"].startswith("application/json")
    body = compiled.json()
    assert body["status"] == "compiler_unavailable"
    assert body["available"] is False
    assert body["configured"] is False
    assert "pdf" not in {key.lower() for key in body}
    assert b"%PDF" not in compiled.content
    assert body["diagnostics"] == []

    # Even a configured name is not executed: there is no sandbox adapter in this slice.
    settings.set(manuscript_latex_sandbox_compiler="xelatex")
    configured = viewer.client.post(
        f"{base}/compile", json={"source": source(), "template_id": "article-en"}
    ).json()
    assert configured["status"] == "compiler_unavailable"
    assert configured["configured"] is True
    assert "没有可执行的隔离适配器" in configured["reason"]
    assert "pdf" not in {key.lower() for key in configured}

    # A saved version can be linted and compiled without re-sending source.
    save_draft(owner, question_base)
    assert (
        owner.client.put(
            latex_url(project["id"], question),
            json={
                "source": source(),
                "template_id": "article-en",
                "expected_version": 0,
            },
        ).status_code
        == 200
    )
    from_version = viewer.client.post(f"{base}/compile", json={"version_no": 1})
    assert from_version.status_code == 200
    assert from_version.json()["version_no"] == 1
    assert from_version.json()["status"] == "compiler_unavailable"
    assert b"%PDF" not in from_version.content


def test_completions_use_real_keys_and_templates_map_explicitly(owner, outsider):
    project, question, _ = setup(owner)
    base = latex_url(project["id"], question)
    first = upload(owner, project["id"], "Alpha")
    second = upload(owner, project["id"], "Beta")
    set_key(owner, project["id"], first, "Alpha paper", "alpha2024", first["citation_key"])
    set_key(owner, project["id"], second, "Beta paper", "beta-Paper_2025", second["citation_key"])
    viewer = add_member(owner, "viewer")

    result = viewer.client.get(f"{base}/completions")
    assert result.status_code == 200, result.text
    body: dict[str, Any] = result.json()
    by_key = {item["key"]: item for item in body["bibliography"]}
    assert set(by_key) == {"alpha2024", "beta-Paper_2025"}
    assert by_key["alpha2024"]["title"] == "Alpha paper"
    assert by_key["alpha2024"]["insert_text"] == r"\cite{alpha2024}"
    assert by_key["beta-Paper_2025"]["insert_text"] == r"\cite{beta-Paper_2025}"
    assert body["bibliography_truncated"] is False

    # Keys stay editable and keep the project's collision rule.
    edited = owner.client.patch(
        f"/api/v1/projects/{project['id']}/papers/{first['id']}",
        json={"citation_key": "gamma2026", "expected_citation_key": "alpha2024"},
    )
    assert edited.status_code == 200, edited.text
    collision = owner.client.patch(
        f"/api/v1/projects/{project['id']}/papers/{second['id']}",
        json={"citation_key": "gamma2026", "expected_citation_key": "beta-Paper_2025"},
    )
    assert collision.status_code == 409
    assert collision.json()["error"]["code"] == "duplicate_citation_key"
    keys = {item["key"] for item in viewer.client.get(f"{base}/completions").json()["bibliography"]}
    assert keys == {"gamma2026", "beta-Paper_2025"}
    assert outsider.client.get(f"{base}/completions").status_code == 404

    formulas = body["formulas"]
    assert len(formulas) >= 8 and len(formulas) <= 24
    assert len({item["id"] for item in formulas}) == len(formulas)
    assert all(item["snippet"] and len(item["snippet"]) <= 300 for item in formulas)

    templates = {item["id"]: item for item in body["templates"]}
    assert set(templates) == {"article-en", "article-zh", "ieee-conference"}
    assert {item["name"] for item in templates["article-en"]["parameters"]} == {
        "fontsize",
        "paper",
    }

    preview = viewer.client.post(
        f"{base}/templates/preview",
        json={
            "template_id": "article-zh",
            "parameters": {"paper": "a4paper", "fontsize": "12pt"},
        },
    )
    assert preview.status_code == 200, preview.text
    assert r"\documentclass[12pt,a4paper]{ctexart}" in preview.json()["preamble"]
    assert r"\begin{document}" in preview.json()["preamble"]

    bad_parameter = viewer.client.post(
        f"{base}/templates/preview",
        json={"template_id": "article-en", "parameters": {"columns": "two"}},
    )
    assert bad_parameter.status_code == 422
    assert bad_parameter.json()["error"]["code"] == "unsupported_template_parameter"
    bad_value = viewer.client.post(
        f"{base}/templates/preview",
        json={"template_id": "article-en", "parameters": {"fontsize": "99pt"}},
    )
    assert bad_value.status_code == 422
    assert bad_value.json()["error"]["code"] == "unsupported_template_parameter"
    bad_template = viewer.client.post(
        f"{base}/templates/preview",
        json={"template_id": "nature-like", "parameters": {}},
    )
    assert bad_template.status_code == 422
    assert bad_template.json()["error"]["code"] == "unsupported_template"

    switch = viewer.client.post(
        f"{base}/templates/switch",
        json={
            "from_template": "article-en",
            "template_id": "ieee-conference",
            "parameters": {"paper": "a4paper", "fontsize": "11pt"},
        },
    )
    assert switch.status_code == 200, switch.text
    switched = switch.json()
    assert switched["to_template"] == "ieee-conference"
    assert switched["parameters"] == {"mode": "conference", "paper": "a4paper"}
    assert any("fontsize" in note for note in switched["notes"])
    assert r"\documentclass[conference,a4paper]{IEEEtran}" in switched["preamble"]

    unsupported_switch = viewer.client.post(
        f"{base}/templates/switch",
        json={
            "from_template": "article-en",
            "template_id": "article-zh",
            "parameters": {"fontsize": "11pt", "unknown": "x"},
        },
    )
    assert unsupported_switch.status_code == 422
    assert (
        unsupported_switch.json()["error"]["code"] == "unsupported_template_parameter"
    )
