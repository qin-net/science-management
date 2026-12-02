from datetime import UTC, date, datetime, timedelta

from sqlalchemy.orm import Session

from researchos.db import get_engine
from researchos.models import (
    DeliveryArchive,
    ExperimentRun,
    Manuscript,
    ManuscriptVersion,
    Meeting,
    ResearchHypothesis,
    ResearchQuestion,
    WeeklyReportVersion,
)
from tests.conftest import Account, add_member
from tests.pdf_samples import text_pdf


def test_project_materials_is_scoped_and_indexes_latest_versions(owner: Account, outsider: Account):
    project = owner.new_project()
    other = owner.new_project("Other project")
    base = f"/api/v1/projects/{project['id']}"
    materials = f"{base}/materials"
    empty = owner.client.get(materials)
    assert empty.json() == {
        "papers": 0,
        "hypotheses": 0,
        "experiments": 0,
        "meetings": 0,
        "manuscript_count": 0,
        "delivery_count": 0,
        "manuscripts": [],
        "deliveries": [],
    }
    assert empty.headers["cache-control"] == "private, no-store"
    assert outsider.client.get(materials).status_code == 404
    assert owner.client.get(materials, params={"delivery_offset": -1}).status_code == 422
    assert owner.upload(project["id"], text_pdf("Project paper")).status_code == 202
    assert owner.upload(other["id"], text_pdf("Other paper")).status_code == 202

    now = datetime.now(UTC)
    actor = owner.user["id"]
    with Session(get_engine()) as db:
        for target in (project, other):
            project_id = target["id"]
            for n in range(11):
                saved_at = now + timedelta(seconds=n)
                question = ResearchQuestion(
                    project_id=project_id,
                    created_by=actor,
                    question=f"Question {n}",
                    scope="",
                    status="open",
                    paper_ids=[],
                )
                db.add(question)
                db.flush()
                if n == 0:
                    db.add(
                        ResearchHypothesis(
                            question_id=question.id,
                            created_by=actor,
                            statement="Test hypothesis",
                            falsification="No change",
                            status="draft",
                        )
                    )
                manuscript = Manuscript(question_id=question.id, latest_version=2)
                db.add(manuscript)
                db.flush()
                db.add_all(
                    [
                        ManuscriptVersion(
                            manuscript_id=manuscript.id,
                            created_at=saved_at,
                            version_no=version,
                            created_by=actor,
                            content={"title": f"Draft {n}, revision {version}"},
                        )
                        for version in (1, 2)
                    ]
                )
                day = date(2026, 1, n + 1)
                for version in (1, 2):
                    report = WeeklyReportVersion(
                        project_id=project_id,
                        start_date=day,
                        end_date=day,
                        timezone="UTC",
                        version=version,
                        created_by=actor,
                        content={},
                    )
                    db.add(report)
                    db.flush()
                    if version == 1:
                        db.add(
                            DeliveryArchive(
                                report_id=report.id,
                                created_by=actor,
                                created_at=saved_at,
                                sha256="a" * 64,
                                size_bytes=1,
                                content=b"x",
                            )
                        )
            db.add(ExperimentRun(project_id=project_id, created_by=actor, record={}))
            db.add(
                Meeting(
                    project_id=project_id,
                    workspace_id=owner.workspace_id,
                    created_by=actor,
                    title="Review",
                    starts_at=now,
                )
            )
        db.commit()

    viewer = add_member(owner, "viewer")
    first = viewer.client.get(materials)
    assert first.status_code == 200, first.text
    body = first.json()
    assert [body[key] for key in ("papers", "hypotheses", "experiments", "meetings")] == [1] * 4
    assert body["manuscript_count"] == body["delivery_count"] == 11
    assert len(body["manuscripts"]) == len(body["deliveries"]) == 10
    assert body["manuscripts"][0]["title"] == "Draft 10, revision 2"
    assert body["deliveries"][0]["start_date"] == "2026-01-11"
    assert {item["version"] for item in body["deliveries"]} == {1}
    manuscripts = viewer.client.get(materials, params={"manuscript_offset": 10}).json()
    assert [item["question"] for item in manuscripts["manuscripts"]] == ["Question 0"]
    assert manuscripts["deliveries"] == body["deliveries"]
    deliveries = viewer.client.get(materials, params={"delivery_offset": 10}).json()
    assert [item["start_date"] for item in deliveries["deliveries"]] == ["2026-01-01"]
    assert deliveries["manuscripts"] == body["manuscripts"]

    assert (
        owner.client.patch(
            base, json={"expected_version": project["version"], "status": "archived"}
        ).status_code
        == 200
    )
    assert viewer.client.get(materials).json() == body
