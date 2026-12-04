"""LAB-04/05: versioned experiment protocols, Chinese validation and fixed template checks.

Real PostgreSQL and real HTTP. Nothing calls a model or executes user code; the evaluation
endpoint only runs whitelisted pure functions over finite numeric arrays.
"""

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from researchos.db import get_engine
from tests.conftest import Account, add_member

BASE = "/api/v1/projects/{project_id}/experiment-protocols"


def url(project_id: str, suffix: str = "") -> str:
    return BASE.format(project_id=project_id) + suffix


def content(**overrides) -> dict:
    data: dict = {
        "objective": "比较两种训练方法在小样本下的泛化能力。",
        "hypothesis": "方法 A 在同分布测试集上优于基线。",
        "independent_variables": ["训练方法"],
        "dependent_variables": ["准确率"],
        "controls": ["基线方法 B"],
        "dataset": {
            "name": "Benchmark",
            "split_protocol": "按类别分层随机划分，固定种子。",
            "split": {
                "method": "stratified",
                "future_free": True,
                "ratios": {"train": 70, "validation": 15, "test": 15},
            },
        },
        "metrics": [
            {
                "name": "accuracy",
                "definition": "预测正确的样本数除以样本总数。",
                "direction": "higher_is_better",
            }
        ],
        "statistical_method": "Welch t 检验，显著性水平 0.05。",
        "seeds": [13, 42],
        "compute_resources": "1 块 GPU，预计 2 小时。",
        "stopping_conditions": ["验证损失连续 3 轮不下降"],
        "ablation_plan": [
            {
                "name": "w/o augmentation",
                "change": "移除数据增强",
                "expected_effect": "准确率下降",
            }
        ],
        "unknowns": [],
        "evaluation_template_id": "accuracy",
        "config": {
            "optimizer": "adamw",
            "epochs": 30,
            "batch_size": 32,
            "seed": 42,
            "hyperparameters": [
                {"name": "learning_rate", "minimum": 0.00001, "maximum": 0.01, "step": 0.00001}
            ],
        },
    }
    data.update(overrides)
    return data


def create(account: Account, project_id: str, name: str = "主实验协议", **overrides):
    return account.client.post(
        url(project_id), json={"name": name, "content": content(**overrides)}
    )


def version(account: Account, project_id: str, protocol_id: str, expected: int, **overrides):
    return account.client.post(
        url(project_id, f"/{protocol_id}/versions"),
        json={"expected_version": expected, "content": content(**overrides)},
    )


def code(response) -> str:
    return response.json()["error"]["code"]


def message(response) -> str:
    return response.json()["error"]["message"]


def ok(response, status: int = 200) -> dict:
    assert response.status_code == status, response.text
    return response.json()


def archive(account: Account, project_id: str) -> None:
    current = account.client.get(f"/api/v1/projects/{project_id}").json()
    done = account.client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "archived", "expected_version": current["version"]},
    )
    assert done.status_code == 200, done.text


def protocol_events(project_id: str) -> list[dict]:
    with get_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT event_type, payload FROM research_events "
                "WHERE project_id = :project_id AND event_type LIKE 'experiment_protocol.%' "
                "ORDER BY created_at, event_type"
            ),
            {"project_id": project_id},
        ).mappings()
        return [dict(row) for row in rows]


def assert_utc(value: str) -> None:
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == UTC.utcoffset(parsed)


# --- Create, read, versions and audit ----------------------------------------------------------


def test_create_read_and_audit(owner: Account):
    project = owner.new_project()["id"]
    response = create(owner, project)
    made = ok(response, 201)
    assert response.headers["cache-control"] == "private, no-store"
    assert made["name"] == "主实验协议"
    assert made["latest_version"] == 1
    assert [item["version_no"] for item in made["versions"]] == [1]
    assert made["versions_truncated"] is False
    latest = made["versions"][0]["content"]
    assert latest["objective"] == content()["objective"]
    assert latest["config"]["optimizer"] == "adamw"
    assert_utc(made["created_at"])
    assert_utc(made["updated_at"])
    assert_utc(made["versions"][0]["created_at"])

    listed = ok(owner.client.get(url(project)))
    assert listed["total"] == 1 and listed["items"][0]["latest_version"] == 1
    detail = ok(owner.client.get(url(project, f"/{made['id']}")))
    assert detail["id"] == made["id"]
    assert detail["versions"][0]["content"] == latest

    recorded = protocol_events(project)
    assert [item["event_type"] for item in recorded] == ["experiment_protocol.create"]
    assert recorded[0]["payload"] == {"version": 1}


def test_validation_rejects_inconsistent_protocols(owner: Account):
    project = owner.new_project()["id"]
    cases = [
        (
            {"objective": ""},
            "研究目标",
        ),
        (
            {
                "dataset": {
                    "name": "Benchmark",
                    "split_protocol": "固定划分",
                    "split": {
                        "method": "random",
                        "future_free": True,
                        "ratios": {"train": 70, "validation": 15, "test": 14},
                    },
                }
            },
            "100%",
        ),
        (
            {
                "metrics": [
                    {"name": "Accuracy", "definition": "a", "direction": "higher_is_better"},
                    {"name": "accuracy", "definition": "b", "direction": "higher_is_better"},
                ]
            },
            "重复",
        ),
        (
            {
                "dataset": {
                    "name": "Benchmark",
                    "split_protocol": "固定划分",
                    "split": {
                        "method": "temporal",
                        "future_free": False,
                        "ratios": {"train": 70, "validation": 15, "test": 15},
                    },
                }
            },
            "未来",
        ),
        (
            {
                "ablation_plan": [
                    {"name": "w/o aug", "change": "a", "expected_effect": "b"},
                    {"name": "W/O AUG", "change": "c", "expected_effect": "d"},
                ]
            },
            "消融名称重复",
        ),
        (
            {"config": {**content()["config"], "hyperparameters": [
                {"name": "lr", "minimum": 1.0, "maximum": 0.1}
            ]}},
            "最小值不能大于最大值",
        ),
        (
            {"unknowns": ["objective", "hypothesis"]},
            "已填写的小节不能标记为未知",
        ),
        (
            {"statistical_method": ""},
            "统计方法",
        ),
    ]
    for overrides, expected in cases:
        response = create(owner, project, "bad", **overrides)
        assert response.status_code == 422, (overrides, response.text)
        assert code(response) == "invalid_protocol"
        assert expected in message(response), (overrides, message(response))
    assert ok(owner.client.get(url(project)))["total"] == 0


def test_config_schema_bounds_and_unknown_fields_are_rejected(owner: Account):
    project = owner.new_project()["id"]
    base = content()["config"]
    overrides = [
        {**base, "epochs": 0},
        {**base, "epochs": 100001},
        {**base, "batch_size": 0},
        {**base, "seed": -1},
        {**base, "optimizer": "lbfgs"},
        {**base, "hyperparameters": [{"name": "h", "minimum": 0, "maximum": 1}] * 51},
    ]
    for config in overrides:
        response = create(owner, project, "bounds", config=config)
        assert response.status_code == 422, (config, response.text)
    unknown = create(owner, project, "bounds", config={**base, "momentum": 0.9})
    assert unknown.status_code == 422
    assert protocol_events(project) == []


def test_explicit_unknowns_allow_unfinished_sections(owner: Account):
    project = owner.new_project()["id"]
    unknowns = ["objective", "hypothesis", "compute_resources", "stopping_conditions"]
    made = ok(
        create(
            owner,
            project,
            "early",
            objective="",
            hypothesis="",
            compute_resources="",
            stopping_conditions=[],
            unknowns=unknowns,
        ),
        201,
    )
    assert made["versions"][0]["content"]["unknowns"] == unknowns

    blank = owner.client.post(url(project), json={"name": "   ", "content": content()})
    assert blank.status_code == 422
    assert "协议名称" in message(blank)


def test_names_are_unique_and_versions_are_immutable(owner: Account):
    project = owner.new_project()["id"]
    made = ok(create(owner, project, "Main Protocol"), 201)
    assert create(owner, project, "Main Protocol").status_code == 409
    duplicate = create(owner, project, "main protocol")
    assert duplicate.status_code == 409 and code(duplicate) == "protocol_exists"

    conflict = version(owner, project, made["id"], 99, hypothesis="另一个假设")
    assert conflict.status_code == 409 and code(conflict) == "version_conflict"
    assert conflict.json()["error"]["details"] == {"current_version": 1}

    second = ok(version(owner, project, made["id"], 1, hypothesis="新的假设"), 201)
    assert second["latest_version"] == 2
    assert [item["version_no"] for item in second["versions"]] == [2, 1]
    assert second["versions"][0]["content"]["hypothesis"] == "新的假设"
    assert second["versions"][1]["content"]["hypothesis"] == content()["hypothesis"]
    stale = version(owner, project, made["id"], 1, hypothesis="再次修改")
    assert stale.status_code == 409
    assert stale.json()["error"]["details"] == {"current_version": 2}

    recorded = protocol_events(project)
    assert [item["event_type"] for item in recorded] == [
        "experiment_protocol.create",
        "experiment_protocol.version",
    ]
    assert recorded[1]["payload"] == {"version": 2}


def test_permissions_archive_and_project_isolation(owner: Account, outsider: Account):
    project = owner.new_project()["id"]
    other = owner.new_project("Other")["id"]
    made = ok(create(owner, project), 201)
    viewer, member = add_member(owner, "viewer"), add_member(owner, "member")

    assert viewer.client.get(url(project)).status_code == 200
    assert viewer.client.get(url(project, f"/{made['id']}")).status_code == 200
    assert viewer.client.post(
        url(project), json={"name": "x", "content": content()}
    ).status_code == 403
    assert version(viewer, project, made["id"], 1).status_code == 403
    assert outsider.client.get(url(project)).status_code == 404
    assert outsider.client.get(url(project, f"/{made['id']}")).status_code == 404
    assert owner.client.get(url(other, f"/{made['id']}")).status_code == 404
    assert viewer.client.post(
        url(project, "/evaluate"),
        json={"template_id": "accuracy", "y_true": [1], "y_pred": [1]},
    ).status_code == 200

    made_by_member = ok(create(member, project, "member wrote this"), 201)
    assert made_by_member["created_by"] == member.user["id"]

    archive(owner, project)
    assert owner.client.get(url(project)).status_code == 200
    archived_create = create(owner, project, "after archive")
    assert archived_create.status_code == 409
    assert code(archived_create) == "project_archived"
    archived_version = version(owner, project, made["id"], 2)
    assert archived_version.status_code == 409
    assert code(archived_version) == "project_archived"
    assert owner.client.post(
        url(project, "/evaluate"),
        json={"template_id": "accuracy", "y_true": [1], "y_pred": [1]},
    ).status_code == 200


# --- Fixed evaluation templates ----------------------------------------------------------------


def test_templates_are_fixed_and_available(owner: Account):
    project = owner.new_project()["id"]
    response = owner.client.get(url(project, "/evaluation-templates"))
    templates = ok(response)
    assert response.headers["cache-control"] == "private, no-store"
    assert [item["id"] for item in templates] == [
        "accuracy",
        "macro_f1",
        "mse",
        "mae",
        "r2",
    ]
    assert all(item["version"] == "1.0.0" for item in templates)
    assert all(item["definition"] for item in templates)
    assert all(item["result_template"]["columns"] for item in templates)


def test_metric_values_match_hand_calculations(owner: Account):
    project = owner.new_project()["id"]
    cases = [
        ("accuracy", [1, 0, 1, 1], [1, 0, 0, 1], "accuracy", 0.75),
        # class 0: P=1/2, R=1, F1=2/3; class 1: P=1, R=2/3, F1=4/5; macro = 11/15.
        ("macro_f1", [1, 0, 1, 1], [1, 0, 0, 1], "macro_f1", 11 / 15),
        ("mse", [1, 2, 3], [1, 2, 5], "mse", 4 / 3),
        ("mae", [1, 2, 3], [1, 2, 5], "mae", 2 / 3),
        ("r2", [1, 2, 3], [1, 2, 5], "r2", -1.0),
    ]
    for template_id, y_true, y_pred, name, expected in cases:
        response = owner.client.post(
            url(project, "/evaluate"),
            json={"template_id": template_id, "y_true": y_true, "y_pred": y_pred},
        )
        body = ok(response)
        assert response.headers["cache-control"] == "private, no-store"
        assert body["template_id"] == template_id
        assert body["template_version"] == "1.0.0"
        assert body["template_check"] is True
        assert body["persisted"] is False
        assert body["metrics"][0]["name"] == name
        assert body["metrics"][0]["value"] == pytest.approx(expected), template_id
        assert body["note"] is None


def test_r2_with_zero_variance_is_null_not_nan(owner: Account):
    project = owner.new_project()["id"]
    body = ok(
        owner.client.post(
            url(project, "/evaluate"),
            json={"template_id": "r2", "y_true": [2, 2, 2], "y_pred": [1, 2, 4]},
        )
    )
    assert body["metrics"][0]["value"] is None
    assert "无定义" in body["note"]
    json.dumps(body["metrics"], allow_nan=False)  # raises if a NaN token leaked


def test_invalid_arrays_return_422_without_computation(owner: Account):
    project = owner.new_project()["id"]
    cases = [
        ({"template_id": "accuracy", "y_true": [], "y_pred": []}, "不能为空"),
        (
            {"template_id": "accuracy", "y_true": [1] * 1001, "y_pred": [1] * 1001},
            "最多 1000",
        ),
        ({"template_id": "mse", "y_true": [1, 2], "y_pred": [1]}, "长度必须一致"),
        ({"template_id": "mse", "y_true": [1, float("nan")], "y_pred": [1, 2]}, "有限数值"),
        ({"template_id": "mse", "y_true": [1, float("inf")], "y_pred": [1, 2]}, "有限数值"),
        ({"template_id": "mae", "y_true": [1e101], "y_pred": [0]}, "1e100"),
    ]
    for payload, expected in cases:
        # Raw JSON keeps NaN/Infinity in the body; httpx's json= would refuse them locally.
        response = owner.client.post(
            url(project, "/evaluate"),
            content=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 422, (payload, response.text)
        assert code(response) == "invalid_protocol"
        assert expected in message(response), (payload, message(response))
    assert protocol_events(project) == []


def test_unsigned_clients_are_rejected(owner: Account):
    from researchos.main import app

    project = owner.new_project()["id"]
    anonymous = TestClient(app)
    assert anonymous.get(url(project)).status_code == 401
    assert anonymous.post(
        url(project, "/evaluate"),
        json={"template_id": "accuracy", "y_true": [1], "y_pred": [1]},
    ).status_code == 401
