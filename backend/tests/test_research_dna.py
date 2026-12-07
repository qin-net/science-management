"""EXTRA-04: transparent Research DNA (specs/research-dna.md).

Real PostgreSQL and real API calls, no mocks. Dimensions are explanatory activity indicators;
every assertion is about stored records, never an ability judgment.
"""

import json
from datetime import UTC, datetime, timedelta

from researchos.research_dna import ACTIVITY_DAYS, capped_value, word_units
from tests.conftest import Account, add_member, sign_up
from tests.pdf_samples import text_pdf

KEYS = [
    "reading",
    "experiment",
    "code",
    "writing",
    "expression",
    "management",
    "method",
]


def dna(account: Account, *, workspace_id: str | None = None) -> dict:
    response = account.client.get(
        f"/api/v1/workspaces/{workspace_id or account.workspace_id}/research-dna"
    )
    assert response.status_code == 200, response.text
    return response.json()


def pdna(account: Account, project_id: str) -> dict:
    response = account.client.get(f"/api/v1/projects/{project_id}/research-dna")
    assert response.status_code == 200, response.text
    return response.json()


def dims(data: dict) -> dict[str, dict]:
    return {item["key"]: item for item in data["dimensions"]}


def upload(account: Account, project_id: str, count: int) -> list[dict]:
    papers = []
    for index in range(count):
        response = account.upload(project_id, text_pdf(f"paper {index}"))
        assert response.status_code == 202, response.text
        papers.append(response.json())
    return papers


def mark_read(account: Account, project_id: str, paper: dict) -> None:
    version = paper["current_version"]["id"]
    response = account.client.put(
        f"/api/v1/projects/{project_id}/papers/{paper['id']}/versions/{version}/reading",
        json={"read": True},
    )
    assert response.status_code == 200, response.text


def add_note(account: Account, project_id: str, **fields) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/notes", json={"body": "note", **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_task(account: Account, project_id: str, assignee_id: str, **fields) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/tasks",
        json={"title": "task", "assignee_id": assignee_id, **fields},
    )
    assert response.status_code == 201, response.text
    return response.json()


def move(account: Account, project_id: str, item: dict, **fields) -> dict:
    response = account.client.patch(
        f"/api/v1/projects/{project_id}/tasks/{item['id']}",
        json={"expected_version": item["version"], **fields},
    )
    assert response.status_code == 200, response.text
    return response.json()


def add_run(account: Account, project_id: str, outcome: str) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/experiment-runs",
        json={
            "title": f"{outcome} run",
            "commit": "a" * 40,
            "seed": 0,
            "result": "observed",
            "dataset_version": "d1",
            "environment": "CPU",
            "outcome": outcome,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_artifact(account: Account, project_id: str, run_id: str) -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/experiment-runs/{run_id}/artifacts",
        params={"filename": "result.txt"},
        content=b"artifact body",
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_question(account: Account, project_id: str, question: str = "How?") -> dict:
    response = account.client.post(
        f"/api/v1/projects/{project_id}/research-questions", json={"question": question}
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_plan(account: Account, project_id: str, question_id: str, method: str) -> dict:
    response = account.client.put(
        f"/api/v1/projects/{project_id}/research-questions/{question_id}/plan",
        json={
            "title": "Plan",
            "method": method,
            "validation": "Check the result",
            "expected_version": 0,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def save_manuscript(
    account: Account, project_id: str, question_id: str, draft: str, expected_version: int
) -> dict:
    response = account.client.put(
        f"/api/v1/projects/{project_id}/research-questions/{question_id}/manuscript",
        json={
            "title": "Draft",
            "draft": draft,
            "expected_version": expected_version,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def add_meeting(account: Account, project_id: str) -> dict:
    starts_at = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    response = account.client.post(
        f"/api/v1/projects/{project_id}/meetings",
        json={"title": "Weekly", "starts_at": starts_at},
    )
    assert response.status_code == 201, response.text
    return response.json()


def save_report(account: Account, project_id: str) -> dict:
    response = account.client.put(
        f"/api/v1/projects/{project_id}/weekly-report"
        "?start=2026-11-29&end=2026-11-29&timezone=UTC",
        json={"expected_version": 0, "results": "Checked"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def set_method_cell(account: Account, project_id: str, paper_id: str) -> dict:
    response = account.client.put(
        f"/api/v1/projects/{project_id}/literature-matrix/{paper_id}/method",
        json={"text": "We use a transformer", "expected_version": 0},
    )
    assert response.status_code == 200, response.text
    return response.json()


def archive(account: Account, project: dict) -> None:
    response = account.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert response.status_code == 200, response.text


# --- Formula boundaries (pure, no database) ----------------------------------------------------


def test_formula_boundaries_cap_and_word_units():
    assert capped_value(0, 20) == 0
    assert capped_value(1, 20) == 5
    assert capped_value(19, 20) == 95
    assert capped_value(20, 20) == 100
    assert capped_value(21, 20) == 100
    assert capped_value(10**9, 10) == 100
    assert word_units("") == 0
    assert word_units(None) == 0
    assert word_units("中文") == 2
    assert word_units("中文 and English 123") == 5


# --- S1: permissions, caching and fixed dimension order -----------------------------------------


def test_s1_members_read_strangers_do_not_and_response_is_private(owner: Account):
    project = owner.new_project()["id"]
    upload(owner, project, 1)
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")
    outsider = sign_up()

    response = viewer.client.get(f"/api/v1/workspaces/{owner.workspace_id}/research-dna")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert [item["key"] for item in response.json()["dimensions"]] == KEYS
    assert response.json()["summary"] == dna(member)["summary"]
    assert (
        outsider.client.get(f"/api/v1/workspaces/{owner.workspace_id}/research-dna").status_code
        == 404
    )

    project_response = viewer.client.get(f"/api/v1/projects/{project}/research-dna")
    assert project_response.status_code == 200
    assert project_response.headers["cache-control"] == "private, no-store"
    assert project_response.json()["scope"] == "project"
    assert project_response.json()["project_id"] == project
    assert outsider.client.get(f"/api/v1/projects/{project}/research-dna").status_code == 404


# --- S2: empty workspace ------------------------------------------------------------------------


def test_s2_an_empty_workspace_has_no_data_not_zero_scores(owner: Account):
    data = dna(owner)
    assert [item["key"] for item in data["dimensions"]] == KEYS
    for item in data["dimensions"]:
        assert item["status"] == "no_data"
        assert item["data_coverage"] is False
        assert item["value"] is None
        assert item["raw"] == 0
        assert item["cap"] == 100
        assert item["definition"] and item["formula"]
        assert item["empty_reason"]
        assert item["evidence"]
        assert all(entry["count"] == 0 for entry in item["evidence"])
    assert data["summary"]["total"] == 7
    assert data["summary"]["measured"] == 0
    assert data["summary"]["no_data"] == 7
    assert data["self_assessment"]["persisted"] is False
    assert (data["self_assessment"]["range_min"], data["self_assessment"]["range_max"]) == (0, 5)
    assert "不写入数据库" in data["self_assessment"]["note"]
    assert "不是能力判断" in data["disclaimer"]
    body = json.dumps(data)
    assert "NaN" not in body and "Infinity" not in body and "undefined" not in body


# --- S3: reading --------------------------------------------------------------------------------


def test_s3_reading_unions_my_current_reads_and_notes(owner: Account):
    project = owner.new_project()["id"]
    papers = upload(owner, project, 5)
    mark_read(owner, project, papers[0])
    mark_read(owner, project, papers[1])
    note = add_note(owner, project, paper_id=papers[2]["id"])
    viewer = add_member(owner, "viewer")

    item = dims(dna(owner))["reading"]
    assert (item["status"], item["data_coverage"]) == ("measured", True)
    assert (item["raw"], item["value"]) == (3, 15)
    evidence = {entry["key"]: entry for entry in item["evidence"]}
    assert evidence["read_current"]["count"] == 2
    assert evidence["noted_current"]["count"] == 1
    assert evidence["current_pdfs"]["count"] == 5
    assert len(evidence["read_current"]["ids"]) == 2
    assert evidence["noted_current"]["ids"] == [note["paper_id"]]
    assert evidence["current_pdfs"]["ids"] == []

    # Reading marks and notes are personal: the viewer sees no data from the owner.
    theirs = dims(dna(viewer))["reading"]
    assert theirs["raw"] == 0
    assert theirs["value"] is None


# --- S4: experiments ----------------------------------------------------------------------------


def test_s4_experiment_counts_recorded_runs_both_outcomes(owner: Account):
    project = owner.new_project()["id"]
    completed = [add_run(owner, project, "completed") for _ in range(3)]
    add_run(owner, project, "failed")
    # A rerun starts as pending: no result has been observed yet, so S4 must not count it.
    rerun = owner.client.post(
        f"/api/v1/projects/{project}/experiment-runs/{completed[0]['id']}/rerun"
    )
    assert rerun.status_code == 201, rerun.text
    assert rerun.json()["outcome"] == "pending"
    viewer = add_member(owner, "viewer")

    item = dims(dna(owner))["experiment"]
    assert (item["raw"], item["value"], item["status"]) == (4, 40, "measured")
    evidence = {entry["key"]: entry for entry in item["evidence"]}
    assert evidence["completed_runs"]["count"] == 3
    assert evidence["failed_runs"]["count"] == 1
    assert len(evidence["experiment_runs"]["ids"]) == 4
    assert rerun.json()["id"] not in evidence["experiment_runs"]["ids"]

    theirs = dims(dna(viewer))["experiment"]
    assert theirs["value"] is None and theirs["empty_reason"] == "no_experiment_runs"


# --- S5: code and artefacts ---------------------------------------------------------------------


def test_s5_code_counts_my_experiment_artifacts(owner: Account):
    project = owner.new_project()["id"]
    run = add_run(owner, project, "completed")
    artifact = add_artifact(owner, project, run["id"])
    viewer = add_member(owner, "viewer")

    item = dims(dna(owner))["code"]
    assert (item["raw"], item["value"]) == (1, 20)
    evidence = {entry["key"]: entry for entry in item["evidence"]}
    assert evidence["experiment_artifacts"]["count"] == 1
    assert evidence["experiment_artifacts"]["ids"] == [artifact["id"]]
    assert evidence["agent_artifacts"]["count"] == 0

    theirs = dims(dna(viewer))["code"]
    assert theirs["value"] is None and theirs["empty_reason"] == "no_code_or_artifacts"


# --- S6: writing --------------------------------------------------------------------------------


def test_s6_writing_counts_my_versions_and_current_draft_words(owner: Account):
    project = owner.new_project()["id"]
    question = add_question(owner, project)
    save_manuscript(owner, project, question["id"], "alpha beta gamma delta", 0)
    save_manuscript(
        owner, project, question["id"], "alpha beta gamma delta epsilon zeta", 1
    )

    item = dims(dna(owner))["writing"]
    # 2 saved versions × 20 + 6 current words ÷ 10 = 40.
    assert (item["raw"], item["value"], item["status"]) == (40, 40, "measured")
    evidence = {entry["key"]: entry for entry in item["evidence"]}
    assert evidence["versions_saved"]["count"] == 2
    assert evidence["current_manuscripts"]["count"] == 1
    assert evidence["draft_word_units"]["count"] == 6

    viewer = add_member(owner, "viewer")
    theirs = dims(dna(viewer))["writing"]
    assert theirs["value"] is None and theirs["empty_reason"] == "no_authored_manuscripts"


# --- S7: expression -----------------------------------------------------------------------------


def test_s7_expression_counts_recorded_meetings_and_reports(owner: Account):
    project = owner.new_project()["id"]
    add_meeting(owner, project)
    save_report(owner, project)

    item = dims(dna(owner))["expression"]
    assert (item["raw"], item["value"]) == (2, 20)
    evidence = {entry["key"]: entry for entry in item["evidence"]}
    assert evidence["meetings_registered"]["count"] == 1
    assert evidence["meeting_pptx"]["count"] == 0
    assert evidence["weekly_reports"]["count"] == 1


# --- S8: management -----------------------------------------------------------------------------


def test_s8_management_counts_my_tasks_and_plan_versions(owner: Account):
    project = owner.new_project()["id"]
    me = owner.user["id"]
    first = add_task(owner, project, me)
    add_task(owner, project, me)
    move(owner, project, first, status="done")
    question = add_question(owner, project)
    add_plan(owner, project, question["id"], "Use a controlled ablation")

    item = dims(dna(owner))["management"]
    # 2 managed tasks (one done) + 1 plan version = 3.
    assert (item["raw"], item["value"]) == (3, 15)
    evidence = {entry["key"]: entry for entry in item["evidence"]}
    assert evidence["managed_tasks"]["count"] == 2
    assert evidence["completed_tasks"]["count"] == 1
    assert evidence["plan_versions"]["count"] == 1


# --- S9: method ---------------------------------------------------------------------------------


def test_s9_method_counts_matrix_cells_and_plan_methods(owner: Account):
    project = owner.new_project()["id"]
    paper = upload(owner, project, 1)[0]
    set_method_cell(owner, project, paper["id"])
    question = add_question(owner, project)
    add_plan(owner, project, question["id"], "Use a controlled ablation")

    item = dims(dna(owner))["method"]
    assert (item["raw"], item["value"], item["scope"]) == (2, 20, "workspace")
    evidence = {entry["key"]: entry for entry in item["evidence"]}
    assert evidence["method_matrix_cells"]["count"] == 1
    assert evidence["method_matrix_cells"]["ids"] == [paper["id"]]
    assert evidence["method_plan_versions"]["count"] == 1


# --- S10: self-assessment is response-only ------------------------------------------------------


def test_s10_self_assessment_round_trips_in_response_but_is_never_persisted(owner: Account):
    project = owner.new_project()["id"]
    add_meeting(owner, project)
    before = dna(owner)

    response = owner.client.post(
        f"/api/v1/workspaces/{owner.workspace_id}/research-dna/self-assessment",
        json={
            "assessments": [
                {"key": "reading", "score": 0, "note": "still learning"},
                {"key": "method", "score": 5, "note": ""},
            ]
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["persisted"] is False
    assert (body["range_min"], body["range_max"]) == (0, 5)
    assert "不写入数据库" in body["note"]
    assert [(item["key"], item["score"]) for item in body["assessments"]] == [
        ("reading", 0),
        ("method", 5),
    ]
    # Computed metrics never merge self-assessment and do not change after the POST.
    after = dna(owner)
    assert [item["value"] for item in after["dimensions"]] == [
        item["value"] for item in before["dimensions"]
    ]

    project_response = owner.client.post(
        f"/api/v1/projects/{project}/research-dna/self-assessment",
        json={"assessments": [{"key": "writing", "score": 3, "note": "draft"}]},
    )
    assert project_response.status_code == 200
    assert project_response.json()["persisted"] is False

    for payload in (
        {"assessments": [{"key": "reading", "score": 6}]},
        {"assessments": [{"key": "reading", "score": -1}]},
        {"assessments": [{"key": "reading", "score": 1}, {"key": "reading", "score": 2}]},
        {"assessments": [{"key": "reading", "score": 1, "note": "x" * 501}]},
        {"assessments": [{"key": "unknown", "score": 1}]},
    ):
        invalid = owner.client.post(
            f"/api/v1/workspaces/{owner.workspace_id}/research-dna/self-assessment",
            json=payload,
        )
        assert invalid.status_code == 422, invalid.text


# --- S11: UTC and consistent windows ------------------------------------------------------------


def test_s11_instants_are_utc_and_windows_match_the_generation_time(owner: Account):
    project = owner.new_project()["id"]
    add_run(owner, project, "completed")
    data = dna(owner)

    generated = datetime.fromisoformat(data["generated_at"].replace("Z", "+00:00"))
    assert generated.utcoffset() == timedelta(0)
    for item in data["dimensions"]:
        until = datetime.fromisoformat(item["window"]["until"].replace("Z", "+00:00"))
        assert until == generated
        if item["window"]["basis"] == "last_90_days":
            since = datetime.fromisoformat(item["window"]["since"].replace("Z", "+00:00"))
            assert generated - since == timedelta(days=ACTIVITY_DAYS)


# --- S12: no ability inference or composite score -----------------------------------------------


def test_s12_response_declares_explanatory_indicators_not_ability(owner: Account):
    project = owner.new_project()["id"]
    me = owner.user["id"]
    for _ in range(4):
        add_task(owner, project, me)
    data = dna(owner)
    assert set(data["summary"]) == {"total", "measured", "no_data", "headline", "rule"}
    assert "不是能力判断" in data["disclaimer"]
    assert "不是能力判断" in data["summary"]["headline"]
    for item in data["dimensions"]:
        assert item["cap"] == 100
        assert "value = min(100" in item["formula"]
        assert item["definition"]
        if item["value"] is not None:
            assert 0 <= item["value"] <= item["cap"]


# --- S13: workspace and project scopes are isolated ---------------------------------------------


def test_s13_workspace_dna_sums_projects_but_project_dna_stays_scoped(owner: Account):
    first = owner.new_project("First")["id"]
    second = owner.new_project("Second")["id"]
    me = owner.user["id"]
    add_task(owner, first, me)
    add_task(owner, second, me)

    workspace_item = dims(dna(owner))["management"]
    assert workspace_item["raw"] == 2
    first_item = dims(pdna(owner, first))["management"]
    second_item = dims(pdna(owner, second))["management"]
    assert first_item["raw"] == 1
    assert second_item["raw"] == 1
    assert first_item["window"]["basis"] == "last_90_days"
    assert pdna(owner, first)["scope"] == "project"


# --- S14: archived projects ---------------------------------------------------------------------


def test_s14_workspace_omits_archived_but_project_dna_remains_readable(owner: Account):
    retired = owner.new_project("Retired")
    add_meeting(owner, retired["id"])
    add_task(owner, retired["id"], owner.user["id"])
    add_run(owner, retired["id"], "completed")
    archive(owner, retired)
    owner.new_project("Active empty")

    workspace = dims(dna(owner))
    assert workspace["expression"]["raw"] == 0
    assert workspace["management"]["raw"] == 0
    assert workspace["experiment"]["raw"] == 0

    project = dims(pdna(owner, retired["id"]))
    assert project["expression"]["raw"] == 1
    assert project["management"]["raw"] == 1
    assert project["experiment"]["raw"] == 1
