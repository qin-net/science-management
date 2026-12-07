"""Environment-driven settings. Secrets are only ever read from the environment or .env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # Validation errors must not print DATABASE_URL, which may hold a password.
        hide_input_in_errors=True,
    )

    # SQLAlchemy URL; postgresql+psycopg:// is the only supported driver.
    database_url: str = ""
    storage_dir: Path = REPO_ROOT / "data" / "files"
    storage_backend: Literal["local", "s3"] = "local"
    storage_s3_bucket: str = ""
    storage_s3_endpoint: str = ""
    storage_s3_region: str = "us-east-1"
    max_upload_mb: int = Field(default=50, gt=0)

    session_ttl_hours: int = Field(default=168, gt=0)
    cookie_secure: bool = False
    allow_registration: bool = True
    allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # OpenID Connect SSO (AUDIT-11). Disabled by default, so password login and every
    # current deployment path are unchanged unless an operator opts in.
    oidc_enabled: bool = False
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: SecretStr = SecretStr("")
    oidc_redirect_uri: str = ""
    oidc_scopes: str = "openid profile email"
    oidc_state_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    oidc_http_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    # Relative by design: an absolute value would turn a successful login into an open
    # redirect if the setting were ever populated from an untrusted source.
    oidc_post_login_redirect: str = "/"

    pandoc_binary: str = "pandoc"
    manuscript_xelatex_binary: str = "xelatex"
    # WRITE-03 compile seam. This slice never executes a local TeX binary and has no
    # sandboxed compiler adapter, so an empty value (or any value) reports
    # ``compiler_unavailable`` instead of producing a PDF.
    manuscript_latex_sandbox_compiler: str = ""

    parser_default: str = "pdfium"
    parse_timeout_seconds: int = Field(default=600, gt=0)
    parse_max_attempts: int = Field(default=3, gt=0)
    parse_retry_base_seconds: float = Field(default=5.0, ge=0)
    docling_python: str = ""

    # Optional GROBID (READ-05). Empty disables it; the deterministic parser is always available.
    grobid_base_url: str = ""
    grobid_timeout_seconds: float = Field(default=15.0, gt=0, le=120)

    worker_poll_seconds: float = Field(default=1.0, gt=0)
    worker_lease_seconds: int = Field(default=60, ge=5)
    worker_stale_seconds: int = Field(default=30, ge=5)

    # Optional Redis coordination (specs/redis-coordination.md). Empty disables it entirely;
    # PostgreSQL remains the source of truth for jobs, leases and notification delivery.
    redis_url: str = ""
    redis_prefix: str = "researchos"
    redis_lock_ttl_seconds: int = Field(default=60, ge=1)
    redis_rate_limit_requests: int = Field(default=120, gt=0)
    redis_rate_limit_window_seconds: float = Field(default=60.0, gt=0)
    redis_cache_ttl_seconds: int = Field(default=60, ge=1)

    # Notification outbox (AUDIT-08). Email is optional and is never sent unless SMTP is
    # configured; tests inject a fake adapter instead.
    notification_batch_size: int = Field(default=50, ge=1, le=500)
    notification_max_attempts: int = Field(default=5, ge=1, le=50)
    notification_retry_base_seconds: float = Field(default=30.0, ge=0)
    notification_scan_seconds: float = Field(default=60.0, ge=0)
    notification_meeting_lead_seconds: int = Field(default=3600, ge=0)
    notification_task_due_days: int = Field(default=1, ge=0, le=30)
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_from: str = ""
    smtp_starttls: bool = True

    # Dataset/artifact versioning with DVC (specs/dvc-versioning.md). Disabled by default so a
    # deployment without the optional extra keeps the existing database-backed behavior. The
    # repository lives on local disk and needs no remote (and no git server) in local mode.
    dvc_enabled: bool = False
    dvc_repo_dir: Path = REPO_ROOT / "data" / "dvc"

    # Durable notification workflow with Temporal (specs/temporal-workflows.md). The workflow is
    # used only when both the switch is on and a host is set; otherwise the in-process bounded
    # loop remains the fallback. Never default to a cloud endpoint.
    temporal_enabled: bool = False
    temporal_host: str = ""
    temporal_namespace: str = "default"
    temporal_task_queue: str = "researchos-notifications"

    # Literature search (specs/002). Base URLs exist so tests and e2e can point at a local
    # upstream; production keeps the defaults.
    openalex_api_key: str = ""
    contact_email: str = ""
    arxiv_base_url: str = "https://export.arxiv.org"
    openalex_base_url: str = "https://api.openalex.org"
    crossref_base_url: str = "https://api.crossref.org"
    pubmed_base_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    dblp_base_url: str = "https://dblp.org"
    semantic_scholar_base_url: str = "https://api.semanticscholar.org"
    semantic_scholar_api_key: SecretStr = SecretStr("")
    # IEEE Xplore Metadata API (specs/ieee-acm-sources). Without the key the source reports
    # itself unavailable and sends no request; it never falls back to scraping.
    ieee_api_key: SecretStr = SecretStr("")
    ieee_base_url: str = "https://ieeexploreapi.ieee.org"
    # The ACM view is a filtered view of Crossref metadata for the DOI prefix 10.1145.
    # Production talks to Crossref itself; the separate setting lets tests point at a stub.
    acm_base_url: str = "https://api.crossref.org"
    search_source_timeout_seconds: float = Field(default=10.0, gt=0)
    search_max_wait_seconds: float = Field(default=8.0, ge=0)
    search_embedding_model_dir: str = ""
    search_embedding_base_url: str = ""
    search_embedding_api_key: str = ""
    search_embedding_budget_seconds: float = Field(default=12, gt=0, le=30)
    search_cache_ttl_seconds: int = Field(default=21600, ge=0)
    search_user_per_minute: int = Field(default=10, gt=0)
    arxiv_min_interval_seconds: float = Field(default=3.0, ge=0)

    # Local full-text index (specs/044). Empty disables private embedding.
    private_embedding_model_dir: str = ""
    paperqa_enabled: bool = False

    # Optional LightRAG retrieval backend over parsed paper blocks (specs/lightrag-retrieval).
    # Disabled by default; when enabled without an index the existing pgvector path is used.
    lightrag_enabled: bool = False
    lightrag_working_dir: str = str(REPO_ROOT / "data" / "lightrag")
    lightrag_mode: Literal["local", "global", "hybrid", "naive", "mix", "bypass"] = "naive"
    lightrag_top_k: int = Field(default=20, ge=1, le=100)
    lightrag_chunk_top_k: int = Field(default=20, ge=1, le=100)

    # Optional Graphiti temporal knowledge graph (specs/graphiti-temporal-graph). An empty
    # URI means the adapter reports itself unavailable instead of inventing graph results.
    graphiti_enabled: bool = False
    graphiti_neo4j_uri: str = ""
    graphiti_neo4j_user: str = "neo4j"
    graphiti_neo4j_password: SecretStr = SecretStr("")
    graphiti_embedding_dim: int = Field(default=384, ge=1, le=4096)

    # Notebook execution seam (specs/lab-notebook-runner.md). The runner bridge fronts
    # JupyterHub or a container runner. An empty URL means execution is explicitly
    # unavailable; JupyterHub's own login URL is not an execution contract.
    notebook_runner_url: str = ""
    notebook_runner_token: SecretStr = SecretStr("")
    notebook_runner_name: str = "container-runner"
    notebook_runner_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    jupyterhub_url: str = ""
    # Direct JupyterHub/Jupyter Server backend (specs/jupyterhub-runner.md). ``bridge`` keeps
    # the historical generic bridge; ``jupyterhub`` talks to the real REST APIs. Credentials
    # are only read from the environment and never logged or returned.
    notebook_runner_backend: Literal["bridge", "jupyterhub"] = "bridge"
    jupyterhub_api_url: str = ""  # e.g. http://127.0.0.1:8000/hub/api
    jupyterhub_public_url: str = ""  # optional; resolved from the API URL when empty
    jupyterhub_token: SecretStr = SecretStr("")
    jupyterhub_username: str = "researchos-runner"
    jupyter_server_url: str = ""  # direct server base URL; skips the Hub spawn endpoint
    jupyter_server_token: SecretStr = SecretStr("")
    jupyter_kernel_name: str = "python3"
    jupyter_notebook_dir: str = "researchos"
    jupyter_http_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    jupyter_spawn_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    jupyter_spawn_poll_seconds: float = Field(default=1.0, ge=0.05, le=10)
    jupyter_execution_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    jupyter_max_output_chars: int = Field(default=20_000, gt=0, le=100_000)

    # Browser Worker (specs/browser-worker.md). Playwright is imported lazily; if it is not
    # installed the tool answers 503 instead of pretending a page was read.
    browser_user_per_minute: int = Field(default=10, gt=0)
    browser_timeout_seconds: float = Field(default=15.0, gt=0, le=30)
    browser_max_redirects: int = Field(default=5, ge=0, le=10)
    browser_max_text_chars: int = Field(default=20_000, gt=0, le=100_000)
    browser_screenshot_max_bytes: int = Field(default=2 * 1024 * 1024, gt=0)
    browser_download_max_bytes: int = Field(default=10 * 1024 * 1024, gt=0)
    # Comma-separated allowlist; empty means any public host that passes the SSRF rules.
    browser_allowed_domains: str = ""

    # Project test execution seam (specs/code-test-runs.md). This is a separate bridge
    # contract from the notebook runner (/test-runs, not /jobs), so there is deliberately
    # no fallback to NOTEBOOK_RUNNER_URL. Empty means code.test is explicitly unavailable.
    code_test_runner_url: str = ""
    code_test_runner_token: SecretStr = SecretStr("")
    code_test_runner_name: str = "test-runner"

    # Presenton self-hosted API (specs/presenton-integration.md). Empty URL disables the
    # integration explicitly; the documented paths can be overridden per deployment version.
    presenton_base_url: str = ""
    presenton_api_key: SecretStr = SecretStr("")
    presenton_generate_path: str = "/api/v1/presentation/generate"
    presenton_status_path: str = "/api/v1/presentation/{presentation_id}"
    presenton_download_path: str = "/api/v1/presentation/{presentation_id}/download"
    presenton_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    presenton_poll_seconds: float = Field(default=2.0, ge=0.05, le=30)
    presenton_max_wait_seconds: float = Field(default=180.0, gt=0, le=900)
    presenton_max_retries: int = Field(default=3, ge=0, le=10)
    presenton_max_download_bytes: int = Field(default=50 * 1024 * 1024, gt=0)
    presenton_default_slides: int = Field(default=8, ge=1, le=40)
    presenton_language: str = "Chinese"
    presenton_template: str = "general"

    # RAGFlow knowledge backend (specs/ragflow-retrieval.md). Disabled unless the flag and
    # both URL/key are set. Paths are configurable because upstream versions differ.
    ragflow_enabled: bool = False
    ragflow_base_url: str = ""
    ragflow_api_key: SecretStr = SecretStr("")
    ragflow_dataset_prefix: str = "researchos"
    ragflow_create_dataset_path: str = "/api/v1/datasets"
    ragflow_list_datasets_path: str = "/api/v1/datasets"
    ragflow_upload_document_path: str = "/api/v1/datasets/{dataset_id}/documents"
    ragflow_parse_documents_path: str = "/api/v1/datasets/{dataset_id}/chunks"
    ragflow_list_documents_path: str = "/api/v1/datasets/{dataset_id}/documents"
    ragflow_retrieval_path: str = "/api/v1/retrieval"
    ragflow_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    ragflow_parse_wait_seconds: float = Field(default=0.0, ge=0, le=600)
    ragflow_parse_poll_seconds: float = Field(default=1.0, ge=0.05, le=10)
    ragflow_top_k: int = Field(default=8, ge=1, le=64)
    ragflow_similarity_threshold: float = Field(default=0.2, ge=0, le=1)
    ragflow_vector_similarity_weight: float = Field(default=0.3, ge=0, le=1)
    ragflow_max_documents_per_sync: int = Field(default=2000, ge=1, le=20_000)

    # Agent evaluation trace-export seam (specs/agent-evaluation.md). The adapter name is
    # recorded in the report, but this slice never uploads traces. An empty adapter or URL
    # means the report explicitly states unavailable.
    agent_eval_trace_adapter: str = ""
    agent_eval_trace_url: str = ""
    agent_eval_trace_token: SecretStr = SecretStr("")
    agent_eval_trace_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    # Optional MLflow tracking (specs/mlflow-tracking.md). Disabled by default so core
    # evaluation and experiment APIs keep working without the extra; enable it and point at
    # a local file store or an HTTP tracking server. The SDK is imported lazily.
    mlflow_enabled: bool = False
    mlflow_tracking_uri: str = (REPO_ROOT / "data" / "mlflow").resolve().as_uri()
    mlflow_experiment_name: str = "researchos"
    # PaperAgent autonomous-research service (specs/paperagent-integration.md). It is an
    # external, separately deployed service pinned to an upstream commit. Empty base URL or
    # missing credentials means the feature is explicitly unavailable; nothing is faked.
    paperagent_base_url: str = ""
    paperagent_email: str = ""
    paperagent_password: SecretStr = SecretStr("")
    paperagent_token: SecretStr = SecretStr("")
    paperagent_username: str = "ResearchOS"
    paperagent_auto_register: bool = False
    paperagent_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    paperagent_message_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    paperagent_poll_interval_seconds: float = Field(default=1.0, ge=0, le=30)
    paperagent_poll_max_attempts: int = Field(default=5, ge=1, le=120)
    paperagent_attachment_max_bytes: int = Field(
        default=10 * 1024 * 1024, gt=0, le=50 * 1024 * 1024
    )
    paperagent_attachments_max_total_bytes: int = Field(
        default=25 * 1024 * 1024, gt=0, le=100 * 1024 * 1024
    )
    paperagent_attachments_max_files: int = Field(default=10, ge=1, le=20)
    paperagent_output_max_bytes: int = Field(
        default=20 * 1024 * 1024, gt=0, le=100 * 1024 * 1024
    )
    paperagent_output_max_files: int = Field(default=50, ge=1, le=200)
    paperagent_import_max_total_bytes: int = Field(
        default=100 * 1024 * 1024, gt=0, le=500 * 1024 * 1024
    )

    # Model calls (specs/007). The key is only ever read from the environment and is never
    # logged or returned. The limits are placeholders until the user states a cost ceiling.
    anthropic_api_key: str = ""
    anthropic_base_url: str = "https://api.anthropic.com"
    model_name: str = "claude-sonnet-5-5"
    # Provider extension: native Anthropic enforces the JSON Schema here. Compatible relays
    # sometimes accept the field but emit null placeholders, so operators can disable it and
    # rely on the schema restated in the system prompt (see model.json_contract).
    model_send_output_config: bool = True
    # Every attempt is billable, so the default is one. Relays that intermittently return an
    # unusable body can set 2; refusals and request rejections are never retried.
    model_max_attempts: int = Field(default=1, ge=1, le=5)
    model_retry_base_seconds: float = Field(default=0.5, ge=0, le=30)
    model_max_output_tokens: int = Field(default=4096, gt=0)
    model_timeout_seconds: float = Field(default=120.0, gt=0)
    model_context_chars: int = Field(default=120_000, gt=0)
    model_user_per_minute: int = Field(default=5, gt=0)
    model_user_per_day: int = Field(default=50, gt=0)

    # Meeting media pipeline (specs/media-asr-tts.md). Every backend is disabled until it is
    # explicitly selected, so the default deployment never sends audio or text off-process.
    media_asr_backend: Literal["local", "funasr", "disabled"] = "disabled"
    media_tts_backend: Literal["cosyvoice", "disabled"] = "disabled"

    # Local WhisperX (which uses faster-whisper as its speech engine). `model_dir` takes
    # precedence over `model_name`; a name may only download weights when explicitly allowed.
    media_whisperx_model_dir: str = ""
    media_whisperx_model_name: str = "small"
    media_whisperx_language: str = ""
    media_whisperx_device: str = "cpu"
    media_whisperx_compute_type: str = "int8"
    media_whisperx_allow_download: bool = False
    media_whisperx_batch_size: int = Field(default=8, ge=1, le=64)
    # Diarization is only used with a real pyannote model and token; otherwise speakers stay null.
    media_whisperx_diarization: bool = False
    media_whisperx_hf_token: SecretStr = SecretStr("")
    media_asr_max_audio_bytes: int = Field(default=64 * 1024 * 1024, gt=0)

    # FunASR HTTP adapter. Empty base URL means unavailable; the adapter never calls out.
    media_funasr_base_url: str = ""
    media_funasr_path: str = "/api/v1/asr"
    media_funasr_model: str = ""
    media_funasr_token: SecretStr = SecretStr("")
    media_funasr_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    media_funasr_max_response_bytes: int = Field(default=8 * 1024 * 1024, gt=0)
    media_funasr_segment_time_unit: Literal["seconds", "milliseconds"] = "seconds"

    # CosyVoice HTTP adapter. The stock CosyVoice FastAPI server uses /inference_sft with
    # form fields (tts_text, spk_id). Empty base URL means unavailable.
    media_cosyvoice_base_url: str = ""
    media_cosyvoice_path: str = "/inference_sft"
    media_cosyvoice_voice: str = ""
    media_cosyvoice_speed: float = Field(default=1.0, gt=0.1, le=3.0)
    media_cosyvoice_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    media_cosyvoice_max_response_bytes: int = Field(default=8 * 1024 * 1024, gt=0)
    media_tts_max_text_chars: int = Field(default=4000, ge=1, le=20_000)

    log_level: str = "INFO"

    @field_validator("database_url")
    @classmethod
    def _postgres_only(cls, value: str) -> str:
        if value and not value.startswith("postgresql+psycopg://"):
            raise ValueError("DATABASE_URL must start with postgresql+psycopg://")
        return value

    @field_validator("parser_default")
    @classmethod
    def _known_parser(cls, value: str) -> str:
        if value not in {"pdfium", "docling"}:
            raise ValueError("PARSER_DEFAULT must be pdfium or docling")
        return value

    @model_validator(mode="after")
    def _respect_arxiv_terms(self) -> "Settings":
        # arXiv's terms: at most one request every three seconds. Only a local test
        # upstream may be polled faster.
        official = urlsplit(self.arxiv_base_url).hostname == "export.arxiv.org"
        if official and self.arxiv_min_interval_seconds < 3:
            raise ValueError("ARXIV_MIN_INTERVAL_SECONDS must be at least 3 for export.arxiv.org")
        return self

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def origin_allowlist(self) -> set[str]:
        return {o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
