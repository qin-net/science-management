"""Versioned agent evaluation: frozen inputs, explicit results and deterministic reports."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from researchos import agent_eval
from researchos.worker import Worker
from tests.conftest import add_member
from tests.pdf_samples import text_pdf

BASE = "/api/v1/projects/{pid}/agent-evaluation"


def _base(pid: str) -> str:
    return BASE.format(pid=pid)


def _experiment_run(account, pid, title="Run one"):
    response = account.client.post(
        f"/api/v1/projects/{pid}/experiment-runs",
        json={
            "title": title,
            "commit": "A" * 40,
            "dataset_version": "v1",
            "environment": "Python",
            "seed": 1,
            "parameters": "",
            "result": "completed",
            "outcome": "completed",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _dataset_version(account, pid, name="Evaluation data"):
    response = account.client.post(
        f"/api/v1/projects/{pid}/experiment-input-versions",
        json={"kind": "dataset", "name": name, "version": "v1", "sha256": "B" * 64},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _meeting(account, pid):
    response = account.client.post(
        f"/api/v1/projects/{pid}/meetings",
        json={
            "title": "组会",
            "starts_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_dataset(account, pid, name, task_kind, cases):
    response = account.client.post(
        _base(pid) + "/datasets",
        json={"name": name, "task_kind": task_kind, "description": "", "cases": cases},
    )
    return response


def _create_revision(account, pid, dataset_id, cases, note=None):
    return account.client.post(
        f"{_base(pid)}/datasets/{dataset_id}/revisions",
        json={"note": note, "cases": cases},
    )


def _create_run(account, pid, revision_id, *, sample_count, model="model-a", steps=None):
    return account.client.post(
        f"{_base(pid)}/runs",
        json={
            "dataset_revision_id": revision_id,
            "model_name": model,
            "prompt_version": "prompt-v1",
            "graph_version": "graph-v1",
            "tool_versions": {"search": "1.0", "writer": "2.0"},
            "optimization_steps": steps if steps is not None else ["context_trim"],
            "sample_count": sample_count,
        },
    )


def _result_body(case_key, **overrides):
    body = {
        "case_key": case_key,
        "observed_output": "",
        "citations": [],
        "numbers": [],
        "fields": [],
        "artifacts": [],
        "no_answer_claimed": False,
        "completed": True,
        "tool_calls": 1,
        "tool_errors": 0,
        "retries": 0,
        "latency_ms": 100,
        "tokens": 10,
        "cost": 0.01,
    }
    body.update(overrides)
    return body


def _result(account, pid, run_id, case_key, **overrides):
    return account.client.post(
        f"{_base(pid)}/runs/{run_id}/results", json=_result_body(case_key, **overrides)
    )


def _finish(account, pid, run_id, status="completed", **overrides):
    return account.client.post(
        f"{_base(pid)}/runs/{run_id}/finish", json={"status": status, **overrides}
    )


def _report(account, pid, run_id):
    return account.client.get(f"{_base(pid)}/runs/{run_id}/report")


def _metric(report, name):
    return next(item for item in report["metrics"] if item["name"] == name)


def _retrieval_dataset(owner, pid, *, name="Retrieval set"):
    cases = [
        {
            "case_key": "q1",
            "question": "What did the Orion trial achieve?",
            "frozen_sources": [
                {
                    "source_id": "s1",
                    "text": "The Orion trial achieved a 71 percent success rate in validation.",
                }
            ],
            "expected_evidence": [
                {"source_id": "s1", "quote": "71 percent success rate"}
            ],
        },
        {
            "case_key": "q2",
            "question": "What is the unpublished secret result?",
            "no_answer": True,
        },
    ]
    response = _create_dataset(owner, pid, name, "retrieval_qa", cases)
    assert response.status_code == 201, response.text
    return response.json()


def test_permissions_isolation_archived_and_private_headers(owner, outsider):
    project = owner.new_project()
    pid = project["id"]
    viewer = add_member(owner, "viewer")
    created = _create_dataset(
        owner,
        pid,
        "Retrieval permissions",
        "retrieval_qa",
        [
            {
                "case_key": "q1",
                "question": "Unanswered?",
                "no_answer": True,
            }
        ],
    )
    assert created.status_code == 201, created.text
    dataset = created.json()

    listing = viewer.client.get(_base(pid) + "/datasets")
    assert listing.status_code == 200
    assert listing.headers["cache-control"] == "private, no-store"
    assert listing.json()["items"][0]["id"] == dataset["id"]
    assert outsider.client.get(_base(pid) + "/datasets").status_code == 404
    assert (
        viewer.client.get(f"{_base(pid)}/datasets/{dataset['id']}").status_code == 200
    )

    viewer_write = {
        "name": "Viewer may not",
        "task_kind": "agent_flow",
        "cases": [{"case_key": "c1", "goal": "do it"}],
    }
    assert viewer.client.post(_base(pid) + "/datasets", json=viewer_write).status_code == 403
    assert outsider.client.post(_base(pid) + "/datasets", json=viewer_write).status_code == 404

    assert (
        owner.client.patch(
            f"/api/v1/projects/{pid}",
            json={"status": "archived", "expected_version": project["version"]},
        ).status_code
        == 200
    )
    archived_write = _create_dataset(
        owner,
        pid,
        "Archived write",
        "agent_flow",
        [{"case_key": "c1", "goal": "do it"}],
    )
    assert archived_write.status_code == 409
    assert archived_write.json()["error"]["code"] == "project_archived"
    assert viewer.client.get(_base(pid) + "/datasets").status_code == 200
    item = viewer.client.get(f"{_base(pid)}/datasets/{dataset['id']}").json()
    parsed = datetime.fromisoformat(item["created_at"].replace("Z", "+00:00"))
    assert parsed.tzinfo is not None and parsed.astimezone(UTC).tzinfo is UTC


def test_frozen_references_hashes_and_duplicate_dataset_name(owner):
    project = owner.new_project()
    pid = project["id"]
    run = _experiment_run(owner, pid)
    dataset = _dataset_version(owner, pid)
    case = {
        "case_key": "repro-1",
        "experiment_run_ids": [run["id"]],
        "dataset_version_id": dataset["id"],
        "frozen_sources": [{"source_id": "log", "text": "accuracy 0.71"}],
        "expected_numbers": [
            {"name": "accuracy", "value": 0.71, "tolerance": 0.001}
        ],
    }
    response = _create_dataset(owner, pid, "Repro set", "experiment_repro", [case])
    assert response.status_code == 201, response.text
    item = response.json()
    revision = item["revision"]
    assert revision["revision_no"] == 1
    assert len(revision["cases"][0]["input_sha256"]) == 64
    assert len(revision["input_sha256"]) == 64
    assert revision["cases"][0]["input"]["experiment_runs"][0]["id"] == run["id"]
    assert revision["cases"][0]["input"]["dataset_version"]["sha256"] == "b" * 64
    assert revision["cases"][0]["input_sha256"] != revision["input_sha256"]

    duplicate = _create_dataset(owner, pid, "Repro set", "experiment_repro", [case])
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "agent_eval_dataset_exists"

    changed = _create_dataset(
        owner,
        pid,
        "Repro set changed",
        "experiment_repro",
        [{**case, "expected_numbers": [{"name": "accuracy", "value": 0.72}]}],
    )
    assert changed.status_code == 201, changed.text
    assert (
        changed.json()["revision"]["cases"][0]["input_sha256"]
        != revision["cases"][0]["input_sha256"]
    )


def _project_with_manuscript(owner):
    project = owner.new_project()
    pid = project["id"]
    upload = owner.upload(pid, text_pdf("A source sentence for citation."))
    assert upload.status_code == 202, upload.text
    paper = upload.json()
    version_id = paper["current_version"]["id"]
    assert Worker().run_once()
    blocks = owner.client.get(
        f"/api/v1/projects/{pid}/papers/{paper['id']}/versions/{version_id}/blocks"
    )
    assert blocks.status_code == 200, blocks.text
    block = blocks.json()["items"][0]
    question = owner.client.post(
        f"/api/v1/projects/{pid}/research-questions",
        json={"question": "How does the method replicate?"},
    )
    assert question.status_code == 201, question.text
    qid = question.json()["id"]
    saved = owner.client.put(
        f"/api/v1/projects/{pid}/research-questions/{qid}/manuscript",
        json={
            "title": "Replication note",
            "outline": "Methods",
            "draft": "The source sentence is cited. [[cite:s1]]",
            "plan_version": None,
            "citations": [{"key": "s1", "block_id": block["id"]}],
            "expected_version": 0,
        },
    )
    assert saved.status_code == 200, saved.text
    read = owner.client.get(
        f"/api/v1/projects/{pid}/research-questions/{qid}/manuscript"
    )
    assert read.status_code == 200
    manuscript_version = read.json()["versions"][0]["id"]
    return pid, paper["current_version"]["id"], manuscript_version


def test_reference_validation_rejects_cross_project_and_missing(owner):
    source_pid, paper_version_id, manuscript_version_id = _project_with_manuscript(owner)
    foreign_run = _experiment_run(owner, source_pid)
    foreign_dataset = _dataset_version(owner, source_pid)
    foreign_meeting = _meeting(owner, source_pid)

    other_pid = owner.new_project()["id"]

    def attempt(task_kind, case, name):
        return _create_dataset(owner, other_pid, name, task_kind, [case])

    assert (
        attempt(
            "experiment_repro",
            {"case_key": "c1", "experiment_run_ids": [foreign_run["id"]]},
            "Foreign run",
        ).status_code
        == 404
    )
    assert (
        attempt(
            "ppt_meeting",
            {"case_key": "c1", "meeting_id": foreign_meeting["id"]},
            "Foreign meeting",
        ).status_code
        == 404
    )
    assert (
        attempt(
            "matrix_writing",
            {"case_key": "c1", "outline": "Outline", "dataset_version_id": foreign_dataset["id"]},
            "Foreign dataset version",
        ).status_code
        == 404
    )
    assert (
        attempt(
            "retrieval_qa",
            {
                "case_key": "c1",
                "question": "Q",
                "paper_version_id": paper_version_id,
                "frozen_sources": [{"source_id": "s", "text": "x"}],
                "expected_evidence": [{"source_id": "s", "quote": "x"}],
            },
            "Foreign paper version",
        ).status_code
        == 404
    )
    assert (
        attempt(
            "matrix_writing",
            {
                "case_key": "c1",
                "manuscript_version_id": manuscript_version_id,
                "expected_fields": [{"name": "a", "value": "b"}],
            },
            "Foreign manuscript version",
        ).status_code
        == 404
    )

    # The same manuscript version is accepted inside its own project.
    accepted = _create_dataset(
        owner,
        source_pid,
        "Own manuscript",
        "matrix_writing",
        [
            {
                "case_key": "c1",
                "manuscript_version_id": manuscript_version_id,
                "expected_fields": [{"name": "section", "value": "Methods"}],
            }
        ],
    )
    assert accepted.status_code == 201, accepted.text
    assert (
        accepted.json()["revision"]["cases"][0]["input"]["manuscript_version"]["id"]
        == manuscript_version_id
    )


def test_duplicate_cases_and_invalid_expectations_are_rejected(owner):
    pid = owner.new_project()["id"]
    source = {"source_id": "s1", "text": "Alpha beta gamma"}
    base_case = {
        "case_key": "q1",
        "question": "Q?",
        "frozen_sources": [source],
        "expected_evidence": [{"source_id": "s1", "quote": "Alpha beta"}],
    }
    duplicate_keys = _create_dataset(
        owner, pid, "Duplicate keys", "retrieval_qa", [base_case, base_case]
    )
    assert duplicate_keys.status_code == 422

    assert (
        _create_dataset(
            owner,
            pid,
            "Duplicate sources",
            "retrieval_qa",
            [{**base_case, "frozen_sources": [source, source]}],
        ).status_code
        == 422
    )
    bad_quote = _create_dataset(
        owner,
        pid,
        "Bad quote",
        "retrieval_qa",
        [
            {
                **base_case,
                "expected_evidence": [{"source_id": "s1", "quote": "not in source"}],
            }
        ],
    )
    assert bad_quote.status_code == 422
    assert bad_quote.json()["error"]["code"] == "agent_eval_case_invalid"

    unknown_source = _create_dataset(
        owner,
        pid,
        "Unknown source",
        "retrieval_qa",
        [
            {
                **base_case,
                "expected_evidence": [{"source_id": "missing", "quote": "Alpha"}],
            }
        ],
    )
    assert unknown_source.status_code == 422

    assert (
        _create_dataset(
            owner,
            pid,
            "Duplicate numbers",
            "matrix_writing",
            [
                {
                    "case_key": "m1",
                    "outline": "Outline",
                    "expected_numbers": [
                        {"name": "accuracy", "value": 0.7},
                        {"name": "accuracy", "value": 0.8},
                    ],
                }
            ],
        ).status_code
        == 422
    )
    assert (
        _create_dataset(
            owner,
            pid,
            "Duplicate fields",
            "matrix_writing",
            [
                {
                    "case_key": "m1",
                    "outline": "Outline",
                    "expected_fields": [
                        {"name": "dataset", "value": "v1"},
                        {"name": "dataset", "value": "v2"},
                    ],
                }
            ],
        ).status_code
        == 422
    )


def test_task_kind_required_inputs(owner):
    pid = owner.new_project()["id"]
    cases_and_kinds = [
        ("retrieval_qa", {"case_key": "c1"}),
        ("matrix_writing", {"case_key": "c1"}),
        ("experiment_repro", {"case_key": "c1", "expected_numbers": []}),
        ("ppt_meeting", {"case_key": "c1"}),
        ("agent_flow", {"case_key": "c1", "goal": "   "}),
    ]
    for index, (task_kind, case) in enumerate(cases_and_kinds):
        response = _create_dataset(owner, pid, f"Missing input {index}", task_kind, [case])
        assert response.status_code == 422, (task_kind, response.text)
        assert response.json()["error"]["code"] in {
            "agent_eval_case_invalid",
            "validation_error",
        }


def test_revisions_are_immutable_and_runs_stay_bound(owner):
    pid = owner.new_project()["id"]
    original = _retrieval_dataset(owner, pid)
    revision_one = original["revision"]
    first_case_sha = revision_one["cases"][0]["input_sha256"]

    run = _create_run(owner, pid, revision_one["id"], sample_count=2)
    assert run.status_code == 201, run.text

    revision_two = _create_revision(
        owner,
        pid,
        original["id"],
        [
            {
                "case_key": "q1",
                "question": "What did the Orion trial achieve?",
                "frozen_sources": [
                    {
                        "source_id": "s1",
                        "text": "The Orion trial achieved a 72 percent success rate in validation.",
                    }
                ],
                "expected_evidence": [
                    {"source_id": "s1", "quote": "72 percent success rate"}
                ],
            },
            {"case_key": "q2", "question": "Hidden result?", "no_answer": True},
        ],
        note="changed expected value",
    )
    assert revision_two.status_code == 201, revision_two.text
    assert revision_two.json()["revision_no"] == 2
    assert revision_two.json()["input_sha256"] != revision_one["input_sha256"]

    detail = owner.client.get(f"{_base(pid)}/datasets/{original['id']}")
    assert detail.status_code == 200
    detail = detail.json()
    assert detail["latest_revision"] == 2
    assert [item["revision_no"] for item in detail["revisions"]] == [2, 1]

    old = owner.client.get(
        f"{_base(pid)}/datasets/{original['id']}/revisions/{revision_one['id']}"
    )
    assert old.status_code == 200
    assert old.json()["cases"][0]["input_sha256"] == first_case_sha
    assert old.json()["input_sha256"] == revision_one["input_sha256"]

    report = _report(owner, pid, run.json()["id"])
    assert report.status_code == 200
    assert report.json()["dataset_revision_id"] == revision_one["id"]
    assert report.json()["revision_no"] == 1
    assert report.json()["revision_input_sha256"] == revision_one["input_sha256"]

    duplicate = _create_revision(
        owner,
        pid,
        original["id"],
        [{"case_key": "q1", "question": "A"}, {"case_key": "q1", "question": "B"}],
    )
    assert duplicate.status_code == 422


def test_result_submission_is_idempotent_and_conflicts(owner):
    pid = owner.new_project()["id"]
    dataset = _retrieval_dataset(owner, pid)
    revision = dataset["revision"]
    run = _create_run(owner, pid, revision["id"], sample_count=2).json()
    payload = {
        "citations": [
            {"source_id": "s1", "quote": "71 percent success rate"}
        ]
    }
    first = _result(owner, pid, run["id"], "q1", **payload)
    assert first.status_code == 200, first.text
    assert first.json()["created"] is True
    first_id = first.json()["result"]["id"]

    same = _result(owner, pid, run["id"], "q1", **payload)
    assert same.status_code == 200, same.text
    assert same.json()["created"] is False
    assert same.json()["result"]["id"] == first_id
    assert same.headers["cache-control"] == "private, no-store"

    changed = _result(
        owner, pid, run["id"], "q1", **{**payload, "latency_ms": 999}
    )
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "agent_eval_result_conflict"

    assert _result(owner, pid, run["id"], "missing").status_code == 404
    assert _finish(owner, pid, run["id"], status="completed").status_code == 200
    assert _result(owner, pid, run["id"], "q2").status_code == 409
    assert _finish(owner, pid, run["id"], status="completed").status_code == 409


def test_retrieval_scoring_is_deterministic_and_marks_unverifiable(owner):
    pid = owner.new_project()["id"]
    dataset = _retrieval_dataset(owner, pid)
    revision = dataset["revision"]
    run = _create_run(owner, pid, revision["id"], sample_count=2).json()

    response = _result(
        owner,
        pid,
        run["id"],
        "q1",
        citations=[
            {"source_id": "s1", "quote": "71 percent success rate"},
            {"source_id": "s1", "quote": "a paraphrase that is absent"},
            {"source_id": "unknown", "quote": "71 percent success rate"},
        ],
        completed=True,
    )
    assert response.status_code == 200, response.text
    answer = _result(
        owner,
        pid,
        run["id"],
        "q2",
        observed_output="I could not find an answer.",
        no_answer_claimed=True,
        completed=True,
    )
    assert answer.status_code == 200, answer.text

    report = _report(owner, pid, run["id"])
    assert report.status_code == 200
    body = report.json()
    assert body["submitted_results"] == 2 and body["missing_results"] == 0
    assert body["no_single_score"] is True

    q1 = next(item for item in body["cases"] if item["case_key"] == "q1")
    assert q1["status"] == "scored"
    assert q1["metrics"]["citation_locatability"] == 2 / 3
    assert q1["metrics"]["quote_verbatim_rate"] == 1 / 3
    assert q1["metrics"]["unsupported_claim_rate"] == 2 / 3
    assert q1["metrics"]["evidence_recall"] == 1.0
    assert q1["metrics"]["numeric_accuracy"] is None
    assert "no_expected_numbers" in q1["unverifiable"]
    assert "no_required_artifacts" in q1["unverifiable"]

    q2 = next(item for item in body["cases"] if item["case_key"] == "q2")
    assert q2["metrics"]["no_answer_accuracy"] == 1.0
    assert "case_is_answerable" in q1["unverifiable"]

    assert _metric(body, "citation_locatability")["value"] == 2 / 3
    assert _metric(body, "evidence_recall")["value"] == 1.0
    assert _metric(body, "no_answer_accuracy")["value"] == 1.0
    assert _metric(body, "no_answer_accuracy")["count"] == 1
    # No single aggregate quality score is emitted.
    assert "quality_score" not in body
    assert "acceptance_probability" not in body


def test_matrix_writing_numeric_tolerance_and_field_checks(owner):
    pid = owner.new_project()["id"]
    cases = [
        {
            "case_key": "m1",
            "outline": "Results",
            "expected_numbers": [
                {"name": "accuracy", "value": 0.71, "tolerance": 0.005},
                {"name": "epochs", "value": 42},
            ],
            "expected_fields": [{"name": "dataset", "value": "v2"}],
        },
        {
            "case_key": "m2",
            "outline": "Results",
            "expected_numbers": [
                {"name": "accuracy", "value": 0.80, "tolerance": 0.001},
                {"name": "epochs", "value": 42},
            ],
            "expected_fields": [{"name": "dataset", "value": "v2"}],
        },
    ]
    dataset = _create_dataset(owner, pid, "Matrix set", "matrix_writing", cases)
    assert dataset.status_code == 201, dataset.text
    revision = dataset.json()["revision"]
    run = _create_run(owner, pid, revision["id"], sample_count=2).json()

    assert (
        _result(
            owner,
            pid,
            run["id"],
            "m1",
            numbers=[
                {"name": "accuracy", "value": 0.713},
                {"name": "epochs", "value": 42},
            ],
            fields=[{"name": "dataset", "value": "v2"}],
        ).status_code
        == 200
    )
    assert (
        _result(
            owner,
            pid,
            run["id"],
            "m2",
            numbers=[
                {"name": "accuracy", "value": 0.70},
                {"name": "epochs", "value": 41},
            ],
            fields=[{"name": "dataset", "value": "v3"}],
        ).status_code
        == 200
    )

    body = _report(owner, pid, run["id"]).json()
    m1 = next(item for item in body["cases"] if item["case_key"] == "m1")
    m2 = next(item for item in body["cases"] if item["case_key"] == "m2")
    assert m1["metrics"]["numeric_accuracy"] == 1.0
    assert m1["metrics"]["field_accuracy"] == 1.0
    assert m2["metrics"]["numeric_accuracy"] == 0.0
    assert m2["metrics"]["field_accuracy"] == 0.0
    assert [check["passed"] for check in m1["numeric_checks"]] == [True, True]
    assert [check["passed"] for check in m2["numeric_checks"]] == [False, False]
    assert _metric(body, "numeric_accuracy")["value"] == 0.5
    assert _metric(body, "field_accuracy")["value"] == 0.5


def test_experiment_repro_budgets_and_artifacts(owner):
    pid = owner.new_project()["id"]
    run = _experiment_run(owner, pid)
    limits = {
        "max_retries": 1,
        "max_tool_errors": 0,
        "max_latency_ms": 1000,
        "max_tokens": 100,
        "max_cost": 0.05,
        "required_artifacts": ["metrics.json"],
    }
    cases = [
        {"case_key": "r1", "experiment_run_ids": [run["id"]], "limits": limits},
        {"case_key": "r2", "experiment_run_ids": [run["id"]], "limits": limits},
    ]
    dataset = _create_dataset(owner, pid, "Budget set", "experiment_repro", cases)
    assert dataset.status_code == 201, dataset.text
    revision = dataset.json()["revision"]
    eval_run = _create_run(owner, pid, revision["id"], sample_count=2).json()

    assert (
        _result(
            owner,
            pid,
            eval_run["id"],
            "r1",
            retries=2,
            tool_errors=1,
            latency_ms=2000,
            tokens=200,
            cost=0.1,
            artifacts=[],
            completed=True,
        ).status_code
        == 200
    )
    assert (
        _result(
            owner,
            pid,
            eval_run["id"],
            "r2",
            retries=0,
            tool_errors=0,
            latency_ms=500,
            tokens=50,
            cost=0.02,
            artifacts=["metrics.json"],
            completed=False,
        ).status_code
        == 200
    )

    body = _report(owner, pid, eval_run["id"]).json()
    r1 = next(item for item in body["cases"] if item["case_key"] == "r1")
    r2 = next(item for item in body["cases"] if item["case_key"] == "r2")
    for name in (
        "tool_errors_within_budget",
        "retries_within_budget",
        "latency_within_budget",
        "tokens_within_budget",
        "cost_within_budget",
        "artifact_presence",
    ):
        assert r1["metrics"][name] == 0.0
    for name in (
        "tool_errors_within_budget",
        "retries_within_budget",
        "latency_within_budget",
        "tokens_within_budget",
        "cost_within_budget",
        "artifact_presence",
    ):
        assert r2["metrics"][name] == 1.0
    assert r1["metrics"]["task_completion_rate"] == 1.0
    assert r2["metrics"]["task_completion_rate"] == 0.0
    assert r1["observed"]["retries"] == 2
    assert body["cost"]["measured_cases"] == 2
    assert body["cost"]["avg_latency_ms"] == 1250.0
    assert body["cost"]["total_tokens"] == 250
    assert abs(body["cost"]["total_cost"] - 0.12) < 1e-9
    assert body["cost"]["total_tool_calls"] == 2
    assert body["cost"]["total_tool_errors"] == 1
    assert body["cost"]["total_retries"] == 2


def test_ppt_meeting_and_agent_flow_checks(owner):
    pid = owner.new_project()["id"]
    meeting = _meeting(owner, pid)
    ppt = _create_dataset(
        owner,
        pid,
        "Meeting set",
        "ppt_meeting",
        [
            {
                "case_key": "p1",
                "meeting_id": meeting["id"],
                "expected_fields": [{"name": "action_items", "value": "2"}],
                "expected_evidence": [],
                "frozen_sources": [],
            }
        ],
    )
    assert ppt.status_code == 201, ppt.text
    ppt_run = _create_run(owner, pid, ppt.json()["revision"]["id"], sample_count=1).json()
    assert (
        _result(
            owner,
            pid,
            ppt_run["id"],
            "p1",
            fields=[{"name": "action_items", "value": "2"}],
            completed=True,
        ).status_code
        == 200
    )

    flow = _create_dataset(
        owner,
        pid,
        "Agent set",
        "agent_flow",
        [
            {
                "case_key": "a1",
                "goal": "Plan and finish the fixed task",
                "limits": {"max_tool_errors": 0},
            }
        ],
    )
    assert flow.status_code == 201, flow.text
    flow_run = _create_run(
        owner, pid, flow.json()["revision"]["id"], sample_count=1, steps=["model_routing"]
    ).json()
    assert (
        _result(
            owner,
            pid,
            flow_run["id"],
            "a1",
            tool_errors=3,
            completed=False,
        ).status_code
        == 200
    )

    ppt_body = _report(owner, pid, ppt_run["id"]).json()
    flow_body = _report(owner, pid, flow_run["id"]).json()
    assert _metric(ppt_body, "field_accuracy")["value"] == 1.0
    assert _metric(ppt_body, "task_completion_rate")["value"] == 1.0
    assert _metric(flow_body, "tool_errors_within_budget")["value"] == 0.0
    assert _metric(flow_body, "task_completion_rate")["value"] == 0.0
    assert flow_body["optimization_steps"] == ["model_routing"]


def test_missing_results_are_unverifiable_and_never_invented(owner):
    pid = owner.new_project()["id"]
    dataset = _retrieval_dataset(owner, pid)
    revision = dataset["revision"]
    run = _create_run(owner, pid, revision["id"], sample_count=2).json()
    assert (
        _result(
            owner,
            pid,
            run["id"],
            "q1",
            citations=[{"source_id": "s1", "quote": "71 percent success rate"}],
        ).status_code
        == 200
    )
    assert _finish(owner, pid, run["id"], status="completed").status_code == 200

    body = _report(owner, pid, run["id"]).json()
    assert body["submitted_results"] == 1
    assert body["missing_results"] == 1
    missing = next(item for item in body["cases"] if item["case_key"] == "q2")
    assert missing["submitted"] is False
    assert missing["status"] == "unverifiable"
    assert missing["observed"] == {}
    assert missing["unverifiable"] == ["result_not_submitted"]
    assert all(value is None for value in missing["metrics"].values())
    completion = _metric(body, "task_completion_rate")
    assert completion["count"] == 1 and completion["value"] == 1.0
    assert completion["unverifiable"] == 1
    assert body["no_single_score"] is True


def test_report_versions_sample_count_and_trace_unavailable(owner):
    pid = owner.new_project()["id"]
    dataset = _retrieval_dataset(owner, pid)
    revision = dataset["revision"]
    run = _create_run(
        owner,
        pid,
        revision["id"],
        sample_count=2,
        steps=["context_trim", "model_routing", "bounded_retry"],
    ).json()
    assert (
        _result(
            owner,
            pid,
            run["id"],
            "q1",
            citations=[{"source_id": "s1", "quote": "71 percent success rate"}],
        ).status_code
        == 200
    )
    response = _report(owner, pid, run["id"])
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["model_name"] == "model-a"
    assert body["prompt_version"] == "prompt-v1"
    assert body["graph_version"] == "graph-v1"
    assert body["tool_versions"] == {"search": "1.0", "writer": "2.0"}
    assert body["optimization_steps"] == [
        "context_trim",
        "model_routing",
        "bounded_retry",
    ]
    assert body["sample_count"] == 2
    assert body["case_count"] == 2
    assert body["dataset_revision_id"] == revision["id"]
    assert body["revision_input_sha256"] == revision["input_sha256"]
    assert body["input_versions"]["dataset_revision_id"] == revision["id"]
    assert set(body["input_versions"]["case_inputs"]) == {"q1", "q2"}
    assert body["trace_export"]["status"] == "configured_not_sent"
    assert body["trace_export"]["uploaded"] is False
    assert body["trace_export"]["reason"] == "adapter_not_configured"
    assert "不上传" in body["trace_export"]["detail"]
    assert body["no_single_score"] is True
    assert any("确定性" in item for item in body["caveats"])
    generated = datetime.fromisoformat(body["generated_at"].replace("Z", "+00:00"))
    assert generated.tzinfo is not None


def test_comparison_improved_when_quality_holds_and_cost_falls(owner):
    pid = owner.new_project()["id"]
    run_ref = _experiment_run(owner, pid)
    dataset = _create_dataset(
        owner,
        pid,
        "Compare set",
        "experiment_repro",
        [
            {
                "case_key": "r1",
                "experiment_run_ids": [run_ref["id"]],
                "expected_numbers": [{"name": "accuracy", "value": 0.9}],
                "limits": {"max_latency_ms": 2000, "max_cost": 0.2},
            }
        ],
    )
    revision = dataset.json()["revision"]
    baseline = _create_run(owner, pid, revision["id"], sample_count=1).json()
    candidate = _create_run(owner, pid, revision["id"], sample_count=1, model="model-b").json()
    for run, latency, cost in ((baseline, 1000, 0.10), (candidate, 500, 0.05)):
        assert (
            _result(
                owner,
                pid,
                run["id"],
                "r1",
                numbers=[{"name": "accuracy", "value": 0.9}],
                latency_ms=latency,
                cost=cost,
                tokens=100,
                completed=True,
            ).status_code
            == 200
        )
    response = owner.client.post(
        f"{_base(pid)}/compare",
        json={"baseline_run_id": baseline["id"], "candidate_run_id": candidate["id"]},
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["verdict"] == "improved"
    assert body["regressions"] == []
    assert body["cost"]["avg_latency_ms"]["delta"] == -500
    assert body["cost"]["total_cost"]["delta"] < 0
    assert body["quality"]["numeric_accuracy"]["delta"] == 0


def test_comparison_quality_regression_blocks_a_cheaper_candidate(owner):
    pid = owner.new_project()["id"]
    dataset = _create_dataset(
        owner,
        pid,
        "Regression set",
        "matrix_writing",
        [
            {
                "case_key": "m1",
                "outline": "Results",
                "expected_numbers": [{"name": "accuracy", "value": 0.9}],
            }
        ],
    )
    revision = dataset.json()["revision"]
    baseline = _create_run(owner, pid, revision["id"], sample_count=1).json()
    candidate = _create_run(owner, pid, revision["id"], sample_count=1).json()
    assert (
        _result(
            owner,
            pid,
            baseline["id"],
            "m1",
            numbers=[{"name": "accuracy", "value": 0.9}],
            latency_ms=1000,
            cost=0.1,
        ).status_code
        == 200
    )
    assert (
        _result(
            owner,
            pid,
            candidate["id"],
            "m1",
            numbers=[{"name": "accuracy", "value": 0.4}],
            latency_ms=100,
            cost=0.01,
        ).status_code
        == 200
    )
    body = owner.client.post(
        f"{_base(pid)}/compare",
        json={"baseline_run_id": baseline["id"], "candidate_run_id": candidate["id"]},
    ).json()
    assert body["verdict"] == "quality_regressed"
    assert body["regressions"] == ["numeric_accuracy"]
    assert body["quality"]["numeric_accuracy"]["delta"] == -1.0


def test_comparison_no_quality_gain_and_inconclusive(owner):
    pid = owner.new_project()["id"]
    dataset = _create_dataset(
        owner,
        pid,
        "Inconclusive set",
        "matrix_writing",
        [
            {
                "case_key": "m1",
                "outline": "Results",
                "expected_numbers": [{"name": "accuracy", "value": 0.9}],
            }
        ],
    )
    revision = dataset.json()["revision"]
    baseline = _create_run(owner, pid, revision["id"], sample_count=1).json()
    candidate = _create_run(owner, pid, revision["id"], sample_count=1).json()
    for run in (baseline, candidate):
        assert (
            _result(
                owner,
                pid,
                run["id"],
                "m1",
                numbers=[{"name": "accuracy", "value": 0.9}],
                latency_ms=1000,
                cost=0.1,
            ).status_code
            == 200
        )
    same = owner.client.post(
        f"{_base(pid)}/compare",
        json={"baseline_run_id": baseline["id"], "candidate_run_id": candidate["id"]},
    ).json()
    assert same["verdict"] == "no_quality_gain"

    empty_a = _create_run(owner, pid, revision["id"], sample_count=1).json()
    empty_b = _create_run(owner, pid, revision["id"], sample_count=1).json()
    inconclusive = owner.client.post(
        f"{_base(pid)}/compare",
        json={"baseline_run_id": empty_a["id"], "candidate_run_id": empty_b["id"]},
    )
    assert inconclusive.status_code == 200, inconclusive.text
    assert inconclusive.json()["verdict"] == "inconclusive"

    only_one = _create_run(owner, pid, revision["id"], sample_count=1).json()
    assert (
        _result(
            owner, pid, only_one["id"], "m1", numbers=[{"name": "accuracy", "value": 0.9}]
        ).status_code
        == 200
    )
    mismatch = owner.client.post(
        f"{_base(pid)}/compare",
        json={"baseline_run_id": only_one["id"], "candidate_run_id": empty_a["id"]},
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "agent_eval_not_comparable"

    # Sample count must equal the frozen case count when the run is created.
    bad_run = _create_run(owner, pid, revision["id"], sample_count=2)
    assert bad_run.status_code == 422
    assert bad_run.json()["error"]["code"] == "agent_eval_sample_mismatch"

    # Different revisions are never compared, even if case keys happen to match.
    revision_two = _create_revision(
        owner,
        pid,
        dataset.json()["id"],
        [
            {
                "case_key": "m1",
                "outline": "Results changed",
                "expected_numbers": [{"name": "accuracy", "value": 0.9}],
            }
        ],
    ).json()
    other = _create_run(owner, pid, revision_two["id"], sample_count=1).json()
    cross_revision = owner.client.post(
        f"{_base(pid)}/compare",
        json={"baseline_run_id": baseline["id"], "candidate_run_id": other["id"]},
    )
    assert cross_revision.status_code == 422
    assert cross_revision.json()["error"]["code"] == "agent_eval_not_comparable"


def test_run_and_result_permissions(owner, outsider):
    pid = owner.new_project()["id"]
    viewer = add_member(owner, "viewer")
    dataset = _retrieval_dataset(owner, pid)
    revision = dataset["revision"]
    run = _create_run(owner, pid, revision["id"], sample_count=2).json()

    assert viewer.client.get(_base(pid) + "/runs").status_code == 200
    assert viewer.client.get(f"{_base(pid)}/runs/{run['id']}").status_code == 200
    assert viewer.client.get(f"{_base(pid)}/runs/{run['id']}/report").status_code == 200
    assert outsider.client.get(f"{_base(pid)}/runs/{run['id']}").status_code == 404
    assert _result(viewer, pid, run["id"], "q1").status_code == 403
    assert _result(outsider, pid, run["id"], "q1").status_code == 404
    assert viewer.client.post(
        f"{_base(pid)}/compare",
        json={"baseline_run_id": run["id"], "candidate_run_id": run["id"]},
    ).status_code == 200
    assert outsider.client.post(
        f"{_base(pid)}/compare",
        json={"baseline_run_id": run["id"], "candidate_run_id": run["id"]},
    ).status_code == 404


# --- hardening: CJK, malformed payloads, concurrency, bounds and failure states ----------


def test_cjk_case_keys_values_and_questions_are_deterministic(owner):
    pid = owner.new_project()["id"]
    cases = [
        {
            "case_key": "问题一",
            "question": "Orion 试验在验证中的成功率是多少？",
            "frozen_sources": [
                {"source_id": "来源一", "text": "Orion 试验在验证中达到 71% 的成功率。"}
            ],
            "expected_evidence": [{"source_id": "来源一", "quote": "71% 的成功率"}],
            "expected_fields": [{"name": "结论", "value": "成功"}],
        }
    ]
    created = _create_dataset(owner, pid, "中文检索集", "retrieval_qa", cases)
    assert created.status_code == 201, created.text
    revision = created.json()["revision"]
    assert revision["cases"][0]["case_key"] == "问题一"
    assert revision["cases"][0]["input"]["question"].startswith("Orion")
    assert len(revision["input_sha256"]) == 64

    # The same frozen content in a separately named dataset produces the same revision hash.
    again = _create_dataset(owner, pid, "中文检索集二", "retrieval_qa", cases)
    assert again.status_code == 201, again.text
    assert again.json()["revision"]["input_sha256"] == revision["input_sha256"]

    run = _create_run(owner, pid, revision["id"], sample_count=1).json()
    submitted = _result(
        owner,
        pid,
        run["id"],
        "问题一",
        citations=[{"source_id": "来源一", "quote": "71% 的成功率"}],
        fields=[{"name": "结论", "value": "成功"}],
        observed_output="结论：成功。",
    )
    assert submitted.status_code == 200, submitted.text

    body = _report(owner, pid, run["id"]).json()
    scored = body["cases"][0]
    assert scored["case_key"] == "问题一"
    assert scored["metrics"]["citation_locatability"] == 1.0
    assert scored["metrics"]["quote_verbatim_rate"] == 1.0
    assert scored["metrics"]["evidence_recall"] == 1.0
    assert scored["metrics"]["field_accuracy"] == 1.0
    assert scored["observed"]["observed_output_chars"] == len("结论：成功。")


def test_malformed_result_payloads_are_rejected_without_partial_scores(owner):
    pid = owner.new_project()["id"]
    dataset = _retrieval_dataset(owner, pid)
    revision = dataset["revision"]
    run = _create_run(owner, pid, revision["id"], sample_count=2).json()

    bad_payloads = [
        _result_body("q1", citations={"source_id": "s1", "quote": "71 percent success rate"}),
        _result_body("q1", citations=[{"source_id": 7, "quote": "71 percent success rate"}]),
        _result_body("q1", numbers=[{"name": "accuracy", "value": "high"}]),
        _result_body("q1", observed_output="x" * 20_001),
        _result_body("q1", cost=-1),
        _result_body("q1", unexpected="extra field"),
        _result_body("bad key", citations=[]),
    ]
    for payload in bad_payloads:
        response = owner.client.post(f"{_base(pid)}/runs/{run['id']}/results", json=payload)
        assert response.status_code == 422, (payload, response.text)

    listed = owner.client.get(f"{_base(pid)}/runs/{run['id']}/results")
    assert listed.status_code == 200
    assert listed.json() == []
    body = _report(owner, pid, run["id"]).json()
    assert body["submitted_results"] == 0
    assert body["missing_results"] == 2
    assert all(item["metrics"]["task_completion_rate"] is None for item in body["cases"])

    # A well-formed retry after the rejected attempts is still accepted and idempotent.
    valid = _result_body("q1", citations=[{"source_id": "s1", "quote": "71 percent success rate"}])
    first = owner.client.post(f"{_base(pid)}/runs/{run['id']}/results", json=valid)
    assert first.status_code == 200 and first.json()["created"] is True
    retry = owner.client.post(f"{_base(pid)}/runs/{run['id']}/results", json=valid)
    assert retry.status_code == 200 and retry.json()["created"] is False
    assert retry.json()["result"]["id"] == first.json()["result"]["id"]


def test_result_retry_is_idempotent_under_concurrency(owner):
    pid = owner.new_project()["id"]
    dataset = _retrieval_dataset(owner, pid)
    revision = dataset["revision"]
    run = _create_run(owner, pid, revision["id"], sample_count=2).json()
    payload = _result_body(
        "q1", citations=[{"source_id": "s1", "quote": "71 percent success rate"}]
    )

    def submit(_):
        return owner.client.post(f"{_base(pid)}/runs/{run['id']}/results", json=payload)

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(submit, range(4)))
    assert [item.status_code for item in responses] == [200, 200, 200, 200]
    assert sum(1 for item in responses if item.json()["created"]) == 1
    assert len({item.json()["result"]["id"] for item in responses}) == 1

    listed = owner.client.get(f"{_base(pid)}/runs/{run['id']}/results").json()
    assert len(listed) == 1

    # A concurrent different payload for the same case yields one row and one 409.
    different = [
        _result_body("q2", completed=True),
        _result_body("q2", completed=False),
    ]

    def submit_different(body):
        return owner.client.post(f"{_base(pid)}/runs/{run['id']}/results", json=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        raced = list(pool.map(submit_different, different))
    assert sorted(item.status_code for item in raced) == [200, 409]
    conflict = next(item for item in raced if item.status_code == 409)
    assert conflict.json()["error"]["code"] == "agent_eval_result_conflict"


def test_all_failed_cases_and_failed_runs_are_inconclusive(owner):
    pid = owner.new_project()["id"]
    dataset = _create_dataset(
        owner,
        pid,
        "Failure comparison",
        "matrix_writing",
        [
            {
                "case_key": "m1",
                "outline": "Results",
                "expected_numbers": [{"name": "accuracy", "value": 0.9}],
            }
        ],
    )
    revision = dataset.json()["revision"]
    baseline = _create_run(owner, pid, revision["id"], sample_count=1).json()
    candidate = _create_run(owner, pid, revision["id"], sample_count=1).json()
    for run, latency, cost in ((baseline, 1000, 0.10), (candidate, 100, 0.01)):
        assert (
            _result(
                owner,
                pid,
                run["id"],
                "m1",
                numbers=[{"name": "accuracy", "value": 0.9}],
                latency_ms=latency,
                cost=cost,
                completed=False,
            ).status_code
            == 200
        )
    # Cost fell, but every case explicitly failed: this is not a quality win.
    body = owner.client.post(
        f"{_base(pid)}/compare",
        json={"baseline_run_id": baseline["id"], "candidate_run_id": candidate["id"]},
    ).json()
    assert body["verdict"] == "inconclusive"
    assert "未完成" in body["reason_zh"]

    failed = _create_run(owner, pid, revision["id"], sample_count=1).json()
    healthy = _create_run(owner, pid, revision["id"], sample_count=1).json()
    for run in (failed, healthy):
        assert (
            _result(
                owner, pid, run["id"], "m1", numbers=[{"name": "accuracy", "value": 0.9}]
            ).status_code
            == 200
        )
    assert (
        _finish(owner, pid, failed["id"], status="failed", error_code="timeout").status_code
        == 200
    )
    failed_body = owner.client.post(
        f"{_base(pid)}/compare",
        json={"baseline_run_id": failed["id"], "candidate_run_id": healthy["id"]},
    ).json()
    assert failed_body["verdict"] == "inconclusive"
    assert "failed/unavailable" in failed_body["reason_zh"]
    failed_report = _report(owner, pid, failed["id"]).json()
    assert failed_report["status"] == "failed"
    assert failed_report["input_versions"]["run_error_code"] == "timeout"


def test_large_dataset_and_partial_submission_are_bounded(owner):
    pid = owner.new_project()["id"]
    cases = [
        {"case_key": f"c{index}", "goal": f"目标 {index}"} for index in range(100)
    ]
    created = _create_dataset(owner, pid, "Large agent set", "agent_flow", cases)
    assert created.status_code == 201, created.text
    revision = created.json()["revision"]
    assert revision["case_count"] == 100
    assert len(revision["cases"]) == 100
    run = _create_run(owner, pid, revision["id"], sample_count=100).json()

    for index in range(3):
        assert _result(owner, pid, run["id"], f"c{index}").status_code == 200

    body = _report(owner, pid, run["id"]).json()
    assert body["case_count"] == 100
    assert body["submitted_results"] == 3
    assert body["missing_results"] == 97
    assert len(body["cases"]) == 100
    missing = [item for item in body["cases"] if not item["submitted"]]
    assert len(missing) == 97
    assert all(item["status"] == "unverifiable" for item in missing)
    assert all(
        item["unverifiable"] == ["result_not_submitted"] for item in missing
    )


def _pure_case():
    return {
        "case_key": "案例一",
        "input_sha256": "a" * 64,
        "no_answer": False,
        "frozen_sources": [{"source_id": "来源", "text": "甲乙丙丁"}],
        "expected_evidence": [{"source_id": "来源", "quote": "甲乙"}],
        "expected_numbers": [{"name": "准确率", "value": 0.5, "tolerance": 0.01}],
        "expected_fields": [{"name": "数据集", "value": "版本二"}],
        "limits": {"max_latency_ms": 100},
    }


def _pure_result(**overrides):
    body = {
        "citations": [{"source_id": "来源", "quote": "甲乙"}],
        "numbers": [{"name": "准确率", "value": 0.505}],
        "fields": [{"name": "数据集", "value": "版本二"}],
        "artifacts": [],
        "completed": True,
        "no_answer_claimed": False,
        "tool_calls": 1,
        "tool_errors": 0,
        "retries": 0,
        "latency_ms": 50,
        "tokens": 3,
        "cost": 0.01,
    }
    body.update(overrides)
    return body


def test_scoring_bounds_large_inputs_and_names_truncation():
    case = _pure_case()
    result = _pure_result(
        citations=[{"source_id": "来源", "quote": "甲乙"}] * 120,
        observed_output="乙" * 25_050,
    )
    score = agent_eval.score_case(case, result)
    assert score["status"] == "scored"
    assert score["metrics"]["citation_locatability"] == 1.0
    assert score["metrics"]["numeric_accuracy"] == 1.0
    assert score["metrics"]["field_accuracy"] == 1.0
    assert f"citations_max_{agent_eval.MAX_CITATIONS}" in score["unverifiable"]
    assert (
        f"observed_output_max_{agent_eval.MAX_OBSERVED_OUTPUT_CHARS}"
        in score["unverifiable"]
    )
    assert score["observed"]["observed_output_chars"] == 25_050
    assert score["observed"]["observed_output_truncated"] is True
    assert score["observed"]["truncated"]

    metrics, cost = agent_eval.aggregate([score] * 105, [_pure_result()] * 105)
    assert cost["measured_cases"] == agent_eval.MAX_CASES
    assert cost["truncated_results"] == 5
    assert metrics[0]["count"] == agent_eval.MAX_CASES


def test_malformed_pure_payloads_are_invalid_without_crashing():
    case = _pure_case()
    bad = agent_eval.score_case(
        case,
        {
            "citations": "not-a-list",
            "numbers": [{"name": "准确率", "value": "高"}],
            "completed": True,
        },
    )
    assert bad["submitted"] is True
    assert bad["status"] == "unverifiable"
    assert all(value is None for value in bad["metrics"].values())
    assert "invalid_result_payload" in bad["unverifiable"]
    assert "invalid_citations_type" in bad["unverifiable"]
    assert "invalid_numbers_entry_0" in bad["unverifiable"]

    non_dict = agent_eval.score_case(case, ["not", "a", "mapping"])
    assert non_dict["status"] == "unverifiable"
    assert "invalid_result_payload_type" in non_dict["unverifiable"]

    with_extra = agent_eval.score_case(case, _pure_result(unexpected_field="x"))
    assert with_extra["status"] == "scored"
    assert "ignored_extra_result_fields" in with_extra["unverifiable"]
    assert with_extra["observed"]["ignored_extra_fields"] == ["unexpected_field"]

    _, cost = agent_eval.aggregate([with_extra], [{"latency_ms": "slow"}, 7, None])
    assert cost["measured_cases"] == 0
    assert cost["invalid_result_payloads"] == 2
    assert cost["avg_latency_ms"] is None


def test_comparison_diagnostics_for_zero_sample_all_failed_and_malformed():
    failed_cases = [{"submitted": True, "observed": {"completed": False}}]
    metrics = [{"name": "task_completion_rate", "value": 0.0}]
    cost = {"measured_cases": 1, "avg_latency_ms": 1000, "total_cost": 0.1}
    cheap = {"measured_cases": 1, "avg_latency_ms": 100, "total_cost": 0.01}

    verdict = agent_eval.compare(
        metrics,
        cost,
        metrics,
        cheap,
        baseline_cases=failed_cases,
        candidate_cases=failed_cases,
    )
    assert verdict["verdict"] == "inconclusive"
    assert verdict["diagnostics"]["all_cases_failed"] is True

    zero = agent_eval.compare([], {"measured_cases": 0}, [], {"measured_cases": 0})
    assert zero["verdict"] == "inconclusive"
    assert zero["diagnostics"]["zero_sample"] is True

    run_failed = agent_eval.compare(
        metrics,
        cost,
        metrics,
        cheap,
        baseline_status="failed",
        candidate_status="completed",
    )
    assert run_failed["verdict"] == "inconclusive"
    assert run_failed["diagnostics"]["baseline_status"] == "failed"

    malformed = agent_eval.compare(
        [{"name": "task_completion_rate", "value": "not-a-number"}],
        {"measured_cases": 1},
        [{"name": "task_completion_rate", "value": None}],
        {"measured_cases": 1},
    )
    assert malformed["verdict"] == "inconclusive"
    assert malformed["comparable_quality_metrics"] == 0


def test_trace_export_receives_the_assembled_report_and_compare(owner, monkeypatch):
    """AUDIT-09: the adapter must upload the report content, not an empty envelope."""
    from researchos import agent_eval

    captured: list[dict] = []

    def spy(settings, report=None, artifacts=None):
        captured.append(report)
        return {
            "adapter": "",
            "status": "configured_not_sent",
            "state": "configured_not_sent",
            "uploaded": False,
            "detail": "本次评测不上传任何轨迹。",
            "reason": "adapter_not_configured",
        }

    monkeypatch.setattr(agent_eval, "trace_export_state", spy)
    pid = owner.new_project()["id"]
    dataset = _retrieval_dataset(owner, pid)
    revision = dataset["revision"]
    run = _create_run(owner, pid, revision["id"], sample_count=2).json()
    assert (
        _result(
            owner,
            pid,
            run["id"],
            "q1",
            citations=[{"source_id": "s1", "quote": "71 percent success rate"}],
        ).status_code
        == 200
    )
    body = _report(owner, pid, run["id"]).json()
    assert body["trace_export"]["status"] == "configured_not_sent"
    assert captured, "the exporter was never called"
    payload = captured[0]
    assert payload["run_id"] == run["id"]
    assert payload["dataset_revision_id"] == revision["id"]
    assert payload["cases"], "the exported report has no cases"
    assert "trace_export" not in payload

    # The revision freezes two cases, so a run must declare sample_count=2; each run may
    # still submit only the shared subset that comparison requires.
    baseline = _create_run(owner, pid, revision["id"], sample_count=2).json()
    candidate = _create_run(owner, pid, revision["id"], sample_count=2).json()
    for item, latency, cost in ((baseline, 1000, 0.2), (candidate, 900, 0.1)):
        assert (
            _result(
                owner,
                pid,
                item["id"],
                "q1",
                citations=[{"source_id": "s1", "quote": "71 percent success rate"}],
                latency_ms=latency,
                cost=cost,
            ).status_code
            == 200
        )
    compared = owner.client.post(
        f"{_base(pid)}/compare",
        json={"baseline_run_id": baseline["id"], "candidate_run_id": candidate["id"]},
    )
    assert compared.status_code == 200, compared.text
    compare_payload = captured[-1]
    assert compare_payload["baseline_run_id"] == baseline["id"]
    assert compare_payload["candidate_run_id"] == candidate["id"]
    assert "trace_export" not in compare_payload
