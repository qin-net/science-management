"""WRITE-09/WRITE-13: deterministic quality rules, model grounding and report consolidation.

The pure tests need no database. The API tests use real PostgreSQL and the local fake model, and
never call a paid API or the internet.
"""

import json
import uuid

from sqlalchemy import text

from researchos.db import get_engine
from researchos.manuscript_quality import (
    CATEGORY_ORDER,
    ModelClaim,
    assess_manuscript,
)
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.test_ask import calls_in_db


def messages(result, rule):
    return [issue.reason for issue in result.issues if issue.rule == rule]


def coverage(result):
    return {row.rule: row for row in result.coverage}


def claim(
    *,
    category: str = "logic",
    severity: str = "high",
    reason: str = "推理缺少前提。",
    fix: str = "补充前提并重写这一句。",
    section_id: str = "draft",
    section_title: str = "草稿",
    quote: str = "Seed claim with details.",
) -> ModelClaim:
    return ModelClaim(category, severity, reason, fix, section_id, section_title, quote)


# --- deterministic rules --------------------------------------------------------------------


def test_missing_structure_and_heading_levels():
    empty = assess_manuscript("稿件", "", "正文没有标题。")
    assert any("无法核对章节结构" in message for message in messages(empty, "missing_sections"))
    assert coverage(empty)["missing_sections"].status == "ran"
    assert coverage(empty)["heading_levels"].status == "not_checkable"

    levels = assess_manuscript("稿件", "", "# 方法\n### 深层\n内容")
    found = messages(levels, "heading_levels")
    assert any("跳到 H3" in message for message in found)


def test_common_section_expectations_are_alias_based_and_bounded():
    complete = assess_manuscript(
        "稿件",
        "",
        "# 摘要\n内容\n# 方法\n内容\n# 结果\n内容\n# 结论\n内容",
    )
    assert messages(complete, "missing_sections") == []

    partial = assess_manuscript("稿件", "", "# 方法\n内容\n# 结果\n内容")
    found = messages(partial, "missing_sections")
    assert any("摘要/Abstract" in message for message in found)
    assert any("结论/Conclusion" in message for message in found)
    assert not any("方法/Methods" in message for message in found)


def test_duplicated_claims_ignore_citation_key_and_short_text():
    sentence = "这一论断足够长，需要被规则识别为重复出现的内容。"
    result = assess_manuscript("稿件", "", f"正文。\n{sentence}\n{sentence}")
    found = messages(result, "duplicated_claims")
    assert len(found) == 1
    [duplicate] = [issue for issue in result.issues if issue.rule == "duplicated_claims"]
    assert "首次出现的位置" in duplicate.evidence[1].note
    assert coverage(result)["duplicated_claims"].status == "ran"

    short = assess_manuscript("稿件", "", "结果。\n结果。")
    assert messages(short, "duplicated_claims") == []
    assert coverage(short)["duplicated_claims"].status == "not_checkable"


def test_citation_keys_and_invalid_markers():
    result = assess_manuscript(
        "稿件",
        "",
        "见 [[cite:missing]]。\n[[cite:bound]] 有效。\n[[cite:bad key]] 无效。",
        bound_keys={"bound"},
    )
    found = messages(result, "citation_reference_consistency")
    assert any("missing" in message for message in found)
    assert any("格式无效" in message for message in found)
    assert not any("bound" in message for message in found)
    severities = {
        issue.severity
        for issue in result.issues
        if issue.rule == "citation_reference_consistency"
    }
    assert severities == {"high"}


def test_numeric_cross_references_cover_figures_and_sections():
    missing = assess_manuscript("稿件", "", "如图 3 所示。")
    found = messages(missing, "numeric_cross_reference")
    assert any("图 3" in message for message in found)
    assert coverage(missing)["numeric_cross_reference"].status == "ran"

    okay = assess_manuscript("稿件", "", "图 3：架构\n如图 3 所示。")
    assert messages(okay, "numeric_cross_reference") == []

    section = assess_manuscript("稿件", "", "见第 4 节。")
    assert any(
        "没有该编号的标题" in message
        for message in messages(section, "numeric_cross_reference")
    )

    numbered = assess_manuscript("稿件", "", "# 4 方法\n见第 4 节。")
    assert messages(numbered, "numeric_cross_reference") == []

    nothing = assess_manuscript("稿件", "", "没有引用的普通正文。")
    assert coverage(nothing)["numeric_cross_reference"].status == "not_checkable"


def test_terminology_whitespace_variants_use_the_glossary_term():
    terms = [{"source": "machine learning", "source_key": "machine-learning"}]
    result = assess_manuscript(
        "稿件", "", "machine  learning 是一种方法。", glossary_terms=terms
    )
    found = messages(result, "terminology_inconsistency")
    assert len(found) == 1
    assert "machine learning" in found[0]
    issue = next(item for item in result.issues if item.rule == "terminology_inconsistency")
    assert issue.evidence[0].quote == "machine  learning"
    assert issue.evidence[0].note == "当前写法"


def test_heading_and_terminology_inconsistency():
    headings = assess_manuscript("稿件", "", "# 1. 方法\n内容\n# 方法\n内容")
    found = messages(headings, "heading_inconsistency")
    assert len(found) == 1 and "写法" in found[0]
    [heading_issue] = [issue for issue in headings.issues if issue.rule == "heading_inconsistency"]
    assert heading_issue.category == "consistency"
    assert coverage(headings)["heading_inconsistency"].status == "ran"

    terms = [{"source": "BERT", "source_key": "bert"}]
    terminology = assess_manuscript(
        "稿件", "", "BERT 是基线，Bert 也出现在这里。", glossary_terms=terms
    )
    found = messages(terminology, "terminology_inconsistency")
    assert len(found) == 1 and "BERT" in found[0]
    [term_issue] = [
        issue for issue in terminology.issues if issue.rule == "terminology_inconsistency"
    ]
    assert term_issue.category == "expression"
    assert coverage(terminology)["terminology_inconsistency"].status == "ran"

    no_terms = assess_manuscript("稿件", "", "BERT 是基线。")
    assert coverage(no_terms)["terminology_inconsistency"].status == "not_checkable"


# --- model evidence, ids and consolidation --------------------------------------------------


def test_model_claims_require_exact_section_evidence_and_are_counted():
    text = "# 方法\nSeed claim with details.\n另一个足够长的论断用于核对。"
    valid = claim()
    bad_section = claim(section_id="missing")
    bad_title = claim(section_title="摘要")
    bad_quote = claim(quote="This quote is not in the version.")
    bad_severity = claim(severity="blocking")
    bad_category = claim(category="expression")
    empty_reason = claim(reason="   ")

    result = assess_manuscript(
        "稿件",
        "Outline",
        text,
        include_model=True,
        model_claims=[
            valid,
            bad_section,
            bad_title,
            bad_quote,
            bad_severity,
            bad_category,
            empty_reason,
        ],
    )
    assert result.dropped_model_claims == 6
    [issue] = [item for item in result.issues if item.source == "model"]
    assert issue.ai_assisted and issue.category == "logic"
    assert issue.evidence[0].quote == "Seed claim with details."
    assert issue.location.section == "draft"
    assert issue.location.offset_start is not None
    assert issue.location.path == ("草稿", "方法")
    assert "This quote is not in the version." not in json.dumps(
        [item.evidence[0].quote for item in [issue]]
    )
    assert coverage(result)["model_logic"].status == "ran"
    assert "丢弃 6" in (coverage(result)["model_logic"].note or "")


def test_model_claims_are_absent_unless_requested_and_ids_are_stable():
    without = assess_manuscript("稿件", "Outline", "Seed claim with details.")
    assert all(not item.ai_assisted for item in without.issues)
    assert coverage(without)["model_logic"].status == "not_checkable"
    assert coverage(without)["model_innovation"].status == "not_checkable"

    kwargs = dict(
        title="稿件",
        outline="Outline",
        draft="# 方法\nSeed claim with details.\n同一个足够长的论断。\n同一个足够长的论断。",
        include_model=True,
        model_claims=[claim(), claim(category="innovation")],
    )
    first = assess_manuscript(**kwargs)
    second = assess_manuscript(**kwargs)
    assert [issue.id for issue in first.issues] == [issue.id for issue in second.issues]
    assert len({issue.id for issue in first.issues}) == len(first.issues)


def test_consolidation_orders_categories_severities_and_caps():
    issues = [
        claim(category="innovation", severity="low", reason="创新意见。"),
        claim(category="logic", severity="high", reason="逻辑意见一。"),
        claim(category="logic", severity="medium", reason="逻辑意见二。"),
    ]
    result = assess_manuscript(
        "稿件",
        "",
        "Seed claim with details.\n正文。",
        include_model=True,
        model_claims=issues,
    )
    model = [item for item in result.issues if item.source == "model"]
    assert [(item.category, item.severity) for item in model] == [
        ("logic", "high"),
        ("logic", "medium"),
        ("innovation", "low"),
    ]
    observed = [CATEGORY_ORDER.index(item.category) for item in result.issues]
    assert observed == sorted(observed)

    many = "\n".join(f"见 [[cite:key{index}]]。" for index in range(250))
    capped = assess_manuscript("稿件", "", many)
    assert len(capped.issues) == 200
    assert capped.total_issues >= 250 and capped.truncated is True
    assert coverage(capped)["citation_reference_consistency"].issues >= 250


def test_empty_version_is_explicitly_not_checkable():
    result = assess_manuscript("标题", "  \n", "\t", include_model=True, model_claims=[claim()])
    assert result.checkable is False
    assert result.reason == "当前稿件版本没有可检查的大纲或草稿"
    assert result.issues == () and result.dropped_model_claims == 0
    assert all(row.status == "not_checkable" for row in result.coverage)


# --- API: permissions, versions, model contract and empty state -----------------------------


def setup(owner: Account) -> tuple[dict, str]:
    project = owner.new_project()
    qbase = f"/api/v1/projects/{project['id']}/research-questions"
    response = owner.client.post(qbase, json={"question": "Is this ready?"})
    assert response.status_code == 201, response.text
    return project, f"{qbase}/{response.json()['id']}"


def save(
    account: Account,
    question: str,
    *,
    title: str = "Seed paper",
    outline: str = "Outline seed",
    draft: str = "Seed claim with details.",
    expected: int = 0,
) -> dict:
    response = account.client.put(
        f"{question}/manuscript",
        json={"title": title, "outline": outline, "draft": draft, "expected_version": expected},
    )
    assert response.status_code == 200, response.text
    return response.json()


def report(account: Account, project: dict, manuscript_id: str, **body):
    return account.client.post(
        f"/api/v1/projects/{project['id']}/manuscripts/{manuscript_id}/quality-report",
        json=body,
    )


def test_permissions_versions_archived_and_cache_headers(owner: Account):
    project, question = setup(owner)
    first = save(owner, question, draft="正文没有引用问题。")
    manuscript_id = first["manuscript_id"]
    second = save(owner, question, draft="正文没有引用问题。", expected=1)
    assert second["version_no"] == 2

    viewer, outsider = add_member(owner, "viewer"), sign_up()
    response = report(viewer, project, manuscript_id, version=1)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["version_no"] == 1 and body["available"] is True
    assert not any(
        item["rule"] == "citation_reference_consistency" for item in body["issues"]
    )

    latest = report(viewer, project, manuscript_id).json()
    assert latest["version_no"] == 2
    assert not any(
        item["rule"] == "citation_reference_consistency" for item in latest["issues"]
    )

    assert report(outsider, project, manuscript_id).status_code == 404
    other = owner.new_project("Other project")["id"]
    assert owner.client.post(
        f"/api/v1/projects/{other}/manuscripts/{manuscript_id}/quality-report", json={}
    ).status_code == 404
    assert report(owner, project, manuscript_id, version=99).status_code == 404

    archived = owner.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200, archived.text
    assert report(viewer, project, manuscript_id).status_code == 200


def test_report_is_utc_version_bound_and_has_no_score_or_probability(owner: Account, model_api):
    project, question = setup(owner)
    saved = save(
        owner,
        question,
        draft="# 摘要\n内容\n# 方法\n内容\n# 结果\n内容\n# 结论\n内容",
    )
    body = report(owner, project, saved["manuscript_id"]).json()
    assert body["generated_at"].endswith("+00:00")
    assert body["ai_assisted"] is False and body["model"] is None
    assert body["version_no"] == 1
    assert body["severity_counts"] == {"high": 0, "medium": 0, "low": 0}
    assert set(body["category_counts"]) == set(CATEGORY_ORDER)
    assert len(body["coverage"]) == 9
    assert model_api.calls == [] and calls_in_db() == []
    lowered = json.dumps(body).lower()
    assert "probability" not in lowered and "acceptance" not in lowered
    for issue in body["issues"]:
        assert set(issue) == {
            "id",
            "source",
            "category",
            "rule",
            "severity",
            "location",
            "reason",
            "evidence",
            "suggested_fix",
            "ai_assisted",
            "dropped_evidence",
        }
        assert issue["severity"] in {"high", "medium", "low"}


def test_empty_and_missing_current_version_do_not_call_the_model(owner: Account, model_api):
    project, question = setup(owner)
    empty = owner.client.put(
        f"{question}/manuscript",
        json={"title": "Empty", "outline": "", "draft": "", "expected_version": 0},
    )
    assert empty.status_code == 422  # the save contract needs outline or draft
    # Build an empty version directly so this test reaches the report's own checkable state.
    project2, question2 = setup(owner)
    saved = save(owner, question2)
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE manuscript_versions SET content = content || "
                "'{\"outline\":\"\",\"draft\":\"\"}'::jsonb WHERE manuscript_id = :id"
            ),
            {"id": uuid.UUID(saved["manuscript_id"])},
        )
    response = report(owner, project2, saved["manuscript_id"], include_model=True)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is False
    assert body["reason"] == "当前稿件版本没有可检查的大纲或草稿"
    assert body["issues"] == [] and body["ai_assisted"] is False
    assert all(row["status"] == "not_checkable" for row in body["coverage"])
    assert model_api.calls == [] and calls_in_db() == []

    project3, question3 = setup(owner)
    manuscript_id = uuid.uuid4()
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO manuscripts (id, question_id, latest_version) "
                "VALUES (:id, :question, 9)"
            ),
            {"id": manuscript_id, "question": uuid.UUID(question3.rsplit("/", 1)[1])},
        )
    missing = report(owner, project3, str(manuscript_id))
    assert missing.status_code == 200
    missing_body = missing.json()
    assert missing_body["available"] is False
    assert missing_body["version_no"] is None
    assert missing_body["reason"] == "当前稿件版本不存在"
    assert all(row["status"] == "not_checkable" for row in missing_body["coverage"])
    assert model_api.calls == [] and calls_in_db() == []


def raw_claim(
    *,
    category: str = "logic",
    severity: str = "high",
    reason: str = "推理缺少前提。",
    fix: str = "补充前提并重写这一句。",
    section_id: str = "draft",
    section_title: str = "草稿",
    quote: str = "Seed claim with details.",
) -> dict:
    return {
        "category": category,
        "severity": severity,
        "reason": reason,
        "suggested_fix": fix,
        "evidence": {
            "section_id": section_id,
            "section_title": section_title,
            "quote": quote,
        },
    }


def reply(model_api, claims: list[dict]) -> None:
    model_api.queue_reply(message_reply(text=json.dumps({"claims": claims})))


def test_model_report_grounds_quotes_drops_invalid_items_and_charges_once(
    owner: Account, model_api
):
    project, question = setup(owner)
    saved = save(owner, question)
    reply(
        model_api,
        [
            raw_claim(),
            raw_claim(category="innovation", severity="medium", reason="创新差异不清。"),
            raw_claim(section_id="missing"),
            raw_claim(section_title="摘要"),
            raw_claim(quote="Not in this version."),
            raw_claim(severity="blocking"),
            raw_claim(category="expression"),
            raw_claim(reason=""),
        ],
    )
    response = report(owner, project, saved["manuscript_id"], include_model=True)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ai_assisted"] is True
    assert body["model"] == "claude-sonnet-5-5"
    assert body["usage"]["input_tokens"] == 10
    assert body["dropped_model_claims"] == 6
    model_issues = [item for item in body["issues"] if item["source"] == "model"]
    assert [item["category"] for item in model_issues] == ["logic", "innovation"]
    assert all(item["ai_assisted"] for item in model_issues)
    assert all(item["evidence"][0]["quote"] in "Seed claim with details." for item in model_issues)
    assert all(item["location"]["section"] == "draft" for item in model_issues)
    assert "Not in this version." not in response.text
    assert [row["status"] for row in calls_in_db()] == ["succeeded"]
    assert [row["kind"] for row in calls_in_db()] == ["summary"]

    prompt = model_api.calls[0].body["messages"][0]["content"]
    assert '<manuscript version="1"' in prompt
    assert '<section id="draft" title="草稿">' in prompt
    assert "Seed claim with details." in prompt
    system = model_api.calls[0].body["system"]
    assert "Never output a numeric score" in system
    assert "acceptance likelihood" in system


def test_model_errors_and_size_limits_follow_the_model_contract(
    owner: Account, model_api, settings
):
    project, question = setup(owner)
    saved = save(owner, question)

    settings.set(anthropic_api_key="")
    not_configured = report(owner, project, saved["manuscript_id"], include_model=True)
    assert not_configured.status_code == 503
    assert not_configured.json()["error"]["code"] == "model_not_configured"
    assert model_api.calls == [] and calls_in_db() == []

    settings.set(anthropic_api_key="test-key-not-a-secret")
    settings.set(model_context_chars=5)
    too_big = report(owner, project, saved["manuscript_id"], include_model=True)
    assert too_big.status_code == 422
    assert too_big.json()["error"]["code"] == "context_too_large"
    assert model_api.calls == [] and calls_in_db() == []
    settings.set(model_context_chars=120_000)

    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    down = report(owner, project, saved["manuscript_id"], include_model=True)
    assert down.status_code == 502
    assert down.json()["error"]["code"] == "model_unavailable"

    model_api.queue_reply(message_reply(text="{not json"))
    broken = report(owner, project, saved["manuscript_id"], include_model=True)
    assert broken.status_code == 502
    assert broken.json()["error"]["code"] == "model_bad_output"

    model_api.queue_reply(message_reply(text=json.dumps({"claims": [{"category": "logic"}]})))
    incomplete = report(owner, project, saved["manuscript_id"], include_model=True)
    assert incomplete.status_code == 502
    assert incomplete.json()["error"]["code"] == "model_bad_output"

    assert [row["status"] for row in calls_in_db()] == ["failed", "failed", "failed"]
    assert all(row["error_class"] for row in calls_in_db())


def test_request_validation_and_deterministic_only_never_charges(owner: Account, model_api):
    project, question = setup(owner)
    saved = save(owner, question)
    for bad in (
        {"version": 0},
        {"version": "1"},
        {"include_model": "yes"},
        {"extra": True},
    ):
        assert report(owner, project, saved["manuscript_id"], **bad).status_code == 422
    assert model_api.calls == [] and calls_in_db() == []
