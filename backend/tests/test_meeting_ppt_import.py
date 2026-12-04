"""PPT import and simulated questions (specs/meeting-ppt-import.md, MEET-11).

Real PostgreSQL and the local fake model. The PPTX fixtures are real zip archives with the same
OOXML entries the parser reads; no third-party presentation library is involved.
"""

import io
import json
import zipfile
from xml.sax.saxutils import escape

from sqlalchemy import text

from researchos import meeting_ppt
from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.pdf_samples import text_pdf

P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"


def slide_xml(title: str, body: list[str]) -> str:
    paragraphs = "".join(
        f"<a:p><a:r><a:t>{escape(line)}</a:t></a:r></a:p>" for line in body
    )
    return (
        f'<p:sld xmlns:p="{P}" xmlns:a="{A}"><p:cSld><p:spTree>'
        "<p:sp><p:nvSpPr><p:nvPr><p:ph type=\"title\"/></p:nvPr></p:nvSpPr>"
        f"<p:txBody><a:p><a:r><a:t>{escape(title)}</a:t></a:r></a:p></p:txBody></p:sp>"
        f"<p:sp><p:nvSpPr><p:nvPr/></p:nvSpPr><p:txBody>{paragraphs}</p:txBody></p:sp>"
        "</p:spTree></p:cSld></p:sld>"
    )


def notes_xml(notes: str) -> str:
    return (
        f'<p:notes xmlns:p="{P}" xmlns:a="{A}"><p:cSld><p:spTree>'
        f"<p:sp><p:txBody><a:p><a:r><a:t>{escape(notes)}</a:t></a:r></a:p></p:txBody></p:sp>"
        "</p:spTree></p:cSld></p:notes>"
    )


def build_pptx(slides: list[dict]) -> bytes:
    """A minimal but real OOXML package: presentation, relationships, slides and notes."""
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        ids = "".join(
            f'<p:sldId id="{255 + index}" r:id="rId{index}"/>'
            for index in range(1, len(slides) + 1)
        )
        archive.writestr(
            "ppt/presentation.xml",
            f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst>{ids}'
            "</p:sldIdLst></p:presentation>",
        )
        rels = "".join(
            f'<Relationship Id="rId{index}" Type="{R}/slide" '
            f'Target="slides/slide{index}.xml"/>'
            for index in range(1, len(slides) + 1)
        )
        archive.writestr(
            "ppt/_rels/presentation.xml.rels",
            f'<Relationships xmlns="{PKG}">{rels}</Relationships>',
        )
        for index, slide in enumerate(slides, start=1):
            archive.writestr(
                f"ppt/slides/slide{index}.xml",
                slide_xml(slide["title"], slide.get("body", [])),
            )
            notes = slide.get("notes", "")
            if notes:
                archive.writestr(f"ppt/notesSlides/notesSlide{index}.xml", notes_xml(notes))
                archive.writestr(
                    f"ppt/slides/_rels/slide{index}.xml.rels",
                    f'<Relationships xmlns="{PKG}">'
                    f'<Relationship Id="rNotes" Type="{R}/notesSlide" '
                    f'Target="../notesSlides/notesSlide{index}.xml"/>'
                    "</Relationships>",
                )
    return output.getvalue()


def url(project_id: str, meeting_id: str, tail: str = "") -> str:
    return (
        f"/api/v1/projects/{project_id}/meetings/{meeting_id}/presentations{tail}"
    )


def meeting(account: Account, project_id: str, title: str = "Weekly") -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/meetings",
        json={"title": title, "starts_at": "2030-06-01T09:00:00Z"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def setup(account: Account) -> tuple[str, dict]:
    project = account.new_project()
    return project["id"], meeting(account, project["id"])


def upload(
    account: Account,
    project_id: str,
    meeting_id: str,
    data: bytes,
    filename: str = "deck.pptx",
):
    return account.client.post(
        url(project_id, meeting_id, f"?filename={filename}"),
        content=data,
        headers={"Content-Type": "application/octet-stream"},
    )


def queue_questions(model_api, questions: list[dict]) -> None:
    model_api.queue_reply(message_reply(text=json.dumps({"questions": questions})))


def row_count(table: str) -> int:
    with get_engine().connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


def calls() -> list[dict]:
    with get_engine().begin() as conn:
        rows = conn.execute(
            text("SELECT * FROM model_calls ORDER BY created_at")
        ).mappings().all()
    return [dict(row) for row in rows]


# --- Permissions, isolation and private headers ---------------------------------------------


def test_permissions_and_project_isolation(owner: Account, model_api):
    project_id, meeting_row = setup(owner)
    viewer = add_member(owner, "viewer")
    member = add_member(owner, "member")
    outsider = sign_up()
    deck = build_pptx([{"title": "Intro", "body": ["Grounded body"]}])

    assert upload(viewer, project_id, meeting_row["id"], deck).status_code == 403
    assert upload(outsider, project_id, meeting_row["id"], deck).status_code == 404
    assert upload(member, project_id, meeting_row["id"], deck).status_code == 201

    listed = viewer.client.get(url(project_id, meeting_row["id"]))
    assert listed.status_code == 200
    assert listed.headers["cache-control"] == "private, no-store"
    [presentation] = listed.json()
    detail = viewer.client.get(url(project_id, meeting_row["id"], f"/{presentation['id']}"))
    assert detail.status_code == 200
    assert detail.headers["cache-control"] == "private, no-store"
    assert detail.json()["slides"][0]["title"] == "Intro"

    assert (
        outsider.client.get(url(project_id, meeting_row["id"])).status_code == 404
    )
    assert (
        viewer.client.post(
            url(project_id, meeting_row["id"], f"/{presentation['id']}/questions")
        ).status_code
        == 403
    )
    assert (
        outsider.client.get(
            url(project_id, meeting_row["id"], f"/{presentation['id']}")
        ).status_code
        == 404
    )

    other_project, other_meeting = setup(owner)
    wrong_meeting = owner.client.get(url(project_id, other_meeting["id"]))
    assert wrong_meeting.status_code == 404
    crossed = owner.client.get(
        url(other_project, other_meeting["id"], f"/{presentation['id']}")
    )
    assert crossed.status_code == 404
    turns_url = url(
        project_id,
        meeting_row["id"],
        f"/{presentation['id']}/questions/{presentation['id']}/turns",
    )
    assert owner.client.get(turns_url).status_code == 404
    assert calls() == [] and model_api.calls == []


# --- PPTX parsing: order, titles, notes, UTC and failure paths -------------------------------


def test_pptx_parsing_keeps_order_titles_and_notes(owner: Account):
    project_id, meeting_row = setup(owner)
    deck = build_pptx(
        [
            {"title": "开场", "body": ["研究问题", "baseline accuracy 91%"], "notes": "讲稿一"},
            {"title": "结果", "body": ["方法 A 更好"], "notes": "讲稿二"},
        ]
    )
    response = upload(owner, project_id, meeting_row["id"], deck)
    assert response.status_code == 201, response.text
    data = response.json()
    assert [slide["slide_number"] for slide in data["slides"]] == [1, 2]
    assert data["slides"][0]["title"] == "开场"
    assert data["slides"][0]["body"] == "研究问题\nbaseline accuracy 91%"
    assert data["slides"][0]["notes"] == "讲稿一"
    assert data["slides"][1]["title"] == "结果"
    assert data["presentation"]["format"] == "pptx"
    assert data["presentation"]["slide_count"] == 2
    assert data["presentation"]["sha256"]
    assert data["presentation"]["created_at"].endswith(("+00:00", "Z"))
    assert response.headers["cache-control"] == "private, no-store"
    assert row_count("imported_slides") == 2


def test_text_import_and_no_notes(owner: Account):
    project_id, meeting_row = setup(owner)
    body = "# 第一页\n正文一\n---\n第二页\n正文二".encode()
    response = upload(owner, project_id, meeting_row["id"], body, "outline.md")
    assert response.status_code == 201, response.text
    data = response.json()
    assert [slide["title"] for slide in data["slides"]] == ["第一页", "第二页"]
    assert [slide["notes"] for slide in data["slides"]] == ["", ""]
    assert data["presentation"]["format"] == "text"


def test_parse_errors_are_surfaced_and_nothing_is_stored(owner: Account):
    project_id, meeting_row = setup(owner)
    malformed = upload(owner, project_id, meeting_row["id"], b"not a zip")
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "pptx_parse_failed"

    broken = io.BytesIO()
    with zipfile.ZipFile(broken, "w") as archive:
        archive.writestr("ppt/slides/slide1.xml", "<p:sld><unclosed>")
    response = upload(owner, project_id, meeting_row["id"], broken.getvalue())
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "pptx_parse_failed"

    unsupported = upload(owner, project_id, meeting_row["id"], b"x", "deck.key")
    assert unsupported.status_code == 415
    assert unsupported.json()["error"]["code"] == "unsupported_presentation_format"

    empty = upload(owner, project_id, meeting_row["id"], b"   \n", "outline.txt")
    assert empty.status_code == 422
    assert empty.json()["error"]["code"] == "presentation_empty"

    assert row_count("imported_presentations") == 0


def test_slide_and_size_bounds(owner: Account):
    project_id, meeting_row = setup(owner)
    too_many = build_pptx(
        [{"title": f"S{index}", "body": ["text"]} for index in range(meeting_ppt.MAX_SLIDES + 1)]
    )
    response = upload(owner, project_id, meeting_row["id"], too_many)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "imported_slide_limit"
    assert response.json()["error"]["details"]["limit"] == meeting_ppt.MAX_SLIDES

    oversized = upload(
        owner,
        project_id,
        meeting_row["id"],
        b"x" * (meeting_ppt.MAX_BYTES + 1),
    )
    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "presentation_too_large"
    assert row_count("imported_presentations") == 0


# --- Generated questions: grounded quotes, evidence and dropped citations --------------------


def parsed_paper(account: Account, project_id: str, marker: str) -> None:
    response = account.upload(project_id, text_pdf(marker))
    assert response.status_code == 202, response.text
    assert Worker().run_once() is True


def test_questions_are_per_slide_and_ungrounded_citations_are_dropped(
    owner: Account, model_api
):
    project_id, meeting_row = setup(owner)
    parsed_paper(owner, project_id, "baseline accuracy 91 percent in validation")
    deck = build_pptx(
        [
            {"title": "Baseline", "body": ["baseline accuracy 91%"], "notes": "notes one"},
            {"title": "Ablation", "body": ["removing the gate hurts"], "notes": ""},
        ]
    )
    presentation = upload(owner, project_id, meeting_row["id"], deck).json()
    presentation_id = presentation["presentation"]["id"]

    queue_questions(
        model_api,
        [
            {
                "slide_number": 1,
                "question": "91% 是在什么数据上得到的？",
                "rationale": "听众想核对基线结论。",
                "quote": "baseline accuracy 91%",
                "evidence_numbers": [1, 99],
            },
            {
                "slide_number": 1,
                "question": "验证集是否与训练集分开？",
                "rationale": "需要确认评估协议。",
                "quote": "baseline   accuracy",
                "evidence_numbers": [],
            },
            {
                "slide_number": 1,
                "question": "超过每页上限的问题",
                "rationale": "应被丢弃。",
                "quote": "baseline accuracy",
                "evidence_numbers": [],
            },
            {
                "slide_number": 2,
                "question": "引用不在这一页的问题",
                "rationale": "应被丢弃。",
                "quote": "not on this slide",
                "evidence_numbers": [],
            },
            {
                "slide_number": 9,
                "question": "不存在的页码",
                "rationale": "应被丢弃。",
                "quote": "Ablation",
                "evidence_numbers": [],
            },
        ],
    )
    response = owner.client.post(
        url(project_id, meeting_row["id"], f"/{presentation_id}/questions")
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data["questions"]) == 2
    assert {question["slide_number"] for question in data["questions"]} == {1}
    assert all(question["ai_generated"] for question in data["questions"])
    assert all(question["ai_label"] == "AI 模拟提问" for question in data["questions"])
    assert data["dropped_citations"] == 4
    with_evidence = next(question for question in data["questions"] if question["evidence"])
    without_evidence = next(
        question for question in data["questions"] if not question["evidence"]
    )
    assert with_evidence["evidence"][0]["kind"] == "paper_block"
    assert "baseline accuracy" in with_evidence["evidence"][0]["quote"]
    assert without_evidence["evidence"] == []
    assert data["questions"][0]["created_at"].endswith(("+00:00", "Z"))
    assert response.headers["cache-control"] == "private, no-store"

    prompt = model_api.calls[0].body["messages"][0]["content"]
    assert '<slide number="1"' in prompt
    assert "baseline accuracy 91%" in prompt
    assert "notes one" in prompt
    assert "<evidence>" in prompt
    assert calls()[0]["kind"] == "summary"
    assert calls()[0]["status"] == "succeeded"
    assert row_count("imported_slide_questions") == 2


def test_question_generation_refuses_when_no_quote_resolves(owner: Account, model_api):
    project_id, meeting_row = setup(owner)
    deck = build_pptx([{"title": "Only", "body": ["real text"]}])
    presentation_id = upload(owner, project_id, meeting_row["id"], deck).json()[
        "presentation"
    ]["id"]
    queue_questions(
        model_api,
        [
            {
                "slide_number": 1,
                "question": "无出处",
                "rationale": "应拒绝。",
                "quote": "invented sentence",
                "evidence_numbers": [],
            }
        ],
    )
    response = owner.client.post(
        url(project_id, meeting_row["id"], f"/{presentation_id}/questions")
    )
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "model_bad_output"
    assert row_count("imported_slide_questions") == 0
    assert calls()[0]["status"] == "failed"


# --- Follow-up answers ----------------------------------------------------------------------


def test_follow_up_answers_are_grounded_and_stored(owner: Account, model_api):
    project_id, meeting_row = setup(owner)
    parsed_paper(owner, project_id, "baseline accuracy 91 percent in validation")
    deck = build_pptx([{"title": "Baseline", "body": ["baseline accuracy 91%"]}])
    presentation = upload(owner, project_id, meeting_row["id"], deck).json()
    presentation_id = presentation["presentation"]["id"]
    queue_questions(
        model_api,
        [
            {
                "slide_number": 1,
                "question": "91% 如何测得？",
                "rationale": "核对基线。",
                "quote": "baseline accuracy",
                "evidence_numbers": [1],
            }
        ],
    )
    generated = owner.client.post(
        url(project_id, meeting_row["id"], f"/{presentation_id}/questions")
    ).json()
    question_id = generated["questions"][0]["id"]

    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "answerable": True,
                    "answer": "第 1 页报告了 91% 的基线准确率。",
                    "citations": [
                        {
                            "slide_number": 1,
                            "quote": "baseline accuracy 91%",
                            "evidence_numbers": [1],
                        },
                        {
                            "slide_number": 1,
                            "quote": "not in the deck",
                            "evidence_numbers": [],
                        },
                    ],
                }
            )
        )
    )
    turns_url = url(
        project_id,
        meeting_row["id"],
        f"/{presentation_id}/questions/{question_id}/turns",
    )
    response = owner.client.post(turns_url, json={"question": "这个数字来自验证集吗？"})
    assert response.status_code == 201, response.text
    data = response.json()
    roles = [turn["role"] for turn in data["turns"]]
    assert roles == ["user", "assistant"]
    assistant = data["turns"][1]
    assert assistant["ai_generated"] is True
    assert assistant["ai_label"] == "AI 模拟提问"
    assert len(assistant["citations"]) == 1
    assert assistant["citations"][0]["quote"] == "baseline accuracy 91%"
    assert assistant["citations"][0]["evidence"][0]["kind"] == "paper_block"
    assert data["dropped_citations"] == 1
    assert data["model"]
    assert response.headers["cache-control"] == "private, no-store"

    listed = owner.client.get(turns_url)
    assert [turn["role"] for turn in listed.json()] == ["user", "assistant"]
    assert listed.headers["cache-control"] == "private, no-store"
    prompt = model_api.calls[1].body["messages"][0]["content"]
    assert "<follow_up_question>" in prompt
    assert "baseline accuracy 91%" in prompt
    assert "这个数字来自验证集吗？" in prompt


def test_unanswerable_follow_up_keeps_no_citations(owner: Account, model_api):
    project_id, meeting_row = setup(owner)
    deck = build_pptx([{"title": "Only", "body": ["limited text"]}])
    presentation_id = upload(owner, project_id, meeting_row["id"], deck).json()[
        "presentation"
    ]["id"]
    queue_questions(
        model_api,
        [
            {
                "slide_number": 1,
                "question": "还有什么？",
                "rationale": "听众追问。",
                "quote": "limited text",
                "evidence_numbers": [],
            }
        ],
    )
    question_id = owner.client.post(
        url(project_id, meeting_row["id"], f"/{presentation_id}/questions")
    ).json()["questions"][0]["id"]
    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "answerable": False,
                    "answer": "已导入的幻灯片和项目资料没有说明这一点。",
                    "citations": [
                        {"slide_number": 1, "quote": "limited text", "evidence_numbers": []}
                    ],
                }
            )
        )
    )
    response = owner.client.post(
        url(
            project_id,
            meeting_row["id"],
            f"/{presentation_id}/questions/{question_id}/turns",
        ),
        json={"question": "没有提到的问题"},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["answerable"] is False
    assert data["turns"][1]["citations"] == []
    assert data["dropped_citations"] == 1


# --- Model configuration, failures and archived projects ------------------------------------


def test_model_failures_are_mapped(owner: Account, model_api, settings):
    project_id, meeting_row = setup(owner)
    deck = build_pptx([{"title": "Only", "body": ["real text"]}])
    presentation_id = upload(owner, project_id, meeting_row["id"], deck).json()[
        "presentation"
    ]["id"]
    questions_url = url(
        project_id, meeting_row["id"], f"/{presentation_id}/questions"
    )

    settings.set(anthropic_api_key="")
    unconfigured = owner.client.post(questions_url)
    assert unconfigured.status_code == 503
    assert unconfigured.json()["error"]["code"] == "model_not_configured"
    assert model_api.calls == [] and calls() == []

    settings.set(anthropic_api_key="test-key-not-a-secret")
    model_api.queue_reply(message_reply(text="{not json"))
    broken = owner.client.post(questions_url)
    assert broken.status_code == 502
    assert broken.json()["error"]["code"] == "model_bad_output"

    model_api.queue_reply(message_reply(text=json.dumps({"questions": []})))
    empty = owner.client.post(questions_url)
    assert empty.status_code == 502
    assert empty.json()["error"]["code"] == "model_bad_output"

    model_api.queue_reply(message_reply(text="{}", status=200, stop_reason="max_tokens"))
    truncated = owner.client.post(questions_url)
    assert truncated.status_code == 502
    assert truncated.json()["error"]["code"] == "model_bad_output"

    model_api.queue_reply(ModelReply(status=500, body={"type": "error"}))
    down = owner.client.post(questions_url)
    assert down.status_code == 502
    assert down.json()["error"]["code"] == "model_unavailable"
    assert [row["status"] for row in calls()] == [
        "failed",
        "failed",
        "failed",
        "failed",
    ]


def test_archived_project_is_read_only(owner: Account, model_api):
    project_id, meeting_row = setup(owner)
    deck = build_pptx([{"title": "Only", "body": ["real text"]}])
    presentation_id = upload(owner, project_id, meeting_row["id"], deck).json()[
        "presentation"
    ]["id"]
    current = owner.client.get(f"/api/v1/projects/{project_id}").json()
    archived = owner.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert archived.status_code == 200, archived.text

    assert owner.client.get(url(project_id, meeting_row["id"])).status_code == 200
    assert (
        owner.client.get(
            url(project_id, meeting_row["id"], f"/{presentation_id}")
        ).status_code
        == 200
    )
    deck2 = build_pptx([{"title": "Again", "body": ["more text"]}])
    assert upload(owner, project_id, meeting_row["id"], deck2).status_code == 409
    generated = owner.client.post(
        url(project_id, meeting_row["id"], f"/{presentation_id}/questions")
    )
    assert generated.status_code == 409
    assert generated.json()["error"]["code"] == "project_archived"
    assert model_api.calls == []
