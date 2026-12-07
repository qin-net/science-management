"""External PaperAgent integration: real sockets, explicit states, no fabricated outputs.

The fake service in ``tests/fake_paperagent.py`` is a real HTTP/WebSocket server. No test
downloads or executes upstream PaperAgent.
"""

import base64
import hashlib

import pytest

from researchos.paperagent import UPSTREAM_COMMIT
from tests.conftest import add_member
from tests.fake_paperagent import FakePaperAgent

BASE = "/api/v1/projects/{pid}/paperagent"


def _base(pid: str) -> str:
    return BASE.format(pid=pid)


def _start(account, pid, *, question="研究问题：验证方法", attachments=None, **extra):
    body = {"question": question, **extra}
    if attachments is not None:
        body["attachments"] = [
            {
                "filename": name,
                "content_base64": base64.b64encode(content).decode("ascii"),
            }
            for name, content in attachments
        ]
    return account.client.post(_base(pid) + "/runs", json=body)


def _status(account, pid):
    return account.client.get(_base(pid) + "/status")


def _runs(account, pid):
    return account.client.get(_base(pid) + "/runs")


def _run(account, pid, run_id):
    return account.client.get(f"{_base(pid)}/runs/{run_id}")


def _outputs(account, pid, run_id):
    return account.client.get(f"{_base(pid)}/runs/{run_id}/outputs")


def _import(account, pid, run_id, **body):
    return account.client.post(f"{_base(pid)}/runs/{run_id}/import", json=body)


def _pause(account, pid, run_id):
    return account.client.post(f"{_base(pid)}/runs/{run_id}/pause")


def _templates(account, pid):
    return account.client.get(_base(pid) + "/templates")


def _experiments(account, pid, run_id):
    return account.client.get(f"{_base(pid)}/runs/{run_id}/experiments")


@pytest.fixture(scope="module")
def paperagent_server():
    server = FakePaperAgent().start()
    yield server
    server.stop()


@pytest.fixture
def service(paperagent_server, settings):
    paperagent_server.reset()
    settings.set(
        paperagent_base_url=paperagent_server.url,
        paperagent_email=paperagent_server.email,
        paperagent_password=paperagent_server.password,
        paperagent_token="",
        paperagent_auto_register=False,
        paperagent_timeout_seconds=2,
        paperagent_message_timeout_seconds=0.5,
        paperagent_poll_interval_seconds=0.01,
        paperagent_poll_max_attempts=3,
        paperagent_attachment_max_bytes=1024 * 1024,
        paperagent_attachments_max_total_bytes=4 * 1024 * 1024,
        paperagent_attachments_max_files=10,
        paperagent_output_max_bytes=1024 * 1024,
        paperagent_output_max_files=10,
        paperagent_import_max_total_bytes=4 * 1024 * 1024,
    )
    return paperagent_server


def _unconfigured(settings):
    settings.set(
        paperagent_base_url="",
        paperagent_email="",
        paperagent_password="",
        paperagent_token="",
    )


def test_unconfigured_is_explicit_and_creates_no_run(owner, settings):
    _unconfigured(settings)
    pid = owner.new_project()["id"]
    status = _status(owner, pid)
    assert status.status_code == 200, status.text
    assert status.headers["cache-control"] == "private, no-store"
    body = status.json()
    assert body["configured"] is False and body["enabled"] is False
    assert body["upstream_commit"] == UPSTREAM_COMMIT

    started = _start(owner, pid)
    assert started.status_code == 503, started.text
    assert started.json()["error"]["code"] == "paperagent_not_configured"
    assert _runs(owner, pid).json()["total"] == 0


def test_unreachable_is_persisted_without_fake_outputs(owner, settings):
    settings.set(
        paperagent_base_url="http://127.0.0.1:9",
        paperagent_email="",
        paperagent_password="",
        paperagent_token="not-a-real-token",
        paperagent_timeout_seconds=0.5,
        paperagent_message_timeout_seconds=0.2,
        paperagent_poll_max_attempts=2,
    )
    pid = owner.new_project()["id"]
    started = _start(owner, pid)
    assert started.status_code == 503, started.text
    error = started.json()["error"]
    assert error["code"] == "paperagent_unreachable"
    run_id = error["details"]["run_id"]

    runs = _runs(owner, pid).json()
    assert runs["total"] == 1
    item = runs["items"][0]
    assert item["id"] == run_id
    assert item["status"] == "unavailable"
    assert item["external_work_id"] is None
    assert item["error_code"] == "paperagent_unreachable"

    outputs = _outputs(owner, pid, run_id)
    assert outputs.status_code == 200
    assert outputs.json()["upstream_available"] is False
    assert outputs.json()["files"] == [] and outputs.json()["imported"] == []
    assert outputs.json()["error_code"] == "paperagent_not_started"

    imported = _import(owner, pid, run_id, include_paper=True)
    assert imported.status_code == 409
    assert imported.json()["error"]["code"] == "paperagent_not_started"


def test_start_uploads_attachments_and_polls_to_completion(owner, service):
    pid = owner.new_project()["id"]
    content = "temperature,yield\n180,0.71\n"
    started = _start(
        owner,
        pid,
        question="请分析温度对产率的影响并生成论文",
        attachments=[("data.csv", content.encode())],
    )
    assert started.status_code == 201, started.text
    assert started.headers["cache-control"] == "private, no-store"
    run = started.json()
    assert run["status"] == "running"
    assert run["reachable"] is True
    assert run["upstream_commit"] == UPSTREAM_COMMIT
    work_id = run["external_work_id"]
    assert work_id and work_id.startswith("work-")
    assert run["attachments"][0]["filename"] == "data.csv"
    assert run["attachments"][0]["sha256"] == hashlib.sha256(content.encode()).hexdigest()
    assert run["attachments"][0]["size_bytes"] == len(content)

    assert service.works[work_id].messages == ["请分析温度对产率的影响并生成论文"]
    assert service.works[work_id].attachments["data.csv"] == content.encode()
    assert service.status_calls[work_id] >= 1

    # Real files and a real generated-paper document now exist upstream.
    service.add_file(work_id, "outputs/research/results.csv", b"model,rmse\nlinear,0.12\n")
    service.add_file(work_id, "outputs/research/paper.md", b"# Generated paper\n")
    service.add_file(work_id, "code/analysis.py", b"print('real output')\n")
    service.complete(work_id)
    service.works[work_id].paper = {
        "sections": [{"key": "abstract", "text": "A real generated abstract."}],
        "outline": [{"key": "abstract"}],
    }
    service.works[work_id].assistant_reply = "已完成真实分析，结果见工作区文件。"

    refreshed = _run(owner, pid, run["id"])
    assert refreshed.status_code == 200
    assert refreshed.json()["status"] == "completed"
    assert refreshed.json()["research"] is not None
    assert refreshed.json()["reply"] == "已完成真实分析，结果见工作区文件。"

    outputs = _outputs(owner, pid, run["id"])
    assert outputs.status_code == 200
    listed = outputs.json()
    assert listed["upstream_available"] is True
    by_path = {item["path"]: item for item in listed["files"]}
    assert by_path["outputs/research/results.csv"]["size_bytes"] == len(
        b"model,rmse\nlinear,0.12\n"
    )
    assert by_path["outputs/research/paper.md"]["modified"] == 1_700_000_000.0
    assert all(item["imported"] is False for item in listed["files"])

    imported = _import(owner, pid, run["id"], include_paper=True)
    assert imported.status_code == 200, imported.text
    result = imported.json()
    imported_paths = {item["path"]: item for item in result["imported"]}
    assert (
        imported_paths["outputs/research/results.csv"]["sha256"]
        == hashlib.sha256(b"model,rmse\nlinear,0.12\n").hexdigest()
    )
    assert imported_paths["paper/document.json"]["kind"] == "paper"
    assert imported_paths["paper/document.json"]["filename"] == "paper.json"

    again = _import(owner, pid, run["id"], include_paper=True)
    assert again.status_code == 200
    assert again.json()["imported"] == []
    assert again.json()["skipped_existing"] >= 1

    output_id = imported_paths["outputs/research/results.csv"]["id"]
    download = owner.client.get(f"{_base(pid)}/runs/{run['id']}/outputs/{output_id}/download")
    assert download.status_code == 200
    assert download.headers["cache-control"] == "private, no-store"
    assert download.content == b"model,rmse\nlinear,0.12\n"


def test_polling_is_bounded_and_reports_the_real_failure(owner, service):
    service.message_behavior = "never_start"
    pid = owner.new_project()["id"]
    started = _start(owner, pid)
    assert started.status_code == 502, started.text
    assert started.json()["error"]["code"] == "paperagent_task_not_started"
    work_id = next(iter(service.works))
    assert service.status_calls[work_id] == 3  # exactly PAPERAGENT_POLL_MAX_ATTEMPTS
    runs = _runs(owner, pid).json()["items"]
    assert runs[0]["status"] == "failed"
    assert runs[0]["error_code"] == "paperagent_task_not_started"
    assert runs[0]["external_work_id"] == work_id


def test_upstream_message_rejection_and_auth_failure_are_surfaced(owner, service, settings):
    service.message_behavior = "error"
    pid = owner.new_project()["id"]
    rejected = _start(owner, pid)
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "paperagent_message_rejected"
    assert service.message_error in rejected.json()["error"]["message"]

    # A configured bearer token that upstream does not accept is a real auth failure, not a
    # pretend run.
    service.reset()
    settings.set(
        paperagent_token="wrong-token",
        paperagent_email="",
        paperagent_password="",
    )
    started = _start(owner, pid)
    assert started.status_code == 502, started.text
    assert started.json()["error"]["code"] == "paperagent_auth_failed"
    item = _runs(owner, pid).json()["items"][0]
    assert item["status"] == "failed" and item["error_code"] == "paperagent_auth_failed"


def test_failed_task_and_empty_workspace_never_fabricate_a_paper(owner, service):
    pid = owner.new_project()["id"]
    started = _start(owner, pid)
    assert started.status_code == 201, started.text
    run = started.json()
    work_id = run["external_work_id"]

    empty = _import(owner, pid, run["id"], include_paper=True)
    assert empty.status_code == 409
    assert empty.json()["error"]["code"] == "paperagent_no_outputs"

    service.fail_task(work_id, "upstream model gateway returned 502")
    refreshed = _run(owner, pid, run["id"])
    assert refreshed.status_code == 200
    body = refreshed.json()
    assert body["status"] == "failed"
    assert body["error_code"] == "paperagent_task_failed"
    assert "upstream model gateway returned 502" in body["error_message"]

    outputs = _outputs(owner, pid, run["id"]).json()
    assert outputs["files"] == [] and outputs["imported"] == []


def test_empty_placeholders_are_not_imported_as_results(owner, service):
    pid = owner.new_project()["id"]
    started = _start(owner, pid)
    assert started.status_code == 201, started.text
    run = started.json()
    work_id = run["external_work_id"]

    # Upstream creates an empty paper.md before the agent writes anything. Importing it would
    # make the UI report a successful result with zero content.
    service.add_file(work_id, "paper.md", b"")
    empty = _import(owner, pid, run["id"], include_paper=True)
    assert empty.status_code == 409
    assert empty.json()["error"]["code"] == "paperagent_no_outputs"
    assert empty.json()["error"]["details"] == {"empty_files": 1}

    listed = _outputs(owner, pid, run["id"]).json()
    assert [(item["path"], item["size_bytes"]) for item in listed["files"]] == [
        ("paper.md", 0)
    ]
    assert listed["imported"] == []


def test_references_must_belong_to_the_project(owner, service):
    pid = owner.new_project()["id"]
    other = owner.new_project()["id"]
    question = owner.client.post(
        f"/api/v1/projects/{other}/research-questions",
        json={"question": "Other project question"},
    ).json()
    task = owner.client.post(
        f"/api/v1/projects/{other}/tasks", json={"title": "Other project task"}
    ).json()

    assert _start(owner, pid, manuscript_question_id=question["id"]).status_code == 404
    assert _start(owner, pid, task_id=task["id"]).status_code == 404

    own_question = owner.client.post(
        f"/api/v1/projects/{pid}/research-questions",
        json={"question": "Own project question"},
    ).json()
    own_task = owner.client.post(
        f"/api/v1/projects/{pid}/tasks", json={"title": "Own project task"}
    ).json()
    accepted = _start(owner, pid, manuscript_question_id=own_question["id"], task_id=own_task["id"])
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["manuscript_question_id"] == own_question["id"]
    assert accepted.json()["task_id"] == own_task["id"]


def test_attachment_validation(owner, service):
    pid = owner.new_project()["id"]
    duplicate = _start(
        owner,
        pid,
        attachments=[("same.csv", b"a"), ("same.csv", b"b")],
    )
    assert duplicate.status_code == 422
    assert duplicate.json()["error"]["code"] == "paperagent_attachment_invalid"

    good = _start(
        owner,
        pid,
        attachments=[("good.csv", b"a,b\n1,2\n")],
    )
    assert good.status_code == 201, good.text

    bad_base64 = owner.client.post(
        _base(pid) + "/runs",
        json={
            "question": "q",
            "attachments": [{"filename": "bad.csv", "content_base64": "****"}],
        },
    )
    assert bad_base64.status_code == 422
    assert bad_base64.json()["error"]["code"] == "paperagent_attachment_invalid"

    # Pydantic rejects a path in the filename before any upstream call.
    nested = owner.client.post(
        _base(pid) + "/runs",
        json={
            "question": "q",
            "attachments": [{"filename": "nested/data.csv", "content_base64": "YQ=="}],
        },
    )
    assert nested.status_code == 422
    assert nested.json()["error"]["code"] == "validation_error"


def test_permissions_archived_and_private_headers(owner, outsider, service):
    project = owner.new_project()
    pid = project["id"]
    started = _start(owner, pid)
    assert started.status_code == 201, started.text
    run_id = started.json()["id"]
    viewer = add_member(owner, "viewer")

    for account, status in ((viewer, 200), (outsider, 404)):
        assert _status(account, pid).status_code == status
        assert _runs(account, pid).status_code == status
        assert _run(account, pid, run_id).status_code == status
        assert _outputs(account, pid, run_id).status_code == status

    assert viewer.client.post(_base(pid) + "/runs", json={"question": "x"}).status_code == 403
    assert outsider.client.post(_base(pid) + "/runs", json={"question": "x"}).status_code == 404
    assert _pause(viewer, pid, run_id).status_code == 403
    assert _import(viewer, pid, run_id, include_paper=False).status_code == 403

    listing = viewer.client.get(_base(pid) + "/runs")
    assert listing.headers["cache-control"] == "private, no-store"

    archived = owner.client.patch(
        f"/api/v1/projects/{pid}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200, archived.text
    assert _runs(owner, pid).status_code == 200
    assert _run(owner, pid, run_id).status_code == 200
    assert _start(owner, pid).status_code == 409
    assert _pause(owner, pid, run_id).status_code == 409
    assert _import(owner, pid, run_id, include_paper=False).status_code == 409


def test_pause_returns_the_upstream_state(owner, service):
    pid = owner.new_project()["id"]
    started = _start(owner, pid)
    assert started.status_code == 201
    run_id = started.json()["id"]
    paused = _pause(owner, pid, run_id)
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"
    assert service.calls["pause"] == 1

    service.reset()
    service.pause_behavior = "ineffective"
    started = _start(owner, pid)
    assert started.status_code == 201
    ineffective = _pause(owner, pid, started.json()["id"])
    assert ineffective.status_code == 409
    assert ineffective.json()["error"]["code"] == "paperagent_pause_ineffective"


def test_start_passes_template_mode_and_applies_setup_before_any_turn(owner, service):
    pid = owner.new_project()["id"]
    setup = {
        "literature_mode": "auto",
        "literature_query": "  graphene growth  ",
        "source_urls": ["https://example.org/paper.pdf", "https://example.org/paper.pdf"],
        "skill_keys": ["data.analysis", "data.analysis"],
        "compact_paper": False,
        "reuse_experience": False,
        "request_limit": 5,
        "timeout_seconds": 1.5,
        "output_token_limit": 1000,
        "total_token_limit": 2000,
        "cost_limit_usd": 2.5,
    }
    started = _start(
        owner,
        pid,
        template_id=11,
        output_mode="word",
        setup=setup,
        attachments=[("notes.txt", b"real bytes")],
    )
    assert started.status_code == 201, started.text
    work_id = started.json()["external_work_id"]
    work = service.works[work_id]
    assert work.template_id == 11
    assert work.output_mode == "word"
    assert work.setup is not None
    assert work.setup["literature_query"] == "graphene growth"
    assert work.setup["source_urls"] == ["https://example.org/paper.pdf"]
    assert work.setup["skill_keys"] == ["data.analysis"]
    assert work.setup["literature_mode"] == "auto"
    assert work.setup["compact_paper"] is False
    assert work.setup["reuse_experience"] is False
    assert work.setup["request_limit"] == 5
    assert work.setup["timeout_seconds"] == 1.5
    assert work.setup["cost_limit_usd"] == 2.5
    # Upstream refuses setup after research starts. The caller must configure first, then
    # upload, then submit the first turn.
    assert work.events == ["create", "setup", "attachment", "message"]


def test_setup_rejection_is_explicit_and_leaves_no_message(owner, service):
    service.setup_behavior = "reject"
    pid = owner.new_project()["id"]
    started = _start(owner, pid, setup={"skill_keys": ["unknown"]})
    assert started.status_code == 422, started.text
    error = started.json()["error"]
    assert error["code"] == "paperagent_setup_rejected"
    assert "未知的技能" in error["message"]
    run_id = error["details"]["run_id"]

    work = next(iter(service.works.values()))
    assert work.setup is None
    assert work.events == ["create"]
    assert work.messages == []
    item = _runs(owner, pid).json()["items"][0]
    assert item["id"] == run_id
    assert item["status"] == "failed"
    assert item["error_code"] == "paperagent_setup_rejected"
    outputs = _outputs(owner, pid, run_id).json()
    assert outputs["upstream_available"] is True
    assert outputs["files"] == [] and outputs["imported"] == []


def test_work_creation_errors_keep_their_real_status(owner, service):
    pid = owner.new_project()["id"]
    cases = [
        (
            "template_missing",
            404,
            404,
            "paperagent_template_not_found",
            {"template_id": 99},
        ),
        (
            "template_forbidden",
            403,
            403,
            "paperagent_template_forbidden",
            {"template_id": 1},
        ),
        ("bad_output", 422, 400, "paperagent_work_rejected", {}),
    ]
    for behavior, status, upstream_status, code, extra in cases:
        service.create_behavior = behavior
        started = _start(owner, pid, **extra)
        assert started.status_code == status, (behavior, started.text)
        assert started.json()["error"]["code"] == code
        assert started.json()["error"]["details"]["upstream_status"] == upstream_status
    assert service.works == {}


def test_template_run_input_validation_is_bounded(owner, service):
    pid = owner.new_project()["id"]
    assert _start(owner, pid, output_mode="pdf").status_code == 422
    assert _start(owner, pid, template_id=0).status_code == 422
    assert _start(owner, pid, setup={"source_urls": ["ftp://example.org/x"]}).status_code == 422
    assert _start(owner, pid, setup={"literature_query": "two\nlines"}).status_code == 422
    assert _start(owner, pid, setup={"skill_keys": ["  "]}).status_code == 422
    assert service.calls.get("create_work", 0) == 0


def test_templates_are_merged_deduplicated_and_report_unavailability(owner, service, settings):
    pid = owner.new_project()["id"]
    listed = _templates(owner, pid)
    assert listed.status_code == 200, listed.text
    assert listed.headers["cache-control"] == "private, no-store"
    body = listed.json()
    assert body["configured"] is True
    assert body["upstream_available"] is True
    assert [item["id"] for item in body["items"]] == [11, 7]
    own, public = body["items"]
    assert own["name"] == "自定义实验报告"
    assert own["output_format"] == "markdown" and own["is_public"] is True
    assert public["name"] == "IEEE 会议模板"
    assert public["category"] == "conference" and public["output_format"] == "latex"
    assert "file_path" not in public

    settings.set(paperagent_token="wrong-token", paperagent_email="", paperagent_password="")
    rejected = _templates(owner, pid).json()
    assert rejected["configured"] is True
    assert rejected["upstream_available"] is False
    assert rejected["error_code"] == "paperagent_auth_failed"
    assert rejected["items"] == []

    _unconfigured(settings)
    missing = _templates(owner, pid).json()
    assert missing["configured"] is False
    assert missing["upstream_available"] is False
    assert missing["error_code"] == "paperagent_not_configured"


def test_experiments_expose_policy_and_comparisons(owner, service):
    pid = owner.new_project()["id"]
    started = _start(owner, pid)
    assert started.status_code == 201, started.text
    run_id = started.json()["id"]
    work_id = started.json()["external_work_id"]
    service.works[work_id].experiments = {
        "policy": {"enabled": True, "spec": {"metric": "rmse"}, "version": 3},
        "files": [{"path": "data.csv", "sha256": "abc"}, "junk"],
        "comparisons": [
            {"task_id": "t1", "metric": "rmse", "historical": True, "input_current": True},
            7,
        ],
    }
    listed = _experiments(owner, pid, run_id)
    assert listed.status_code == 200, listed.text
    assert listed.headers["cache-control"] == "private, no-store"
    body = listed.json()
    assert body["run_id"] == run_id
    assert body["upstream_available"] is True
    assert body["policy"] == {"enabled": True, "spec": {"metric": "rmse"}, "version": 3}
    assert body["files"] == [{"path": "data.csv", "sha256": "abc"}]
    assert body["comparisons"] == [
        {"task_id": "t1", "metric": "rmse", "historical": True, "input_current": True}
    ]


def test_experiments_for_an_unstarted_run_are_explicit(owner, settings):
    settings.set(
        paperagent_base_url="http://127.0.0.1:9",
        paperagent_email="",
        paperagent_password="",
        paperagent_token="not-a-real-token",
        paperagent_timeout_seconds=0.5,
        paperagent_message_timeout_seconds=0.2,
        paperagent_poll_max_attempts=2,
    )
    pid = owner.new_project()["id"]
    started = _start(owner, pid)
    assert started.status_code == 503, started.text
    run_id = started.json()["error"]["details"]["run_id"]
    body = _experiments(owner, pid, run_id).json()
    assert body["upstream_available"] is False
    assert body["error_code"] == "paperagent_not_started"
    assert body["policy"] == {} and body["comparisons"] == []
