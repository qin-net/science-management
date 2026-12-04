"""In-process fake OSS services speaking the real HTTP/WebSocket protocols.

Each service runs on 127.0.0.1 in a background uvicorn thread, so tests exercise real
``httpx`` and ``websockets`` clients rather than monkeypatched transports. No external
network is used.
"""

from __future__ import annotations

import io
import json
import threading
import time
import zipfile
from typing import Any

import uvicorn
from fastapi import FastAPI, Request, Response, WebSocket
from fastapi.responses import JSONResponse


class RunningApp:
    """Run a FastAPI app on an ephemeral loopback port for the duration of a block."""

    def __init__(self, app: FastAPI) -> None:
        self.config = uvicorn.Config(
            app, host="127.0.0.1", port=0, log_level="error", lifespan="off"
        )
        self.server = uvicorn.Server(self.config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.url = ""

    def __enter__(self) -> RunningApp:
        self.thread.start()
        deadline = time.monotonic() + 15
        while not self.server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("fake service did not start")
            time.sleep(0.01)
        port = self.server.servers[0].sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        return self

    def __exit__(self, *_: object) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


def minimal_pptx(text: str = "ResearchOS slide") -> bytes:
    """A small but valid OOXML deck that the existing meeting_ppt reader accepts."""

    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/ppt/presentation.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.presentationml.'
            'presentation.main+xml"/>'
            '<Override PartName="/ppt/slides/slide1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.presentationml.'
            'slide+xml"/></Types>',
        )
        archive.writestr(
            "ppt/presentation.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/'
            '2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships"><p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
            "</p:presentation>",
        )
        archive.writestr(
            "ppt/_rels/presentation.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            'relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>'
            "</Relationships>",
        )
        archive.writestr(
            "ppt/slides/slide1.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld>'
            "<p:spTree><p:sp><p:txBody><a:p><a:r><a:t>"
            f"{text}"
            "</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
        )
    return output.getvalue()


class FakeJupyter:
    """JupyterHub REST + Jupyter Server REST/WebSocket with recorded calls."""

    def __init__(self) -> None:
        self.token = "hub-token"
        self.spawns = 0
        self.spawn_status = 202
        self.ready_after_polls = 2
        self.polls = 0
        self.spawned = False
        self.ready = False
        self.notebooks: list[dict] = []
        self.kernels: list[str] = []
        self.deleted: list[str] = []
        self.executions: list[str] = []
        self.auth_headers: list[str | None] = []
        self.ws_token: str | None = None
        self.execute_error = False
        self._kernel_counter = 0
        self.app = self._build()

    def reset_ready(self) -> None:
        self.polls = 0
        self.ready = False

    def _build(self) -> FastAPI:
        app = FastAPI()

        @app.middleware("http")
        async def auth(request: Request, call_next):  # type: ignore[no-untyped-def]
            header = request.headers.get("authorization")
            self.auth_headers.append(header)
            if header != f"token {self.token}":
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            return await call_next(request)

        @app.get("/hub/api/users/{username}")
        async def user(username: str):
            if not self.spawned:
                return {"name": username, "server": None}
            if not self.ready:
                self.polls += 1
                if self.polls >= self.ready_after_polls:
                    self.ready = True
                else:
                    return {
                        "name": username,
                        "server": {"name": "", "ready": False, "pending": "spawn"},
                    }
            return {
                "name": username,
                "server": {"name": "", "ready": True, "url": f"/user/{username}/"},
            }

        @app.post("/hub/api/users/{username}/server")
        async def spawn(username: str):
            self.spawns += 1
            if self.spawn_status != 202:
                return JSONResponse({"error": "spawn failed"}, status_code=self.spawn_status)
            self.spawned = True
            self.reset_ready()
            return JSONResponse({"name": username, "pending": "spawn"}, status_code=202)

        @app.put("/user/{username}/api/contents/{path:path}")
        async def contents(username: str, path: str, request: Request):
            body = await request.json()
            self.notebooks.append({"username": username, "path": path, "body": body})
            return JSONResponse({"path": path, "type": body.get("type")}, status_code=201)

        @app.post("/user/{username}/api/kernels")
        async def create_kernel(username: str):
            self._kernel_counter += 1
            kernel_id = f"kernel-{self._kernel_counter}"
            self.kernels.append(kernel_id)
            return JSONResponse({"id": kernel_id, "name": "python3"}, status_code=201)

        @app.delete("/user/{username}/api/kernels/{kernel_id}")
        async def delete_kernel(username: str, kernel_id: str):
            self.deleted.append(kernel_id)
            return Response(status_code=204)

        @app.post("/user/{username}/api/kernels/{kernel_id}/interrupt")
        async def interrupt(username: str, kernel_id: str):
            return Response(status_code=204)

        @app.websocket("/user/{username}/api/kernels/{kernel_id}/channels")
        async def channels(websocket: WebSocket, username: str, kernel_id: str):
            self.ws_token = websocket.headers.get("authorization")
            if self.ws_token != f"token {self.token}":
                await websocket.close(code=1008)
                return
            await websocket.accept()
            raw = await websocket.receive_text()
            message = json.loads(raw)
            code = message.get("content", {}).get("code", "")
            self.executions.append(code)
            if self.execute_error:
                await websocket.send_text(
                    json.dumps(
                        {
                            "header": {"msg_type": "error"},
                            "content": {
                                "ename": "ValueError",
                                "evalue": "bad notebook",
                                "traceback": [],
                            },
                        }
                    )
                )
                await websocket.send_text(
                    json.dumps(
                        {
                            "header": {"msg_type": "execute_reply"},
                            "content": {"status": "error"},
                        }
                    )
                )
            else:
                await websocket.send_text(
                    json.dumps(
                        {
                            "header": {"msg_type": "stream"},
                            "content": {"name": "stdout", "text": f"ran:{code}\n"},
                        }
                    )
                )
                await websocket.send_text(
                    json.dumps(
                        {
                            "header": {"msg_type": "execute_result"},
                            "content": {"data": {"text/plain": "result-42"}},
                        }
                    )
                )
                await websocket.send_text(
                    json.dumps(
                        {
                            "header": {"msg_type": "status"},
                            "content": {"execution_state": "idle"},
                        }
                    )
                )
                await websocket.send_text(
                    json.dumps(
                        {
                            "header": {"msg_type": "execute_reply"},
                            "content": {"status": "ok"},
                        }
                    )
                )
            await websocket.close()

        return app


class FakePresenton:
    def __init__(self, api_key: str = "presenton-key") -> None:
        self.api_key = api_key
        self.requests: list[dict] = []
        self.polls = 0
        self.generate_status = 201
        self.status_sequence: list[Any] = [
            503,
            {"status": "processing"},
            {"status": "completed", "download_url": "/api/v1/presentation/pres-1/download"},
        ]
        self.pptx = minimal_pptx()
        self.downloads = 0
        self.app = self._build()

    def _build(self) -> FastAPI:
        app = FastAPI()

        def authorized(request: Request) -> bool:
            return request.headers.get("authorization") == f"Bearer {self.api_key}"

        @app.post("/api/v1/presentation/generate")
        async def generate(request: Request):
            if not authorized(request):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            body = await request.json()
            self.requests.append(body)
            if self.generate_status != 201:
                return JSONResponse({"error": "failed"}, status_code=self.generate_status)
            return JSONResponse({"presentation_id": "pres-1"}, status_code=201)

        @app.get("/api/v1/presentation/{presentation_id}")
        async def status(presentation_id: str, request: Request):
            if not authorized(request):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            self.polls += 1
            item = self.status_sequence.pop(0) if self.status_sequence else {
                "status": "completed",
                "download_url": "/api/v1/presentation/pres-1/download",
            }
            if isinstance(item, int):
                return JSONResponse({"error": "temporary"}, status_code=item)
            return item

        @app.get("/api/v1/presentation/{presentation_id}/download")
        async def download(presentation_id: str, request: Request):
            if not authorized(request):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            self.downloads += 1
            return Response(
                self.pptx,
                media_type=(
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation"
                ),
            )

        return app


class FakeRagflow:
    def __init__(self, api_key: str = "ragflow-key") -> None:
        self.api_key = api_key
        self.datasets: list[dict] = []
        self.documents: list[dict] = []
        self.uploads: list[dict] = []
        self.parses: list[list[str]] = []
        self.retrievals: list[dict] = []
        self.chunks: list[dict] = []
        self.app = self._build()

    def _build(self) -> FastAPI:
        app = FastAPI()

        def authorized(request: Request) -> bool:
            return request.headers.get("authorization") == f"Bearer {self.api_key}"

        @app.get("/api/v1/datasets")
        async def list_datasets(request: Request):
            if not authorized(request):
                return JSONResponse({"code": 401, "message": "unauthorized"}, status_code=401)
            name = request.query_params.get("name")
            items = [item for item in self.datasets if not name or item["name"] == name]
            return {"code": 0, "data": items}

        @app.post("/api/v1/datasets")
        async def create_dataset(request: Request):
            if not authorized(request):
                return JSONResponse({"code": 401, "message": "unauthorized"}, status_code=401)
            body = await request.json()
            item = {"id": f"ds-{len(self.datasets) + 1}", "name": body["name"]}
            self.datasets.append(item)
            return {"code": 0, "data": item}

        @app.post("/api/v1/datasets/{dataset_id}/documents")
        async def upload(dataset_id: str, request: Request):
            if not authorized(request):
                return JSONResponse({"code": 401, "message": "unauthorized"}, status_code=401)
            raw = await request.body()
            document_id = f"doc-{len(self.uploads) + 1}"
            self.uploads.append(
                {
                    "dataset_id": dataset_id,
                    "content_type": request.headers.get("content-type"),
                    "body": raw,
                }
            )
            item = {"id": document_id, "name": f"document-{document_id}.txt"}
            self.documents.append(item)
            return {"code": 0, "data": [item]}

        @app.post("/api/v1/datasets/{dataset_id}/chunks")
        async def parse(dataset_id: str, request: Request):
            if not authorized(request):
                return JSONResponse({"code": 401, "message": "unauthorized"}, status_code=401)
            body = await request.json()
            self.parses.append(list(body.get("document_ids", [])))
            return {"code": 0, "data": {}}

        @app.get("/api/v1/datasets/{dataset_id}/documents")
        async def documents(dataset_id: str, request: Request):
            if not authorized(request):
                return JSONResponse({"code": 401, "message": "unauthorized"}, status_code=401)
            return {"code": 0, "data": self.documents}

        @app.post("/api/v1/retrieval")
        async def retrieval(request: Request):
            if not authorized(request):
                return JSONResponse({"code": 401, "message": "unauthorized"}, status_code=401)
            body = await request.json()
            self.retrievals.append(body)
            return {"code": 0, "data": {"chunks": self.chunks}}

        return app
