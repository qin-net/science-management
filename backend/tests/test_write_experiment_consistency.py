"""WRITE-10: version-bound manuscript/experiment consistency reports.

Real PostgreSQL and the local fake language model. The report is recomputed on every request
from immutable versions and runs: these tests read it twice to prove stable IDs and no stored
findings. Deterministic rules cover ordering claims, comparison operators, whole tables,
cross-section numbers and figure/table numbering; the optional model pass must quote the named
section verbatim or its finding is dropped and counted.
"""

import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import text

from researchos.db import get_engine
from researchos.manuscript_experiment import (
    MAX_CLAIMS,
    MAX_RUNS,
    MAX_TABLES,
    Metric,
    Run,
    assess,
)
from tests.conftest import Account, add_member
from tests.fake_model import message_reply
from tests.test_ask import calls_in_db


def create_question(owner: Account, project_id: str) -> str:
    response = owner.client.post(
        f"/api/v1/projects/{project_id}/research-questions",
        json={"question": "Do the manuscript numbers match the runs?"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def save_manuscript(
    owner: Account,
    project_id: str,
    question_id: str,
    *,
    title: str = "结果章节",
    outline: str = "",
    draft: str = "",
    expected_version: int = 0,
) -> dict:
    response = owner.client.put(
        f"/api/v1/projects/{project_id}/research-questions/{question_id}/manuscript",
        json={
            "title": title,
            "outline": outline,
            "draft": draft,
            "citations": [],
            "expected_version": expected_version,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def record_run(
    owner: Account,
    project_id: str,
    *,
    title: str,
    metrics: list[dict],
    dataset: str = "eval-v1",
    outcome: str = "completed",
) -> dict:
    response = owner.client.post(
        f"/api/v1/projects/{project_id}/experiment-runs",
        json={
            "title": title,
            "commit": "a" * 40,
            "dataset_version": dataset,
            "environment": "CPU · Python 3.12",
            "seed": 0,
            "parameters": "batch=4",
            "result": "observed",
            "outcome": outcome,
            "metrics": metrics,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def get_report(account: Account, project_id: str, manuscript_id: str, **params):
    return account.client.get(
        f"/api/v1/projects/{project_id}/manuscripts/{manuscript_id}/experiment-consistency",
        params=params or None,
    )


def post_report(
    account: Account,
    project_id: str,
    manuscript_id: str,
    *,
    version: int | None,
    include_model: bool = False,
):
    return account.client.post(
        f"/api/v1/projects/{project_id}/manuscripts/{manuscript_id}/experiment-consistency",
        json={"version": version, "include_model": include_model},
    )


def findings(report: dict, *, type_: str | None = None, category: str | None = None,
             status: str | None = None, source: str | None = None) -> list[dict]:
    output = report["findings"]
    if type_ is not None:
        output = [item for item in output if item["type"] == type_]
    if category is not None:
        output = [item for item in output if item["category"] == category]
    if status is not None:
        output = [item for item in output if item["status"] == status]
    if source is not None:
        output = [item for item in output if item["source"] == source]
    return output


def metric(name: str, value: float, unit: str = "") -> dict:
    return {"name": name, "value": value, "unit": unit}


def project_with_manuscript(owner: Account, *, outline: str = "", draft: str = "",
                            title: str = "结果章节") -> dict:
    project = owner.new_project()
    project_id = project["id"]
    question_id = create_question(owner, project_id)
    saved = save_manuscript(
        owner, project_id, question_id, title=title, outline=outline, draft=draft
    )
    return {
        "project": project,
        "project_id": project_id,
        "question_id": question_id,
        "saved": saved,
        "manuscript_id": saved["manuscript_id"],
    }


# --- W1: permissions, isolation, headers, UTC ----------------------------------------


def test_w1_permissions_archived_private_headers_and_utc(owner: Account, outsider: Account):
    fixture = project_with_manuscript(owner, draft="# 结果\n准确率 87.5%。")
    project_id, manuscript_id = fixture["project_id"], fixture["manuscript_id"]
    record_run(owner, project_id, title="Ours", metrics=[metric("准确率", 87.5, "%")])

    viewer = add_member(owner, "viewer")
    response = get_report(viewer, project_id, manuscript_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert response.headers["cache-control"] == "private, no-store"
    generated = datetime.fromisoformat(body["generated_at"].replace("Z", "+00:00"))
    assert generated.tzinfo == UTC
    assert body["confirmation"]["mode"] == "client_local"
    assert body["confirmation"]["server_persisted"] is False
    assert all(item["confirmation_status"] == "pending" for item in body["findings"])

    assert get_report(outsider, project_id, manuscript_id).status_code == 404
    assert get_report(owner, str(uuid.uuid4()), manuscript_id).status_code == 404

    other = project_with_manuscript(owner, draft="# 结果\n准确率 87.5%。")
    crossed = get_report(owner, project_id, other["manuscript_id"])
    assert crossed.status_code == 404

    archived = owner.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"expected_version": fixture["project"]["version"], "status": "archived"},
    )
    assert archived.status_code == 200, archived.text
    still_readable = get_report(viewer, project_id, manuscript_id)
    assert still_readable.status_code == 200
    assert still_readable.headers["cache-control"] == "private, no-store"


# --- W2/W3: ordering relations and comparison operators -----------------------------


def test_w2_w3_ordering_and_comparison_operators(owner: Account):
    draft = (
        "# 结果\n"
        "我们的准确率高于基线。\n"
        "我们的准确率 > 80%。\n"
        "F1 > 0.8。\n"
        "F1 < 0.7。\n"
        "F1 ≈ 0.81。\n"
        "F1 介于 0.8 和 0.85 之间。\n"
    )
    fixture = project_with_manuscript(owner, draft=draft)
    project_id, manuscript_id = fixture["project_id"], fixture["manuscript_id"]
    record_run(
        owner, project_id, title="Ours",
        metrics=[metric("准确率", 87.5, "%"), metric("F1", 0.81)],
    )
    record_run(owner, project_id, title="Baseline", metrics=[metric("准确率", 82.0, "%")])

    response = get_report(owner, project_id, manuscript_id)
    assert response.status_code == 200, response.text
    body = response.json()
    numeric = findings(body, category="numeric")
    assert len(numeric) == 6

    ordering = [item for item in numeric if item["claim"]["left_label"]]
    assert len(ordering) == 1
    assert ordering[0]["status"] == "match"
    assert ordering[0]["claim"]["operator"] == "greater"
    assert {item["method"] for item in ordering[0]["recorded"]} == {"Ours", "Baseline"}

    by_operator = {}
    for item in numeric:
        if item["claim"]["left_label"] is None:
            by_operator[(item["claim"]["operator"], item["claim"]["value"])] = item
    assert by_operator[(">", 80.0)]["status"] == "match"
    assert by_operator[(">", 0.8)]["status"] == "match"
    assert by_operator[("<", 0.7)]["status"] == "mismatch"
    assert by_operator[("approx", 0.81)]["status"] == "match"
    assert by_operator[("between", 0.8)]["status"] == "match"


def test_w3_unknown_direction_is_unverifiable(owner: Account):
    fixture = project_with_manuscript(owner, draft="# 结果\n我们的误差优于基线。")
    project_id, manuscript_id = fixture["project_id"], fixture["manuscript_id"]
    record_run(owner, project_id, title="Ours", metrics=[metric("误差", 0.2)])
    record_run(owner, project_id, title="Baseline", metrics=[metric("误差", 0.3)])

    # "误差/error" resolves to lower-is-better, so this is comparable. Use a neutral name
    # that registers the metric but gives no direction.
    neutral = project_with_manuscript(owner, draft="# 结果\n我们的指标值优于基线。")
    record_run(owner, neutral["project_id"], title="Ours", metrics=[metric("指标值", 0.2)])
    record_run(owner, neutral["project_id"], title="Baseline", metrics=[metric("指标值", 0.3)])
    response = get_report(owner, neutral["project_id"], neutral["manuscript_id"])
    assert response.status_code == 200, response.text
    item = findings(response.json(), category="numeric")[0]
    assert item["status"] == "unverifiable"
    assert "direction_ambiguous" in item["reasons"]

    # The lower-is-better direction is checked, not guessed.
    response = get_report(owner, project_id, manuscript_id)
    assert response.status_code == 200, response.text
    assert findings(response.json(), category="numeric")[0]["status"] == "match"


def test_w3_range_approx_and_between_rounding(owner: Account):
    draft = (
        "# 结果\n"
        "准确率 80 到 90。\n"
        "准确率约等于 80。\n"
        "F1 介于 0.8 和 0.85 之间。\n"
    )
    fixture = project_with_manuscript(owner, draft=draft)
    record_run(
        owner,
        fixture["project_id"],
        title="Ours",
        metrics=[metric("准确率", 80.0, "%"), metric("F1", 0.8549)],
    )
    response = get_report(owner, fixture["project_id"], fixture["manuscript_id"])
    assert response.status_code == 200, response.text
    numeric = findings(response.json(), category="numeric")
    assert len(numeric) == 3
    by_claim = {
        (item["claim"]["operator"], item["claim"]["value"]): item for item in numeric
    }

    ranged = by_claim[("between", 80.0)]
    assert ranged["claim"]["value_end"] == 90.0
    assert ranged["claim"]["precision"] == 0
    assert ranged["status"] == "match"

    approximate = by_claim[("approx", 80.0)]
    assert approximate["status"] == "match"

    # 0.8549 rounds to 0.85 at the claim's two decimal places and is inside the range.
    boundary = by_claim[("between", 0.8)]
    assert boundary["claim"]["value_end"] == 0.85
    assert boundary["claim"]["precision"] == 2
    assert boundary["status"] == "match"


def test_w4_ordering_with_ambiguous_method_is_unverifiable(owner: Account):
    draft = "# 结果\n准确率优于上一版。\nOurs 准确率优于 Ours。\n"
    fixture = project_with_manuscript(owner, draft=draft)
    record_run(owner, fixture["project_id"], title="Ours", metrics=[metric("准确率", 87.5, "%")])
    response = get_report(owner, fixture["project_id"], fixture["manuscript_id"])
    assert response.status_code == 200, response.text
    numeric = findings(response.json(), category="numeric")
    assert len(numeric) == 2
    assert all(item["status"] == "unverifiable" for item in numeric)
    assert all("method_ambiguous" in item["reasons"] for item in numeric)
    assert {item["claim"]["operator"] for item in numeric} == {"better"}


# --- W4: ambiguity is never guessed -------------------------------------------------


def test_w4_ambiguous_dataset_and_method_are_unverified(owner: Account):
    fixture = project_with_manuscript(owner, draft="# 结果\n准确率 85.0%。")
    project_id, manuscript_id = fixture["project_id"], fixture["manuscript_id"]
    record_run(
        owner, project_id, title="Ours", dataset="eval-v1",
        metrics=[metric("准确率", 80.0, "%")],
    )
    record_run(
        owner, project_id, title="Ours", dataset="eval-v2",
        metrics=[metric("准确率", 90.0, "%")],
    )
    response = get_report(owner, project_id, manuscript_id)
    assert response.status_code == 200, response.text
    item = findings(response.json(), category="numeric")[0]
    assert item["status"] == "unverifiable"
    assert "dataset_ambiguous" in item["reasons"]
    assert len(item["recorded"]) == 2
    assert item["recorded"][0]["value"] != item["recorded"][1]["value"]

    method_fixture = project_with_manuscript(owner, draft="# 结果\n准确率 87.5%。")
    method_project = method_fixture["project_id"]
    record_run(owner, method_project, title="Ours", metrics=[metric("准确率", 87.5, "%")])
    record_run(owner, method_project, title="Baseline", metrics=[metric("准确率", 82.0, "%")])
    response = get_report(owner, method_project, method_fixture["manuscript_id"])
    assert response.status_code == 200, response.text
    item = findings(response.json(), category="numeric")[0]
    assert item["status"] == "unverifiable"
    assert "method_ambiguous" in item["reasons"]


# --- W5/W6: whole-table cells and declared sorting ----------------------------------


def test_w5_w6_table_cells_units_columns_rows_and_sorting(owner: Account):
    draft = (
        "# 结果\n"
        "表 1：按准确率降序\n"
        "| 方法 | 准确率 (%) | 未登记指标 |\n"
        "| --- | --- | --- |\n"
        "| Baseline | 82.0 | 1.0 |\n"
        "| Ours | 90.0 | 2.0 |\n"
    )
    fixture = project_with_manuscript(owner, draft=draft)
    project_id, manuscript_id = fixture["project_id"], fixture["manuscript_id"]
    record_run(
        owner, project_id, title="Ours",
        metrics=[metric("准确率", 87.5, "%"), metric("F1", 0.81)],
    )
    record_run(
        owner, project_id, title="Baseline",
        metrics=[metric("准确率", 82.0, "%"), metric("F1", 0.74)],
    )
    response = get_report(owner, project_id, manuscript_id)
    assert response.status_code == 200, response.text
    body = response.json()

    cells = findings(body, type_="table_cell")
    assert len(cells) == 1
    cell = cells[0]
    assert cell["status"] == "mismatch"
    assert cell["table"]["row"] == 2
    assert cell["table"]["column"] == 1
    assert cell["table"]["row_label"] == "Ours"
    assert "准确率" in cell["table"]["column_label"]
    assert "value_mismatch" in cell["reasons"]

    columns = findings(body, type_="table_column")
    assert len(columns) == 1
    assert "column_not_registered" in columns[0]["reasons"]

    sorting = findings(body, type_="table_sorting")
    assert any(item["status"] == "mismatch" for item in sorting)
    assert any("sorting_mismatch" in item["reasons"] for item in sorting)
    assert body["tables"][0]["cells_checked"] == 2
    assert body["tables"][0]["mismatches"] >= 3


def test_w5_unregistered_row_is_unverifiable(owner: Account):
    draft = (
        "# 结果\n"
        "| 方法 | 准确率 (%) |\n"
        "| --- | --- |\n"
        "| Mystery | 87.5 |\n"
    )
    fixture = project_with_manuscript(owner, draft=draft)
    record_run(owner, fixture["project_id"], title="Ours", metrics=[metric("准确率", 87.5, "%")])
    response = get_report(owner, fixture["project_id"], fixture["manuscript_id"])
    assert response.status_code == 200, response.text
    rows = findings(response.json(), type_="table_row")
    assert len(rows) == 1
    assert rows[0]["status"] == "unverifiable"
    assert "row_not_registered" in rows[0]["reasons"]


# --- W7/W8: cross-section numbers and figure/table numbering ------------------------


def test_w7_w8_cross_section_and_numbering(owner: Account):
    outline = "# 摘要\n准确率 87.5%。"
    draft = (
        "# 结果\n"
        "准确率 90.0%。\n"
        "正文引用了图 4。\n"
        "图 1：系统架构\n"
        "图 1：重复标题\n"
        "图 3：结果\n"
    )
    fixture = project_with_manuscript(owner, outline=outline, draft=draft)
    project_id, manuscript_id = fixture["project_id"], fixture["manuscript_id"]
    record_run(owner, project_id, title="Ours", metrics=[metric("准确率", 87.5, "%")])

    response = get_report(owner, project_id, manuscript_id)
    assert response.status_code == 200, response.text
    body = response.json()

    cross = findings(body, type_="cross_section_number")
    assert len(cross) == 1
    assert cross[0]["status"] == "mismatch"
    assert cross[0]["severity"] == "high"
    assert cross[0]["location"]["canonical_section"] == "results"
    assert len(cross[0]["evidence"]) == 2
    assert {item["section"] for item in cross[0]["evidence"]} == {"outline", "draft"}

    numbering = findings(body, type_="figure_table_numbering")
    reasons = {reason for item in numbering for reason in item["reasons"]}
    assert "missing_caption" in reasons
    assert "duplicate_caption" in reasons
    assert "numbering_gap" in reasons
    assert all(item["category"] == "numbering" for item in numbering)


# --- W9: model evidence is verified and invalid findings are dropped ----------------


def test_w9_model_evidence_is_verified_and_dropped(owner: Account, model_api):
    quote = "我们的准确率明显高于基线"
    draft = f"# 结果\n{quote}，但表格中的数值更低。\n准确率 87.5%。"
    fixture = project_with_manuscript(owner, draft=draft)
    project_id, manuscript_id = fixture["project_id"], fixture["manuscript_id"]
    record_run(owner, project_id, title="Ours", metrics=[metric("准确率", 87.5, "%")])
    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "findings": [
                        {
                            "category": "qualitative_inconsistency",
                            "severity": "high",
                            "reason": "正文声称更高，但表格数值更低。",
                            "suggested_fix": "改写这句话或补充对应实验。",
                            "section_id": "draft",
                            "section_title": "草稿",
                            "quote": quote,
                        },
                        {
                            "category": "qualitative_inconsistency",
                            "severity": "medium",
                            "reason": "伪造引文",
                            "suggested_fix": "不存在",
                            "section_id": "draft",
                            "section_title": "草稿",
                            "quote": "这句原文并不存在",
                        },
                    ]
                }
            )
        )
    )
    response = post_report(
        owner, project_id, manuscript_id,
        version=fixture["saved"]["version_no"], include_model=True,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ai_assisted"] is True
    assert body["model"] == "claude-sonnet-5-5"
    assert body["dropped_model_findings"] == 1
    assert len(model_api.calls) == 1
    assert len(calls_in_db()) == 1

    model_findings = findings(body, source="model")
    assert len(model_findings) == 1
    assert model_findings[0]["ai_assisted"] is True
    assert model_findings[0]["evidence"][0]["quote"] == quote
    assert model_findings[0]["evidence"][0]["offset_start"] >= 0
    assert model_findings[0]["suggested_fix"] == "改写这句话或补充对应实验。"
    assert "这句原文并不存在" not in json.dumps(body, ensure_ascii=False)

    # Deterministic-only GET never calls the model and reports no AI assistance.
    deterministic = get_report(owner, project_id, manuscript_id)
    assert deterministic.status_code == 200
    assert deterministic.json()["ai_assisted"] is False
    assert len(model_api.calls) == 1


def _run() -> Run:
    return Run(
        run_id="run-1",
        title="Ours",
        method="Ours",
        dataset="eval-v1",
        dataset_key="eval-v1",
        seed=0,
        outcome="completed",
        metrics=(
            Metric(
                run_id="run-1",
                run_title="Ours",
                method="Ours",
                dataset="eval-v1",
                dataset_key="eval-v1",
                metric_name="准确率",
                metric_unit="%",
                value=87.5,
                outcome="completed",
                seed=0,
            ),
        ),
    )


def test_w10_exact_limits_are_not_truncated():
    claims_text = "# 结果\n" + "\n".join(["准确率 87.5%。"] * MAX_CLAIMS)
    claims_result = assess(
        version_id="v1", title="稿件", outline="", draft=claims_text, runs=(_run(),)
    )
    assert claims_result.claims_extracted == MAX_CLAIMS
    assert claims_result.truncated is False

    table = "| 方法 | 准确率 |\n| --- | --- |\n| Ours | 87.5 |"
    tables_text = "\n".join([f"段落{index}\n{table}" for index in range(MAX_TABLES)])
    tables_result = assess(
        version_id="v1", title="稿件", outline="", draft=tables_text, runs=()
    )
    assert len(tables_result.tables) == MAX_TABLES
    assert tables_result.truncated is False

    # Run-count truncation is owned by the API loader; exactly the allowed number is not
    # itself a reason to claim the report was truncated.
    runs_result = assess(
        version_id="v1", title="稿件", outline="", draft="正文。", runs=(_run(),) * MAX_RUNS
    )
    assert runs_result.truncated is False


# --- W10: bounds and stable IDs ------------------------------------------------------


def test_w10_bounds_and_stable_ids(owner: Account):
    draft = "# 结果\n" + "\n".join(["准确率 87.5%。"] * 240)
    fixture = project_with_manuscript(owner, draft=draft)
    project_id, manuscript_id = fixture["project_id"], fixture["manuscript_id"]
    record_run(owner, project_id, title="Ours", metrics=[metric("准确率", 87.5, "%")])

    first = get_report(owner, project_id, manuscript_id)
    assert first.status_code == 200, first.text
    body = first.json()
    assert len(body["findings"]) == 200
    assert body["total_findings"] >= 200
    assert body["truncated"] is True
    assert body["claims_extracted"] <= 200
    assert body["bounds"]["max_findings"] == 200

    second = get_report(owner, project_id, manuscript_id)
    assert second.status_code == 200, second.text
    assert [item["id"] for item in body["findings"]] == [
        item["id"] for item in second.json()["findings"]
    ]


# --- W11/W13: empty versions, version binding ---------------------------------------


def test_w11_empty_version_is_explicitly_unavailable(owner: Account):
    fixture = project_with_manuscript(owner, draft="# 结果\n准确率 87.5%。")
    project_id, manuscript_id = fixture["project_id"], fixture["manuscript_id"]
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE manuscript_versions "
                "SET content = content || '{\"outline\":\"\",\"draft\":\"\"}'::jsonb "
                "WHERE id = :id"
            ),
            {"id": fixture["saved"]["id"]},
        )
    response = get_report(owner, project_id, manuscript_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is False
    assert body["reason"]
    assert body["findings"] == []
    assert all(item["status"] == "not_checkable" for item in body["coverage"])

    # include_model never reaches the model when there is no text.
    model_response = post_report(
        owner, project_id, manuscript_id, version=fixture["saved"]["version_no"],
        include_model=True,
    )
    assert model_response.status_code == 200, model_response.text
    assert model_response.json()["ai_assisted"] is False


def test_w13_version_binding_and_missing_version(owner: Account):
    project = owner.new_project()
    project_id = project["id"]
    question_id = create_question(owner, project_id)
    first = save_manuscript(
        owner, project_id, question_id,
        outline="# 摘要\n准确率 90.0%。", draft="# 结果\n准确率 90.0%。",
    )
    second = save_manuscript(
        owner, project_id, question_id,
        outline="# 摘要\n准确率 87.5%。", draft="# 结果\n准确率 87.5%。",
        expected_version=1,
    )
    record_run(owner, project_id, title="Ours", metrics=[metric("准确率", 87.5, "%")])

    old = get_report(owner, project_id, first["manuscript_id"], version=1)
    assert old.status_code == 200, old.text
    old_body = old.json()
    assert old_body["version_no"] == 1
    assert old_body["version_id"] == first["id"]
    assert any(item["status"] == "mismatch" for item in old_body["findings"])

    new = get_report(owner, project_id, second["manuscript_id"], version=2)
    assert new.status_code == 200, new.text
    new_body = new.json()
    assert new_body["version_no"] == 2
    assert new_body["version_id"] == second["id"]
    assert all(item["status"] != "mismatch" for item in new_body["findings"])

    missing = get_report(owner, project_id, second["manuscript_id"], version=99)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_w12_no_scores_and_unknown_member(owner: Account):
    fixture = project_with_manuscript(owner, draft="# 结果\n准确率 87.5%。")
    # The first slice only extracts metric names that are registered on a completed run.
    record_run(
        owner, fixture["project_id"], title="Ours", metrics=[metric("准确率", 87.5, "%")]
    )
    body = get_report(owner, fixture["project_id"], fixture["manuscript_id"]).json()
    serialized = json.dumps(body, ensure_ascii=False).casefold()
    for forbidden in ("score", "probability", "acceptance", "录用概率", "评分"):
        assert forbidden not in serialized
    assert body["findings"]
    assert all(item["confirmation_status"] == "pending" for item in body["findings"])
    assert body["confirmation"]["server_persisted"] is False
