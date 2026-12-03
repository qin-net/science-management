"""WRITE-11 pure contract: linting needs no database, HTTP stack or model call."""

from researchos.manuscript_format import RULES, lint_manuscript


def test_same_input_produces_identical_findings():
    arguments = dict(
        title="稿件",
        outline="研究大纲",
        draft="# 方法\nTODO: 补充\n图 1：架构\n图 3：结果\n[[cite:missing]]",
        bound_keys={"source"},
    )
    first = lint_manuscript(**arguments)
    second = lint_manuscript(**arguments)
    assert first == second
    assert [finding.rule for finding in first.findings] == [
        "placeholders",
        "figure_table_numbering",
        "unresolved_citation_keys",
    ]
    assert [row.rule for row in first.coverage] == [rule for rule, _ in RULES]


def test_not_checkable_rules_explain_themselves():
    result = lint_manuscript("稿件", "", "普通正文，没有图注。")
    rows = {row.rule: row for row in result.coverage}
    assert rows["heading_hierarchy"].status == "not_checkable"
    assert rows["figure_table_numbering"].status == "not_checkable"
    assert "图注" in (rows["figure_table_numbering"].note or "")
    assert result.findings == ()


def test_cap_and_total_are_reported():
    result = lint_manuscript("稿件", "", "\n".join("TODO" for _ in range(220)))
    assert len(result.findings) == 200
    assert result.total_findings == 220
    assert result.truncated is True
