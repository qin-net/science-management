"""ASGI application: routers, request IDs, access log and error handling."""

import logging
import time
import uuid

from fastapi import Depends, FastAPI
from starlette.datastructures import MutableHeaders

from researchos import __version__, redis_client
from researchos.api import (
    agent_evaluation,
    agent_executions,
    analytics,
    ask,
    auth,
    bilingual,
    brain_graph,
    browser,
    capability,
    code_test,
    code_workspace,
    conflicts,
    copilot,
    daily_reports,
    debate,
    delivery_archives,
    digital_twin,
    dvc,
    experiment_artifacts,
    experiment_consistency,
    experiment_data,
    experiment_design,
    experiment_inputs,
    experiment_memory,
    experiment_progress,
    experiment_protocols,
    experiment_runs,
    formula,
    formula_detect,
    glossary,
    graphiti,
    health,
    idea_galaxy,
    lab,
    lab_automl,
    lab_flows,
    lab_notebook,
    lightrag,
    limitations,
    literature,
    literature_comparison,
    literature_matrix,
    manuscript_latex,
    manuscripts,
    matrix_dimensions,
    meeting_intelligence,
    meeting_ppt_import,
    meeting_recording,
    meetings,
    memories,
    method_animation,
    milestones,
    mock_review,
    motivation,
    multi_round,
    next_steps,
    notes,
    notifications,
    outcomes,
    overview,
    paper_code,
    paperagent,
    papers,
    planning,
    presenton,
    project_memory,
    projects,
    quality_report,
    radar,
    ragflow,
    references,
    reproducibility,
    research_dna,
    research_plans,
    research_pulse,
    research_questions,
    search_plans,
    shared_literature,
    submissions,
    survey,
    task_drafts,
    tasks,
    team,
    time_machine,
    translations,
    weekly_reports,
    workspaces,
    write_collab,
    write_submission,
)
from researchos.config import get_settings
from researchos.errors import install_error_handlers
from researchos.logs import configure_logging
from researchos.security import csrf_guard

log = logging.getLogger("researchos.access")


class RequestContext:
    """Assigns the request ID and writes the access log. Client-sent IDs are ignored so
    they cannot forge log correlation, and the query string is never logged."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.monotonic()
        status = {"code": 500}

        async def send_with_id(message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            log.info(
                "request",
                extra={
                    "request_id": request_id,
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status["code"],
                    "duration_ms": round((time.monotonic() - started) * 1000, 1),
                },
            )


def create_app() -> FastAPI:
    configure_logging(get_settings().log_level)
    # Status only; the URL, host and credentials never reach the log.
    log.info("redis coordination %s", redis_client.health()["status"])
    app = FastAPI(title="ResearchOS", version=__version__)
    app.add_middleware(RequestContext)
    install_error_handlers(app)
    for module in (
        auth,
        workspaces,
        projects,
        agent_evaluation,
        analytics,
        browser,
        radar,
        research_questions,
        research_plans,
        brain_graph,
        manuscripts,
        conflicts,
        manuscript_latex,
        method_animation,
        mock_review,
        quality_report,
        code_workspace,
        code_test,
        weekly_reports,
        delivery_archives,
        experiment_runs,
        experiment_inputs,
        experiment_memory,
        experiment_artifacts,
        experiment_data,
        experiment_design,
        experiment_progress,
        experiment_protocols,
        formula,
        formula_detect,
        papers,
        paperagent,
        references,
        lab,
        lab_automl,
        lab_flows,
        literature,
        literature_comparison,
        graphiti,
        literature_matrix,
        matrix_dimensions,
        search_plans,
        meeting_recording,
        meetings,
        meeting_intelligence,
        meeting_ppt_import,
        milestones,
        planning,
        project_memory,
        submissions,
        outcomes,
        notes,
        notifications,
        tasks,
        task_drafts,
        overview,
        capability,
        research_dna,
        next_steps,
        research_pulse,
        ask,
        lightrag,
        survey,
        motivation,
        multi_round,
        limitations,
        paper_code,
        daily_reports,
        team,
        copilot,
        digital_twin,
        debate,
        reproducibility,
        glossary,
        translations,
        bilingual,
        memories,
        agent_executions,
        idea_galaxy,
        time_machine,
        shared_literature,
        lab_notebook,
        presenton,
        ragflow,
        write_collab,
        write_submission,
        dvc,
    ):
        app.include_router(module.router, prefix="/api/v1", dependencies=[Depends(csrf_guard)])
        if module is lab_notebook:
            app.include_router(
                module.gpu_router, prefix="/api/v1", dependencies=[Depends(csrf_guard)]
            )
    # WebSockets carry the session cookie directly; csrf_guard only handles HTTP methods.
    app.include_router(write_collab.ws_router, prefix="/api/v1")
    app.include_router(
        manuscripts.project_router, prefix="/api/v1", dependencies=[Depends(csrf_guard)]
    )
    app.include_router(radar.home_router, prefix="/api/v1", dependencies=[Depends(csrf_guard)])
    app.include_router(
        project_memory.workspace_router,
        prefix="/api/v1",
        dependencies=[Depends(csrf_guard)],
    )
    app.include_router(
        experiment_consistency.router,
        prefix="/api/v1",
        dependencies=[Depends(csrf_guard)],
    )
    app.include_router(health.router)
    return app


app = create_app()
