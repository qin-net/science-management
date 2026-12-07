"""LAB-06/07/10: versioned code files, diffs, Git patch export and grounded AI suggestions.

Real PostgreSQL and the local fake language model. Nothing executes user code or a Git
binary; every AI quote is checked against the exact snapshot sent to the model.
"""

import hashlib
import json
import uuid

import pytest
from sqlalchemy import text

from researchos.db import get_engine
from researchos.errors import ApiError
from tests.conftest import add_member
from tests.fake_model import ModelReply, message_reply

BASE = "/api/v1/projects"


def files_url(project_id: str) -> str:
    return f"{BASE}/{project_id}/code/files"


def assist_url(project_id: str) -> str:
    return f"{BASE}/{project_id}/code/assist"


def create_file(account, project_id: str, path: str, content: str = "", **extra):
    return account.client.post(
        files_url(project_id),
        json={"path": path, "content": content, **extra},
    )


def model_calls() -> list[dict]:
    with get_engine().begin() as conn:
        rows = conn.execute(
            text("SELECT kind, status, error_class FROM model_calls ORDER BY created_at")
        ).mappings()
        return [dict(row) for row in rows]


def test_file_crud_versions_are_immutable(owner, outsider):
    """L1: create/read/save/restore append versions; old snapshots never change."""
    project = owner.new_project()
    pid = project["id"]
    viewer = add_member(owner, "viewer")
    url = files_url(pid)

    assert viewer.client.post(url, json={"path": "src/main.py"}).status_code == 403
    assert outsider.client.get(url).status_code == 404

    for bad in (
        "/etc/passwd",
        "../secret.py",
        "src\\main.py",
        "src//main.py",
        ".",
        "src/",
        "a" * 101 + "/file.py",
        "/".join(["d"] * 9) + "/file.py",
        "src/main file.py",
    ):
        response = owner.client.post(url, json={"path": bad, "content": ""})
        assert response.status_code == 422, (bad, response.text)
    assert (
        owner.client.post(url, json={"path": "big.py", "content": "a" * 200_001}).status_code
        == 422
    )

    created = create_file(owner, pid, "src/main.py", "print('v1')\n", source_url="https://git.example/repo")
    assert created.status_code == 201, created.text
    first = created.json()
    assert first["version"] == 1
    assert first["language"] == "python"
    assert first["source_url"] == "https://git.example/repo"
    assert len(first["sha256"]) == 64 and first["size_bytes"] == len(b"print('v1')\n")
    assert create_file(owner, pid, "src/main.py", "other").status_code == 409

    listed = viewer.client.get(url)
    assert listed.status_code == 200
    assert listed.headers["cache-control"] == "private, no-store"
    assert [item["path"] for item in listed.json()["items"]] == ["src/main.py"]

    content = viewer.client.get(f"{url}/content", params={"path": "src/main.py"})
    assert content.status_code == 200
    assert content.json() == first
    assert content.headers["cache-control"] == "private, no-store"

    history = viewer.client.get(f"{url}/versions", params={"path": "src/main.py"})
    assert history.status_code == 200
    assert [item["version"] for item in history.json()["items"]] == [1]

    stale = owner.client.put(
        url,
        json={"path": "src/main.py", "content": "print('v2')\n", "expected_version": 2},
    )
    assert stale.status_code == 409 and stale.json()["error"]["details"]["current_version"] == 1

    updated = owner.client.put(
        url,
        json={
            "path": "src/main.py",
            "content": "print('v2')\n",
            "expected_version": 1,
            "message": "second",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == 2 and updated.json()["message"] == "second"

    old = viewer.client.get(
        f"{url}/content", params={"path": "src/main.py", "version": 1}
    )
    assert old.json()["version"] == 1 and old.json()["content"] == "print('v1')\n"
    current = viewer.client.get(f"{url}/content", params={"path": "src/main.py"})
    assert current.json()["version"] == 2 and current.json()["content"] == "print('v2')\n"

    restored = viewer.client.post(
        f"{url}/restore",
        json={"path": "src/main.py", "version": 1, "expected_version": 2},
    )
    assert restored.status_code == 403
    restored = owner.client.post(
        f"{url}/restore",
        json={"path": "src/main.py", "version": 1, "expected_version": 2},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["version"] == 3
    assert restored.json()["content"] == "print('v1')\n"
    assert "恢复" in restored.json()["message"]

    versions = viewer.client.get(f"{url}/versions", params={"path": "src/main.py"}).json()
    assert [item["version"] for item in versions["items"]] == [3, 2, 1]
    assert viewer.client.get(f"{url}/content", params={"path": "src/main.py", "version": 2}).json()[
        "content"
    ] == "print('v2')\n"


def test_file_tree_languages_and_bounds(owner, monkeypatch):
    """L2: tree listing, language detection, path depth and the 500-file cap."""
    from researchos import code_workspace

    pid = owner.new_project()["id"]
    samples = {
        "src/train.py": "python",
        "src/model/net.ts": "typescript",
        "docs/README.md": "markdown",
        ".gitignore": "plaintext",
        "Dockerfile": "dockerfile",
        "config.yaml": "yaml",
        "notes.txt": "plaintext",
    }
    for path, _language in samples.items():
        response = create_file(owner, pid, path, "# content\n")
        assert response.status_code == 201, response.text

    listed = owner.client.get(files_url(pid)).json()["items"]
    assert {item["path"]: item["language"] for item in listed} == samples
    assert [item["path"] for item in listed] == sorted(samples)

    monkeypatch.setattr(code_workspace, "MAX_FILES", 7)
    limited = create_file(owner, pid, "one.py", "")
    assert limited.status_code == 422
    assert limited.json()["error"]["code"] == "code_file_limit"


def test_diff_restore_and_git_patch_export(owner):
    """L3: unified diff, immutable restore and a standard diff --git export."""
    project = owner.new_project()
    pid = project["id"]
    viewer = add_member(owner, "viewer")
    url = files_url(pid)

    created = create_file(owner, pid, "src/main.py", "value = 1\n")
    assert created.status_code == 201
    first = created.json()
    updated = owner.client.put(
        url,
        json={
            "path": "src/main.py",
            "content": "value = 2\nprint(value)\n",
            "expected_version": 1,
            "message": "change value",
        },
    )
    assert updated.status_code == 200
    second = updated.json()

    diff = viewer.client.get(
        f"{BASE}/{pid}/code/diff",
        params={"path": "src/main.py", "from_version": 1, "to_version": 2},
    )
    assert diff.status_code == 200
    body = diff.json()
    assert body["added_lines"] == 2 and body["removed_lines"] == 1
    assert "--- a/src/main.py" in body["unified_diff"]
    assert "+++ b/src/main.py" in body["unified_diff"]
    assert "-value = 1" in body["unified_diff"] and "+value = 2" in body["unified_diff"]
    assert viewer.client.get(
        f"{BASE}/{pid}/code/diff",
        params={"path": "src/main.py", "from_version": 1, "to_version": 99},
    ).status_code == 404

    restored = owner.client.post(
        f"{url}/restore",
        json={"path": "src/main.py", "version": 1, "expected_version": 2},
    )
    assert restored.status_code == 200 and restored.json()["version"] == 3
    assert restored.json()["content"] == "value = 1\n"

    status = viewer.client.get(f"{BASE}/{pid}/code/git/status")
    assert status.status_code == 200
    assert status.json()["mode"] == "patch_export"
    assert status.json()["external_git_configured"] is False
    assert status.json()["file_count"] == 1
    assert status.json()["commit_count"] == 3
    assert len(status.json()["latest_commit"]) == 40

    commits = viewer.client.get(f"{BASE}/{pid}/code/git/commits").json()["items"]
    assert len(commits) == 3
    assert all(len(item["commit"]) == 40 and item["file_count"] == 1 for item in commits)
    assert commits[0]["change_set_id"] == restored.json()["change_set_id"]

    create_patch = viewer.client.get(
        f"{BASE}/{pid}/code/git/commits/{first['change_set_id']}/patch"
    )
    assert create_patch.status_code == 200
    assert create_patch.headers["content-type"].startswith("text/x-diff")
    assert create_patch.headers["cache-control"] == "private, no-store"
    assert len(create_patch.headers["x-researchos-commit"]) == 40
    patch = create_patch.text
    assert "diff --git a/src/main.py b/src/main.py" in patch
    assert "new file mode 100644" in patch
    assert "--- /dev/null" in patch and "+++ b/src/main.py" in patch
    assert "+value = 1" in patch

    update_patch = viewer.client.get(
        f"{BASE}/{pid}/code/git/commits/{second['change_set_id']}/patch"
    )
    assert update_patch.status_code == 200
    assert "index " in update_patch.text
    assert "-value = 1" in update_patch.text and "+value = 2" in update_patch.text

    assert (
        owner.client.get(
            f"{BASE}/{pid}/code/git/commits/00000000-0000-0000-0000-000000000000/patch"
        ).status_code
        == 404
    )


def test_permissions_archive_and_private_headers(owner, outsider, model_api):
    """L4: viewer read, member write, outsider 404, archived 409, UTC and no-store headers."""
    project = owner.new_project()
    pid = project["id"]
    viewer = add_member(owner, "viewer")
    url = files_url(pid)
    created = create_file(owner, pid, "main.py", "print(1)\n")
    assert created.status_code == 201

    assert viewer.client.get(url).status_code == 200
    assert viewer.client.get(f"{url}/content", params={"path": "main.py"}).status_code == 200
    assert viewer.client.get(f"{url}/versions", params={"path": "main.py"}).status_code == 200
    assert viewer.client.get(f"{BASE}/{pid}/code/git/status").status_code == 200
    assert viewer.client.get(f"{BASE}/{pid}/code/git/commits").status_code == 200
    assert (
        viewer.client.put(
            url, json={"path": "main.py", "content": "x", "expected_version": 1}
        ).status_code
        == 403
    )
    assert (
        viewer.client.post(
            assist_url(pid),
            json={"path": "main.py", "action": "explain", "instruction": "解释"},
        ).status_code
        == 403
    )

    for path in (
        url,
        f"{url}/content?path=main.py",
        f"{url}/versions?path=main.py",
        f"{BASE}/{pid}/code/git/status",
        f"{BASE}/{pid}/code/git/commits",
    ):
        assert outsider.client.get(path).status_code == 404
    assert (
        outsider.client.put(
            url, json={"path": "main.py", "content": "x", "expected_version": 1}
        ).status_code
        == 404
    )

    archived = owner.client.patch(
        f"{BASE}/{pid}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert archived.status_code == 200, archived.text
    assert (
        owner.client.put(
            url, json={"path": "main.py", "content": "x", "expected_version": 1}
        ).status_code
        == 409
    )
    assert create_file(owner, pid, "new.py").status_code == 409
    assert (
        owner.client.post(
            assist_url(pid),
            json={"path": "main.py", "action": "explain", "instruction": "解释"},
        ).status_code
        == 409
    )
    assert viewer.client.get(f"{url}/content", params={"path": "main.py"}).status_code == 200
    assert len(model_api.calls) == 0


def test_ai_grounding_drops_invented_quotes(owner, model_api):
    """L5: only verbatim quotes survive; explanations cite the exact line; the file is untouched."""
    pid = owner.new_project()["id"]
    content = "def compute(x):\n    return x + 1\n"
    assert create_file(owner, pid, "src/compute.py", content).status_code == 201

    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "answerable": True,
                    "summary": "函数把输入加一后返回。",
                    "suggestions": [
                        {
                            "title": "返回值",
                            "explanation": "第二行直接返回 x + 1。",
                            "evidence": [{"quote": "return x + 1"}],
                            "proposed_code": "",
                        },
                        {
                            "title": "编造的错误",
                            "explanation": "这段代码会抛出 NotImplementedError。",
                            "evidence": [{"quote": "raise NotImplementedError"}],
                            "proposed_code": "",
                        },
                    ],
                    "proposed_content": "def compute(x):\n    return x + 2\n",
                    "caveats": ["没有异常处理。"],
                }
            )
        )
    )
    response = owner.client.post(
        assist_url(pid),
        json={
            "path": "src/compute.py",
            "action": "explain",
            "instruction": "解释返回值，并指出可能的问题。",
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["answerable"] is True
    assert len(body["suggestions"]) == 1
    assert body["suggestions"][0]["evidence"] == [{"line": 2, "quote": "return x + 1"}]
    assert body["dropped_evidence"] == 1
    # An explanation never smuggles a replacement file, and no correctness claim is served.
    assert body["proposed_content"] is None
    assert "未在 ResearchOS 中执行" in body["disclaimer"]
    assert "不保证" in body["disclaimer"]
    assert "没有异常处理。" in body["caveats"]
    assert body["usage"] == {"input_tokens": 10, "output_tokens": 5}
    assert body["model"] == "claude-sonnet-5-5"

    prompt = model_api.calls[0].body["messages"][0]["content"]
    assert "<file" in prompt and "return x + 1" in prompt and 'action="explain"' in prompt
    assert prompt.index("return x + 1") > prompt.index("<file")
    assert [row["kind"] for row in model_calls()] == ["summary"]
    assert [row["status"] for row in model_calls()] == ["succeeded"]

    current = owner.client.get(
        files_url(pid) + "/content", params={"path": "src/compute.py"}
    ).json()
    assert current["content"] == content and current["version"] == 1


def test_ai_unsupported_output_and_model_failures(owner, model_api):
    """L6: fabricated-only output, non-JSON, upstream failure and an unanswerable reply."""
    pid = owner.new_project()["id"]
    content = "def compute(x):\n    return x + 1\n"
    create_file(owner, pid, "src/compute.py", content)
    request = {
        "path": "src/compute.py",
        "action": "debug",
        "instruction": "查找可能的错误。",
    }

    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "answerable": True,
                    "summary": "可能有问题。",
                    "suggestions": [
                        {
                            "title": "无依据",
                            "explanation": "这里会失败。",
                            "evidence": [{"quote": "the file never says this"}],
                            "proposed_code": "",
                        }
                    ],
                    "proposed_content": "",
                    "caveats": [],
                }
            )
        )
    )
    unsupported = owner.client.post(assist_url(pid), json=request)
    assert unsupported.status_code == 502
    assert unsupported.json()["error"]["code"] == "lab_code_unsupported_output"
    assert [row["status"] for row in model_calls()] == ["failed"]

    model_api.queue_reply(message_reply(text="not json"))
    bad = owner.client.post(assist_url(pid), json=request)
    assert bad.status_code == 502 and bad.json()["error"]["code"] == "model_bad_output"

    model_api.queue_reply(ModelReply(500, {"type": "error"}))
    down = owner.client.post(assist_url(pid), json=request)
    assert down.status_code == 502 and down.json()["error"]["code"] == "model_unavailable"

    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "answerable": False,
                    "summary": "当前文件没有足够信息判断运行时错误。",
                    "suggestions": [],
                    "proposed_content": "",
                    "caveats": [],
                }
            )
        )
    )
    unanswerable = owner.client.post(assist_url(pid), json=request)
    assert unanswerable.status_code == 200
    assert unanswerable.json()["answerable"] is False
    assert unanswerable.json()["suggestions"] == []
    assert any("不足以" in caveat for caveat in unanswerable.json()["caveats"])
    assert [row["status"] for row in model_calls()] == ["failed", "failed", "failed", "succeeded"]


def test_ai_generate_is_a_draft_and_version_grounding(owner, model_api):
    """L7: generated code is not persisted; older versions only accept their own quotes."""
    pid = owner.new_project()["id"]
    url = files_url(pid)
    first = create_file(owner, pid, "src/main.py", "print('v1')\n").json()
    second = owner.client.put(
        url,
        json={
            "path": "src/main.py",
            "content": "print('v2')\n",
            "expected_version": 1,
            "message": "v2",
        },
    ).json()

    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "answerable": True,
                    "summary": "这是一个未验证的改写草案。",
                    "suggestions": [],
                    "proposed_content": "print('generated')\n",
                    "caveats": ["需要人工确认。"],
                }
            )
        )
    )
    generated = owner.client.post(
        assist_url(pid),
        json={
            "path": "src/main.py",
            "version": second["version"],
            "action": "generate",
            "instruction": "改写输出内容。",
        },
    )
    assert generated.status_code == 200, generated.text
    assert generated.json()["proposed_content"] == "print('generated')\n"
    assert generated.json()["suggestions"] == []
    saved = owner.client.get(f"{url}/content", params={"path": "src/main.py"}).json()
    assert saved["version"] == 2 and saved["content"] == "print('v2')\n"

    # A quote from v2 is not accepted when the caller explicitly grounds on v1.
    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "answerable": True,
                    "summary": "引用新版本内容。",
                    "suggestions": [
                        {
                            "title": "跨版本引用",
                            "explanation": "这是 v2 的内容。",
                            "evidence": [{"quote": "print('v2')"}],
                            "proposed_code": "",
                        }
                    ],
                    "proposed_content": "",
                    "caveats": [],
                }
            )
        )
    )
    wrong_version = owner.client.post(
        assist_url(pid),
        json={
            "path": "src/main.py",
            "version": first["version"],
            "action": "explain",
            "instruction": "解释这行。",
        },
    )
    assert wrong_version.status_code == 502
    assert wrong_version.json()["error"]["code"] == "lab_code_unsupported_output"
    prompt = model_api.calls[-1].body["messages"][0]["content"]
    assert "print('v1')" in prompt and "print('v2')" not in prompt

    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "answerable": True,
                    "summary": "第一版输出 v1。",
                    "suggestions": [
                        {
                            "title": "输出内容",
                            "explanation": "这一行输出 v1。",
                            "evidence": [{"quote": "print('v1')"}],
                            "proposed_code": "",
                        }
                    ],
                    "proposed_content": "",
                    "caveats": [],
                }
            )
        )
    )
    correct_version = owner.client.post(
        assist_url(pid),
        json={
            "path": "src/main.py",
            "version": first["version"],
            "action": "explain",
            "instruction": "解释这行。",
        },
    )
    assert correct_version.status_code == 200
    assert correct_version.json()["version"] == 1
    assert correct_version.json()["sha256"] == first["sha256"]


def test_ai_rejects_oversized_context_and_invalid_instruction(owner, model_api, settings):
    """L8: bounded prompt, non-empty instruction and no model call on rejection."""
    pid = owner.new_project()["id"]
    create_file(owner, pid, "src/main.py", "x = 1\n")
    base = {
        "path": "src/main.py",
        "action": "explain",
        "instruction": "解释。",
    }
    settings.set(model_context_chars=10)
    too_large = owner.client.post(assist_url(pid), json=base)
    assert too_large.status_code == 422
    assert too_large.json()["error"]["code"] == "context_too_large"
    assert len(model_api.calls) == 0

    blank = owner.client.post(assist_url(pid), json={**base, "instruction": "   "})
    assert blank.status_code == 422
    assert blank.json()["error"]["code"] == "code_instruction_invalid"
    assert len(model_api.calls) == 0


def test_pure_text_and_grounding_helpers_are_deterministic():
    """L9: CRLF/CR/CJK line numbers, newline variants, sanitising and bounded markers."""
    from researchos import code_workspace as cw

    content = "a\r\nb\r\nc"
    assert [cw.line_number_at(content, offset) for offset in (0, 3, 6)] == [1, 2, 3]
    assert cw.line_number_at("a\rb", 2) == 2
    assert cw.line_number_at("α\nβ", 2) == 2

    # A model quote spelled with LF still grounds against a CRLF snapshot, and the evidence
    # echoes the stored CRLF text rather than the model's spelling.
    span = cw.find_quote_span(content, "b\nc")
    assert span == (3, 7)
    assert content[span[0] : span[1]] == "b\r\nc"
    assert cw.find_quote_span(content, "invented line") is None

    assert cw.bound_text("abcdef", 5, "...") == "ab..."
    assert cw.bound_text("abc", 10, "...") == "abc"
    assert cw.bound_text("abcdef", 2, "...") == ".."

    assert cw.stored_text("中文\r\n保留") == "中文\r\n保留"
    with pytest.raises(ApiError):
        cw.stored_text("bad\x00byte")
    with pytest.raises(ApiError):
        cw.stored_text("bad\ud800byte")

    cleaned = cw.sanitize_text("前\r\n\ud800后")
    cleaned.encode("utf-8")  # no surrogate can leave the helper
    assert "\ud800" not in cleaned
    assert "\r\n" in cleaned and cleaned.startswith("前") and cleaned.endswith("后")

    decoded = cw.sanitize_text(b"ok\xff\r\n")
    decoded.encode("utf-8")
    assert decoded.startswith("ok") and decoded.endswith("\r\n")
    assert cw.text_sha256(b"abc") == hashlib.sha256(b"abc").hexdigest()
    assert cw.text_size(b"abc") == 3


def test_crlf_cjk_binary_and_max_content(owner):
    """L10: CRLF/CJK bytes survive exactly; binary and invalid UTF-8 are rejected clearly."""
    pid = owner.new_project()["id"]
    url = files_url(pid)
    content = "第一行\r\n第二行 = '值'\r\n"
    created = create_file(owner, pid, "src/crlf.py", content)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["content"] == content
    assert body["sha256"] == hashlib.sha256(content.encode("utf-8")).hexdigest()
    assert body["size_bytes"] == len(content.encode("utf-8"))
    assert owner.client.get(f"{url}/content", params={"path": "src/crlf.py"}).json() == body

    assert create_file(owner, pid, "bin.dat", "a\x00b").status_code == 422
    # A raw JSON body can carry a lone surrogate escape that ordinary json.dumps refuses.
    raw = b'{"path":"surrogate.txt","content":"pre\\ud800post"}'
    rejected = owner.client.post(
        url, content=raw, headers={"content-type": "application/json"}
    )
    assert rejected.status_code == 422

    exactly = "x" * 200_000  # the documented cap boundary, a single very long line
    accepted = create_file(owner, pid, "long.txt", exactly)
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["size_bytes"] == 200_000
    assert owner.client.get(f"{url}/content", params={"path": "long.txt"}).json()[
        "content"
    ] == exactly
    assert create_file(owner, pid, "too-long.txt", "x" * 200_001).status_code == 422


def test_huge_diff_and_patch_are_bounded_with_markers(owner, monkeypatch):
    """L11: rendered diff and patch obey their caps and say so explicitly."""
    from researchos import code_workspace

    pid = owner.new_project()["id"]
    url = files_url(pid)
    original = "".join(f"value_number_{number:02d} = {number}\n" for number in range(30))
    first = create_file(owner, pid, "src/main.py", original)
    assert first.status_code == 201, first.text
    changed = original.replace("value_number_00 = 0", "value_number_00 = 999")
    updated = owner.client.put(
        url,
        json={
            "path": "src/main.py",
            "content": changed,
            "expected_version": 1,
            "message": "long change",
        },
    )
    assert updated.status_code == 200, updated.text

    monkeypatch.setattr(code_workspace, "MAX_DIFF_CHARS", 80)
    diff = owner.client.get(
        f"{BASE}/{pid}/code/diff",
        params={"path": "src/main.py", "from_version": 1, "to_version": 2},
    )
    assert diff.status_code == 200
    text = diff.json()["unified_diff"]
    assert code_workspace.DIFF_TRUNCATION_MARKER in text
    assert len(text) <= 80
    assert diff.headers["x-researchos-truncated"] == "true"

    monkeypatch.setattr(code_workspace, "MAX_PATCH_CHARS", 120)
    patch = owner.client.get(
        f"{BASE}/{pid}/code/git/commits/{updated.json()['change_set_id']}/patch"
    )
    assert patch.status_code == 200
    assert code_workspace.PATCH_TRUNCATION_MARKER in patch.text
    assert len(patch.text) <= 120
    assert patch.headers["x-researchos-truncated"] == "true"


def test_interleaved_restore_and_save_do_not_overwrite(owner):
    """L12: a restore and a save prepared against the same version cannot both win."""
    pid = owner.new_project()["id"]
    url = files_url(pid)
    assert create_file(owner, pid, "src/main.py", "v1\n").status_code == 201
    assert owner.client.put(
        url,
        json={"path": "src/main.py", "content": "v2\n", "expected_version": 1},
    ).status_code == 200

    stale_restore = owner.client.post(
        f"{url}/restore",
        json={"path": "src/main.py", "version": 1, "expected_version": 1},
    )
    assert stale_restore.status_code == 409
    assert stale_restore.json()["error"]["details"]["current_version"] == 2

    assert owner.client.put(
        url,
        json={"path": "src/main.py", "content": "v3\n", "expected_version": 2},
    ).status_code == 200
    stale_save = owner.client.put(
        url,
        json={"path": "src/main.py", "content": "overwrite\n", "expected_version": 2},
    )
    assert stale_save.status_code == 409
    assert stale_save.json()["error"]["details"]["current_version"] == 3

    restored = owner.client.post(
        f"{url}/restore",
        json={"path": "src/main.py", "version": 2, "expected_version": 3},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["version"] == 4 and restored.json()["content"] == "v2\n"
    versions = owner.client.get(
        f"{url}/versions", params={"path": "src/main.py"}
    ).json()["items"]
    assert [item["version"] for item in versions] == [4, 3, 2, 1]


def test_restore_and_patch_reject_a_missing_parent(owner):
    """L13: pruned history fails loudly instead of becoming a fake new file."""
    pid = owner.new_project()["id"]
    url = files_url(pid)
    first = create_file(owner, pid, "src/main.py", "v1\n")
    assert first.status_code == 201
    second = owner.client.put(
        url,
        json={"path": "src/main.py", "content": "v2\n", "expected_version": 1},
    )
    assert second.status_code == 200
    third = owner.client.put(
        url,
        json={"path": "src/main.py", "content": "v3\n", "expected_version": 2},
    )
    assert third.status_code == 200

    with get_engine().begin() as conn:
        conn.execute(
            text(
                "DELETE FROM code_file_versions "
                "WHERE project_id = :project AND path = :path AND version = 2"
            ),
            {"project": uuid.UUID(pid), "path": "src/main.py"},
        )

    restore = owner.client.post(
        f"{url}/restore",
        json={"path": "src/main.py", "version": 1, "expected_version": 3},
    )
    assert restore.status_code == 409
    assert restore.json()["error"]["code"] == "code_parent_missing"
    assert restore.json()["error"]["details"]["missing_version"] == 2

    patch = owner.client.get(
        f"{BASE}/{pid}/code/git/commits/{third.json()['change_set_id']}/patch"
    )
    assert patch.status_code == 409
    assert patch.json()["error"]["code"] == "code_parent_missing"

    # The original creation change set has no parent, so it is still exportable.
    creation = owner.client.get(
        f"{BASE}/{pid}/code/git/commits/{first.json()['change_set_id']}/patch"
    )
    assert creation.status_code == 200
    assert "new file mode 100644" in creation.text

    # Reading the remaining snapshots is unaffected; only operations that need the lineage
    # fail.
    assert owner.client.get(
        f"{url}/content", params={"path": "src/main.py", "version": 3}
    ).status_code == 200


def test_file_cap_boundary_is_exact(owner, monkeypatch):
    """L14: exactly the cap is allowed; only a new path beyond it is refused."""
    from researchos import code_workspace

    pid = owner.new_project()["id"]
    monkeypatch.setattr(code_workspace, "MAX_FILES", 2)
    assert create_file(owner, pid, "a.py", "a\n").status_code == 201
    assert create_file(owner, pid, "b.py", "b\n").status_code == 201
    denied = create_file(owner, pid, "c.py", "c\n")
    assert denied.status_code == 422
    assert denied.json()["error"]["code"] == "code_file_limit"
    # Existing paths can still append versions at the cap.
    updated = owner.client.put(
        files_url(pid),
        json={"path": "a.py", "content": "a2\n", "expected_version": 1},
    )
    assert updated.status_code == 200


def test_ai_grounds_crlf_cjk_and_reports_mixed_evidence(owner, model_api):
    """L15: CRLF/CJK lines ground deterministically; valid and invalid quotes are separated."""
    pid = owner.new_project()["id"]
    content = "第一行\r\n第二行 return x + 1\r\n第三行 中文\r\n"
    assert create_file(owner, pid, "src/ground.py", content).status_code == 201
    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "answerable": True,
                    "summary": "逐行解释。",
                    "suggestions": [
                        {
                            "title": "跨行引用",
                            "explanation": "第二行返回加一。",
                            # LF spelling of a CRLF break must still ground at line 2.
                            "evidence": [{"quote": "第二行 return x + 1\n第三行 中文"}],
                            "proposed_code": "",
                        },
                        {
                            "title": "混合引用",
                            "explanation": "第三行包含中文。",
                            "evidence": [
                                {"quote": "第三行 中文"},
                                {"quote": "这里不存在的内容"},
                            ],
                            "proposed_code": "",
                        },
                    ],
                    "proposed_content": "",
                    "caveats": [],
                }
            )
        )
    )
    response = owner.client.post(
        assist_url(pid),
        json={
            "path": "src/ground.py",
            "action": "explain",
            "instruction": "解释每一行。",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["evidence"] for item in body["suggestions"]] == [
        [{"line": 2, "quote": "第二行 return x + 1\r\n第三行 中文"}],
        [{"line": 3, "quote": "第三行 中文"}],
    ]
    assert body["dropped_evidence"] == 1
    assert any("已丢弃 1 条" in caveat for caveat in body["caveats"])
    prompt = model_api.calls[0].body["messages"][0]["content"]
    assert "第一行" in prompt and "\r\n" in prompt
    assert owner.client.get(
        files_url(pid) + "/content", params={"path": "src/ground.py"}
    ).json()["content"] == content


def test_ai_malformed_schema_variants_are_model_bad_output(owner, model_api):
    """L16: every near-miss shape is rejected as bad output, never coerced or fabricated."""
    pid = owner.new_project()["id"]
    assert create_file(owner, pid, "src/main.py", "x = 1\n").status_code == 201
    request = {"path": "src/main.py", "action": "explain", "instruction": "解释。"}
    variants = [
        {
            "answerable": True,
            "summary": "s",
            "suggestions": "not-a-list",
            "proposed_content": "",
            "caveats": [],
        },
        {
            "answerable": True,
            "summary": "s",
            "suggestions": [
                {"title": "t", "explanation": "e", "evidence": "q", "proposed_code": ""}
            ],
            "proposed_content": "",
            "caveats": [],
        },
        {
            "answerable": True,
            "summary": "s",
            "suggestions": [
                {
                    "title": "t",
                    "explanation": "e",
                    "evidence": [{"quote": 7}],
                    "proposed_code": "",
                }
            ],
            "proposed_content": "",
            "caveats": [],
        },
        {
            "answerable": True,
            "summary": "s",
            "suggestions": [],
            "proposed_content": None,
            "caveats": [],
        },
        {
            "answerable": True,
            "summary": "s",
            "suggestions": [],
            "proposed_content": "",
            "caveats": [],
            "extra": "forbidden",
        },
    ]
    for variant in variants:
        model_api.queue_reply(message_reply(text=json.dumps(variant)))
        response = owner.client.post(assist_url(pid), json=request)
        assert response.status_code == 502, response.text
        assert response.json()["error"]["code"] == "model_bad_output"
    assert [row["status"] for row in model_calls()] == ["failed"] * len(variants)


def test_ai_suggested_content_is_truncated_with_a_marker(owner, model_api, monkeypatch):
    """L17: an oversized draft is explicitly cut; it is still never persisted."""
    from researchos import code_workspace

    pid = owner.new_project()["id"]
    assert create_file(owner, pid, "src/main.py", "x = 1\n").status_code == 201
    monkeypatch.setattr(code_workspace, "MAX_CONTENT_CHARS", 60)
    model_api.queue_reply(
        message_reply(
            text=json.dumps(
                {
                    "answerable": True,
                    "summary": "草案。",
                    "suggestions": [],
                    "proposed_content": "z" * 200,
                    "caveats": [],
                }
            )
        )
    )
    response = owner.client.post(
        assist_url(pid),
        json={"path": "src/main.py", "action": "generate", "instruction": "改写。"},
    )
    assert response.status_code == 200, response.text
    proposed = response.json()["proposed_content"]
    assert proposed is not None and len(proposed) <= 60
    assert code_workspace.CONTENT_TRUNCATION_MARKER in proposed
    saved = owner.client.get(
        files_url(pid) + "/content", params={"path": "src/main.py"}
    ).json()
    assert saved["version"] == 1 and saved["content"] == "x = 1\n"
