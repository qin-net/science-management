"""WRITE-11: deterministic manuscript format linting, API permissions and read-only shape."""

import uuid

from sqlalchemy import text

from researchos.db import get_engine
from researchos.manuscript_format import lint_manuscript
from tests.conftest import add_member


def setup(owner):
    project = owner.new_project("Format fixture")["id"]
    qbase = f"/api/v1/projects/{project}/research-questions"
    question = owner.client.post(qbase, json={"question": "Does the format hold?"}).json()["id"]
    return project, question, f"{qbase}/{question}/manuscript"


def messages(result, rule):
    return [finding.message for finding in result.findings if finding.rule == rule]


def coverage(result):
    return {row.rule: row for row in result.coverage}


def test_heading_hierarchy_reports_skips_duplicates_empty_titles_and_chapters():
    result = lint_manuscript(
        "稿件",
        "",
        "# 方法\n### 深层\n# 方法\n#\n正文",
        chapters=[{"title": ""}, {"title": "方法"}, {"title": "方法"}],
    )
    found = messages(result, "heading_hierarchy")
    assert any("跳到 H3" in message for message in found)
    assert any("重复的 H1 标题" in message for message in found)
    assert any("H1 没有标题" in message for message in found)
    assert any("章节标题为空" in message for message in found)
    assert sum("重复的章节标题" in message for message in found) == 1
    assert coverage(result)["heading_hierarchy"].status == "ran"


def test_placeholders_cover_latin_and_chinese_markers():
    result = lint_manuscript("稿件", "", "TODO 补充\n这里待补\n??? 未决")
    found = messages(result, "placeholders")
    assert len(found) == 3
    assert all(finding.severity == "warning" for finding in result.findings)
    assert coverage(result)["placeholders"].status == "ran"


def test_figure_numbering_reports_missing_duplicates_and_gaps():
    result = lint_manuscript(
        "稿件",
        "",
        "\n".join(
            [
                "如图 4 所示。",
                "图 1：系统架构",
                "图 3：结果",
                "图 1：重复图注",
                "表 2：指标",
            ]
        ),
    )
    found = messages(result, "figure_table_numbering")
    assert any("图注编号重复：「图 1」" in message for message in found)
    assert any("缺少「图 2」" in message for message in found)
    assert any("缺少「表 1」" in message for message in found)
    assert any("正文引用了「图 4」" in message for message in found)
    severities = {
        finding.severity for finding in result.findings if finding.rule == "figure_table_numbering"
    }
    assert "warning" in severities and "info" in severities
    assert coverage(result)["figure_table_numbering"].status == "ran"


def test_figure_numbering_is_not_checkable_without_captions():
    result = lint_manuscript("稿件", "", "正文见图 1。")
    assert messages(result, "figure_table_numbering") == []
    row = coverage(result)["figure_table_numbering"]
    assert row.status == "not_checkable" and "图注" in (row.note or "")


def test_empty_sections_report_heading_without_content():
    result = lint_manuscript("稿件", "", "# 方法\n\n# 结果\n有内容")
    assert messages(result, "empty_sections") == ["章节「方法」没有正文内容"]
    assert coverage(result)["empty_sections"].status == "ran"


def test_empty_manuscript_text_is_reported():
    result = lint_manuscript("稿件", "  \n", " \t")
    assert messages(result, "empty_sections") == ["稿件没有正文内容"]
    assert coverage(result)["empty_sections"].status == "ran"


def test_unresolved_citation_keys_reuse_saved_binding_and_format():
    result = lint_manuscript(
        "稿件",
        "",
        "见 [[cite:missing]]。\n[[cite:source]] 有效。\n[[cite:bad key]] 无效。",
        bound_keys={"source"},
    )
    found = messages(result, "unresolved_citation_keys")
    assert "引用键「missing」未绑定项目内来源" in found
    assert "引用标记格式无效，应为 [[cite:键]]" in found
    assert not any("source" in message for message in found)
    assert coverage(result)["unresolved_citation_keys"].status == "ran"


def test_clean_manuscript_has_no_findings():
    result = lint_manuscript(
        "稿件",
        "研究大纲",
        "# 方法\n图 1：架构\n正文内容。\n[[cite:source]]",
        bound_keys={"source"},
    )
    assert result.findings == ()
    assert result.total_findings == 0 and not result.truncated
    assert coverage(result)["figure_table_numbering"].status == "ran"
    assert coverage(result)["heading_hierarchy"].status == "ran"


def test_findings_are_capped_and_report_total():
    result = lint_manuscript("稿件", "", "\n".join("TODO" for _ in range(250)))
    assert len(result.findings) == 200
    assert result.total_findings == 250
    assert result.truncated is True


def test_format_check_api_groups_rules_for_viewers_and_archived_projects(owner, outsider):
    project, _, base = setup(owner)
    draft = "# 方法\nTODO: 补充实验\n图 1：架构\n图 3：结果\n见图 4。"
    saved = owner.client.put(
        base, json={"title": "稿件", "outline": "研究大纲", "draft": draft, "expected_version": 0}
    )
    assert saved.status_code == 200, saved.text
    manuscript_id = saved.json()["manuscript_id"]
    url = f"/api/v1/projects/{project}/manuscripts/{manuscript_id}/format-check"

    viewer = add_member(owner, "viewer")
    response = viewer.client.get(url)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["available"] is True and body["version_no"] == 1
    assert {finding["rule"] for finding in body["findings"]} == {
        "placeholders",
        "figure_table_numbering",
    }
    assert len(body["coverage"]) == 5
    assert any(row["rule"] == "figure_table_numbering" for row in body["coverage"])
    assert body["truncated"] is False

    assert outsider.client.get(url).status_code == 404
    other = owner.new_project("Other project")["id"]
    assert owner.client.get(
        f"/api/v1/projects/{other}/manuscripts/{manuscript_id}/format-check"
    ).status_code == 404

    archived = owner.client.patch(
        f"/api/v1/projects/{project}", json={"status": "archived", "expected_version": 1}
    )
    assert archived.status_code == 200, archived.text
    assert viewer.client.get(url).status_code == 200


def test_format_check_api_clean_manuscript(owner):
    project, _, base = setup(owner)
    saved = owner.client.put(
        base,
        json={
            "title": "稿件",
            "outline": "研究大纲",
            "draft": "# 方法\n图 1：架构\n正文内容。",
            "expected_version": 0,
        },
    )
    assert saved.status_code == 200, saved.text
    manuscript_id = saved.json()["manuscript_id"]
    response = owner.client.get(
        f"/api/v1/projects/{project}/manuscripts/{manuscript_id}/format-check"
    )
    assert response.status_code == 200, response.text
    assert response.json()["findings"] == []
    assert response.json()["available"] is True


def test_missing_current_version_has_explicit_empty_shape(owner):
    project, question, _ = setup(owner)
    manuscript_id = uuid.uuid4()
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO manuscripts (id, question_id, latest_version) "
                "VALUES (:id, :question, 1)"
            ),
            {"id": manuscript_id, "question": uuid.UUID(question)},
        )
    response = owner.client.get(
        f"/api/v1/projects/{project}/manuscripts/{manuscript_id}/format-check"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is False
    assert body["version_no"] is None
    assert body["findings"] == []
    assert body["reason"] == "当前稿件版本不存在"
    assert all(row["status"] == "not_checkable" for row in body["coverage"])
