"""A real HTTP/WebSocket PaperAgent stand-in for tests.

The client under test always talks over real sockets (httpx and websockets). This fake
implements the exact pinned upstream routes used by ``researchos/paperagent.py``. It never
touches the internet and never runs upstream code.
"""

from __future__ import annotations

import io
import json
import socket
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from typing import Any

import uvicorn
from fastapi import FastAPI, File, Header, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import Response


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@dataclass
class FakeWork:
    work_id: str
    title: str
    status: str = "created"
    template_id: int | None = None
    output_mode: str = "markdown"
    setup: dict[str, Any] | None = None
    events: list[str] = field(default_factory=list)
    attachments: dict[str, bytes] = field(default_factory=dict)
    messages: list[str] = field(default_factory=list)
    assistant_reply: str = ""
    task: dict[str, Any] = field(
        default_factory=lambda: {"has_task": False, "status": "none", "task_id": None}
    )
    research: dict[str, Any] = field(default_factory=dict)
    files: dict[str, tuple[bytes, float]] = field(default_factory=dict)
    paper: dict[str, Any] = field(default_factory=dict)
    experiments: dict[str, Any] = field(
        default_factory=lambda: {
            "policy": {"enabled": False, "spec": None, "version": 0},
            "files": [],
            "comparisons": [],
        }
    )


class FakePaperAgent:
    """Mutable in-process fake. Tests manipulate state directly between calls."""

    def __init__(
        self,
        *,
        email: str = "agent@example.com",
        password: str = "paperagent-pass",  # noqa: S107 - test fake only
    ):
        self.email = email
        self.password = password
        self.token = "fake-paperagent-token"
        self.works: dict[str, FakeWork] = {}
        self.registered: set[str] = {email}
        self.lock = threading.Lock()
        self.calls: dict[str, int] = {}
        self.status_calls: dict[str, int] = {}
        self.login_calls = 0
        self.message_behavior = "start"  # start | never_start | error
        self.message_error = "当前有任务正在执行，请等待完成"
        self.pause_behavior = "ok"  # ok | ineffective | error
        self.create_behavior = "ok"  # ok | template_missing | template_forbidden | bad_output
        self.setup_behavior = "ok"  # ok | reject
        self.user_templates: list[dict[str, Any]] = []
        self.public_templates: list[dict[str, Any]] = []
        self.app = FastAPI(title="Fake PaperAgent")
        self._build()
        self.server: uvicorn.Server | None = None
        self.thread: threading.Thread | None = None
        self.port = 0

    # --- lifecycle -------------------------------------------------------------------

    def start(self) -> FakePaperAgent:
        self.port = _free_port()
        config = uvicorn.Config(
            self.app,
            host="127.0.0.1",
            port=self.port,
            log_level="warning",
            access_log=False,
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        if not self.server.started:
            raise RuntimeError("fake PaperAgent did not start")
        return self

    def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
        if self.thread is not None:
            self.thread.join(timeout=10)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def reset(self) -> None:
        with self.lock:
            self.works.clear()
            self.calls.clear()
            self.status_calls.clear()
            self.login_calls = 0
            self.message_behavior = "start"
            self.pause_behavior = "ok"
            self.create_behavior = "ok"
            self.setup_behavior = "ok"
            now = "2026-01-01T00:00:00Z"
            self.user_templates = [
                {
                    "id": 11,
                    "name": "自定义实验报告",
                    "description": "用户自己的模板",
                    "category": "report",
                    "output_format": "markdown",
                    "file_path": "templates/11.md",
                    "is_public": True,
                    "created_at": now,
                    "updated_at": now,
                    "created_by": 1,
                }
            ]
            self.public_templates = [
                {
                    "id": 7,
                    "name": "IEEE 会议模板",
                    "description": "公开的双栏模板",
                    "category": "conference",
                    "output_format": "latex",
                    "file_path": "templates/7.tex",
                    "is_public": True,
                    "created_at": now,
                    "updated_at": now,
                    "created_by": 2,
                },
                {
                    "id": 11,
                    "name": "自定义实验报告",
                    "description": "用户自己的模板",
                    "category": "report",
                    "output_format": "markdown",
                    "file_path": "templates/11.md",
                    "is_public": True,
                    "created_at": now,
                    "updated_at": now,
                    "created_by": 1,
                },
            ]

    # --- helpers ---------------------------------------------------------------------

    def _count(self, name: str) -> None:
        self.calls[name] = self.calls.get(name, 0) + 1

    def _auth(self, authorization: str | None) -> None:
        if authorization != f"Bearer {self.token}":
            raise HTTPException(401, "Invalid token")

    def _work(self, work_id: str) -> FakeWork:
        work = self.works.get(work_id)
        if work is None:
            raise HTTPException(404, "Project not found")
        return work

    def add_file(
        self,
        work_id: str,
        path: str,
        content: bytes,
        *,
        modified: float = 1_700_000_000.0,
    ) -> None:
        with self.lock:
            self._work(work_id).files[path] = (content, modified)

    def complete(self, work_id: str) -> None:
        with self.lock:
            work = self._work(work_id)
            work.task.update(
                {"has_task": True, "status": "completed", "task_id": "task-fake", "error": None}
            )
            work.status = "completed"

    def fail_task(self, work_id: str, error: str = "model gateway failed") -> None:
        with self.lock:
            work = self._work(work_id)
            work.task.update(
                {"has_task": True, "status": "failed", "task_id": "task-fake", "error": error}
            )
            work.status = "failed"

    # --- routes ----------------------------------------------------------------------

    def _build(self) -> None:
        app = self.app

        @app.get("/health")
        def health() -> dict[str, str]:
            return {"status": "ok"}

        @app.post("/auth/login")
        async def login(body: dict[str, Any]) -> dict[str, str]:
            self.login_calls += 1
            self._count("login")
            if body.get("email") != self.email or body.get("password") != self.password:
                raise HTTPException(401, "Incorrect email or password")
            return {"access_token": self.token, "token_type": "bearer"}

        @app.post("/auth/register")
        async def register(body: dict[str, Any]) -> dict[str, Any]:
            self._count("register")
            if body.get("email") in self.registered:
                raise HTTPException(400, "Email already registered")
            self.registered.add(str(body.get("email")))
            return {
                "email": body.get("email"),
                "username": body.get("username"),
                "id": 1,
                "created_at": "2026-01-01T00:00:00Z",
                "is_active": True,
            }

        @app.get("/templates")
        async def templates(authorization: str | None = Header(default=None)) -> list[dict]:
            self._auth(authorization)
            self._count("templates")
            return self.user_templates

        @app.get("/templates/public")
        async def public_templates(
            authorization: str | None = Header(default=None),
        ) -> list[dict]:
            self._auth(authorization)
            self._count("public_templates")
            return self.public_templates

        @app.post("/api/works")
        async def create_work(
            body: dict[str, Any], authorization: str | None = Header(default=None)
        ) -> dict[str, Any]:
            self._auth(authorization)
            self._count("create_work")
            if self.create_behavior == "template_missing" and body.get("template_id") is not None:
                raise HTTPException(404, "Template not found")
            if self.create_behavior == "template_forbidden" and body.get("template_id") is not None:
                raise HTTPException(403, "Not authorized to use this template")
            if self.create_behavior == "bad_output":
                raise HTTPException(400, "Invalid output mode")
            work_id = f"work-{uuid.uuid4().hex[:12]}"
            with self.lock:
                work = FakeWork(
                    work_id=work_id,
                    title=str(body.get("title")),
                    template_id=body.get("template_id"),
                    output_mode=str(body.get("output_mode") or "markdown"),
                )
                work.events.append("create")
                self.works[work_id] = work
            return {
                "id": len(self.works),
                "work_id": work_id,
                "title": body.get("title"),
                "description": body.get("description"),
                "tags": body.get("tags"),
                "template_id": body.get("template_id"),
                "output_mode": body.get("output_mode", "markdown"),
                "is_hidden": False,
                "architecture_version": 2,
                "status": "created",
                "progress": 0,
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
                "created_by": 1,
            }

        @app.put("/api/workspace/{work_id}/research-setup")
        async def research_setup(
            work_id: str,
            body: dict[str, Any],
            authorization: str | None = Header(default=None),
        ) -> dict[str, Any]:
            self._auth(authorization)
            self._count("research_setup")
            with self.lock:
                work = self._work(work_id)
                if work.task.get("status") == "running":
                    raise HTTPException(409, "研究执行中不能修改入口配置")
                if self.setup_behavior == "reject":
                    raise HTTPException(422, "未知的技能 key: unknown")
                work.setup = body
                work.events.append("setup")
                return {
                    "configured": True,
                    "literature": {
                        "policy": body.get("literature_mode", "on_request"),
                        "sources": [],
                        "operations": [],
                    },
                }

        @app.post("/api/works/{work_id}/attachment")
        async def upload_attachment(
            work_id: str,
            file: UploadFile = File(...),
            authorization: str | None = Header(default=None),
        ) -> dict[str, Any]:
            self._auth(authorization)
            self._count("upload_attachment")
            work = self._work(work_id)
            with self.lock:
                if file.filename in work.attachments:
                    raise HTTPException(409, "文件名已存在")
                content = await file.read()
                work.attachments[file.filename] = content
                work.events.append("attachment")
            return {
                "message": "Attachment uploaded successfully",
                "attachment": {
                    "filename": file.filename,
                    "original_filename": file.filename,
                    "file_type": "text",
                    "file_size": len(content),
                    "mime_type": file.content_type or "application/octet-stream",
                    "upload_time": "2026-01-01T00:00:00Z",
                },
            }

        @app.get("/api/works/{work_id}/attachments")
        async def list_attachments(
            work_id: str, authorization: str | None = Header(default=None)
        ) -> dict[str, Any]:
            self._auth(authorization)
            work = self._work(work_id)
            return {
                "attachments": [
                    {"filename": name, "file_size": len(content)}
                    for name, content in work.attachments.items()
                ],
                "total": len(work.attachments),
            }

        @app.get("/api/chat/work/{work_id}/task-status")
        async def task_status(
            work_id: str, authorization: str | None = Header(default=None)
        ) -> dict[str, Any]:
            self._auth(authorization)
            with self.lock:
                self.status_calls[work_id] = self.status_calls.get(work_id, 0) + 1
                self._count("task_status")
                work = self._work(work_id)
                return {**work.task, "work_status": work.status}

        @app.get("/api/chat/work/{work_id}/history")
        async def history(
            work_id: str, authorization: str | None = Header(default=None)
        ) -> dict[str, Any]:
            self._auth(authorization)
            self._count("history")
            work = self._work(work_id)
            messages = [
                {"role": "user", "content": question} for question in work.messages
            ]
            if work.assistant_reply:
                messages.append({"role": "assistant", "content": work.assistant_reply})
            return {"work_id": work_id, "messages": messages}

        @app.get("/api/chat/work/{work_id}/research")
        async def research(
            work_id: str, authorization: str | None = Header(default=None)
        ) -> dict[str, Any]:
            self._auth(authorization)
            self._count("research")
            return self._work(work_id).research

        @app.post("/api/chat/work/{work_id}/pause")
        async def pause(
            work_id: str, authorization: str | None = Header(default=None)
        ) -> dict[str, Any]:
            self._auth(authorization)
            self._count("pause")
            with self.lock:
                work = self._work(work_id)
                if self.pause_behavior == "error":
                    raise HTTPException(409, "任务由其他后端持有")
                if self.pause_behavior == "ineffective":
                    return {"work_status": work.status}
                work.task.update({"has_task": True, "status": "cancelled", "task_id": "task-fake"})
                work.status = "paused"
                return {"work_status": "paused"}

        @app.get("/api/workspace/{work_id}/experiments")
        async def experiments(
            work_id: str, authorization: str | None = Header(default=None)
        ) -> dict[str, Any]:
            self._auth(authorization)
            self._count("experiments")
            return self._work(work_id).experiments

        @app.get("/api/workspace/{work_id}/files")
        async def files(
            work_id: str, path: str = "", authorization: str | None = Header(default=None)
        ) -> dict[str, Any]:
            self._auth(authorization)
            self._count("list_files")
            work = self._work(work_id)
            groups: dict[str, list[dict[str, Any]]] = {
                "code": [],
                "outputs": [],
                "papers": [],
                "attachments": [],
                "data": [],
                "template": [],
            }
            with self.lock:
                rows = {**work.files}
                for name, content in work.attachments.items():
                    rows[f"attachment/{name}"] = (content, 1_700_000_000.0)
                for rel, (content, modified) in rows.items():
                    if path and not rel.startswith(path.rstrip("/") + "/"):
                        continue
                    first = rel.split("/", 1)[0]
                    category = (
                        "attachments"
                        if first == "attachment"
                        else first
                        if first in groups
                        else "papers"
                    )
                    groups[category].append(
                        {
                            "name": rel.rsplit("/", 1)[-1],
                            "type": "file",
                            "size": len(content),
                            "modified": modified,
                            "path": rel,
                            "category": category,
                        }
                    )
            return groups

        @app.get("/api/workspace/{work_id}/download/{file_path:path}")
        async def download(
            work_id: str,
            file_path: str,
            authorization: str | None = Header(default=None),
        ) -> Response:
            self._auth(authorization)
            self._count("download")
            work = self._work(work_id)
            with self.lock:
                row = work.files.get(file_path)
                if row is None and file_path.startswith("attachment/"):
                    name = file_path.split("/", 1)[1]
                    content = work.attachments.get(name)
                    row = (content, 1_700_000_000.0) if content is not None else None
                if row is None:
                    raise HTTPException(404, "File not found")
                return Response(content=row[0], media_type="application/octet-stream")

        @app.get("/api/workspace/{work_id}/paper")
        async def paper(
            work_id: str, authorization: str | None = Header(default=None)
        ) -> dict[str, Any]:
            self._auth(authorization)
            self._count("paper")
            return self._work(work_id).paper

        @app.get("/api/workspace/{work_id}/export")
        async def export(
            work_id: str, authorization: str | None = Header(default=None)
        ) -> Response:
            self._auth(authorization)
            self._count("export")
            work = self._work(work_id)
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                for rel, (content, _) in work.files.items():
                    archive.writestr(rel, content)
            return Response(content=buffer.getvalue(), media_type="application/zip")

        @app.websocket("/api/chat/ws/{work_id}")
        async def websocket_chat(websocket: WebSocket, work_id: str) -> None:
            await websocket.accept()
            try:
                auth = json.loads(await websocket.receive_text())
                if auth.get("token") != self.token:
                    await websocket.send_json({"type": "error", "message": "无效的认证token"})
                    await websocket.close()
                    return
                work = self.works.get(work_id)
                if work is None:
                    await websocket.send_json({"type": "error", "message": "无权限访问此工作"})
                    await websocket.close()
                    return
                await websocket.send_json(
                    {
                        "type": "auth_success",
                        "task": work.task,
                        "work_status": work.status,
                        "reload_history": True,
                    }
                )
                while True:
                    message = json.loads(await websocket.receive_text())
                    if message.get("type") == "ping":
                        await websocket.send_json({"type": "pong"})
                        continue
                    problem = message.get("problem")
                    if not isinstance(problem, str):
                        continue
                    self._count("message")
                    with self.lock:
                        work.messages.append(problem)
                        work.events.append("message")
                        if self.message_behavior == "error":
                            await websocket.send_json(
                                {
                                    "type": "error",
                                    "scope": "command",
                                    "message": self.message_error,
                                }
                            )
                            continue
                        await websocket.send_json({"type": "task_started"})
                        if self.message_behavior == "start":
                            work.task.update(
                                {
                                    "has_task": True,
                                    "status": "running",
                                    "task_id": "task-fake",
                                    "error": None,
                                }
                            )
                            work.status = "in_progress"
            except WebSocketDisconnect:
                return
            except Exception:
                return
