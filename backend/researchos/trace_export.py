"""Real trace-export adapters for agent-evaluation reports (AUDIT-09).

The module exposes one entry point, :func:`export`, which sends a report to the configured
backend and returns an explicit :class:`TraceExportResult`. There are exactly three states:

* ``sent`` -- a 2xx response was received (Langfuse) or the MLflow artifact was logged.
* ``failed`` -- the attempt was made and did not succeed. The detail never includes the raw
  response body, the configured URL, or the token.
* ``configured_not_sent`` -- no request was attempted (disabled, missing URL/token, or the
  optional SDK is unavailable).

Only one attempt is made per export; there is no retry loop. The token is only ever placed in
the ``Authorization`` request header, never in the payload, logs, or the returned detail.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

SUPPORTED_ADAPTERS = frozenset({"langfuse", "mlflow"})

# Report payloads are bounded before they reach an external service. A report that is larger
# than the cap is replaced by a small scalar summary that still says it was truncated.
MAX_REPORT_BYTES = 64 * 1024
MAX_ARTIFACT_BYTES = 16 * 1024
MAX_STRING_CHARS = 2_000
MAX_COLLECTION_ITEMS = 200
MAX_DEPTH = 8
MAX_DETAIL_CHARS = 300
LANGFUSE_INGESTION_PATH = "/api/public/ingestion"
TRACE_NAME = "researchos.agent-eval.report"

_SENSITIVE_MARKERS = (
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "authorization",
    "credential",
    "private_key",
    "access_key",
    "cookie",
)
_SENSITIVE_EXACT = frozenset(
    {"token", "access_token", "api_token", "auth_token", "bearer", "session_id"}
)
_SUMMARY_KEYS = (
    "run_id",
    "dataset_id",
    "dataset_revision_id",
    "revision_no",
    "sample_count",
    "case_count",
    "submitted_results",
    "missing_results",
    "status",
    "model_name",
    "prompt_version",
    "graph_version",
    "generated_at",
    "no_single_score",
)
_METRIC_SUMMARY_KEYS = (
    "status",
    "sample_count",
    "case_count",
    "submitted_results",
    "missing_results",
    "no_single_score",
)


@dataclass(frozen=True)
class TraceExportResult:
    """Outcome of one export attempt, with a bounded and sanitized detail."""

    adapter: str
    state: str
    uploaded: bool
    detail: str
    reason: str | None = None
    status_code: int | None = None

    @property
    def status(self) -> str:
        """Alias kept for the existing report field name."""

        return self.state

    def as_dict(self) -> dict:
        payload: dict[str, Any] = {
            "adapter": self.adapter,
            "status": self.state,
            "state": self.state,
            "uploaded": self.uploaded,
            "detail": self.detail[:MAX_DETAIL_CHARS],
        }
        if self.reason is not None:
            payload["reason"] = self.reason
        if self.status_code is not None:
            payload["status_code"] = self.status_code
        return payload


def _detail(text: str) -> str:
    return text.replace("\n", " ").strip()[:MAX_DETAIL_CHARS]


def _not_sent(adapter: str, reason: str, text: str) -> TraceExportResult:
    return TraceExportResult(
        adapter=adapter or "none",
        state="configured_not_sent",
        uploaded=False,
        detail=_detail(text),
        reason=reason,
    )


def _sent(adapter: str, status_code: int | None = None) -> TraceExportResult:
    if adapter == "langfuse":
        text = f"轨迹已发送到 Langfuse（HTTP {status_code}）。"
    else:
        text = "轨迹已作为 MLflow artifact 记录。"
    return TraceExportResult(
        adapter=adapter,
        state="sent",
        uploaded=True,
        detail=_detail(text),
        status_code=status_code,
    )


def _failed(
    adapter: str,
    reason: str,
    text: str,
    status_code: int | None = None,
) -> TraceExportResult:
    return TraceExportResult(
        adapter=adapter,
        state="failed",
        uploaded=False,
        detail=_detail(text),
        reason=reason,
        status_code=status_code,
    )


def _secret_value(value: Any) -> str:
    """Accept either a ``SecretStr`` from Settings or a plain string."""

    if value is None:
        return ""
    getter = getattr(value, "get_secret_value", None)
    if callable(getter):
        try:
            return str(getter() or "")
        except Exception:  # never let a broken secret object leak anything
            return ""
    return str(value)


def _adapter_name(settings) -> str:
    return str(getattr(settings, "agent_eval_trace_adapter", "") or "").strip().lower()


def _timeout(settings) -> float:
    raw = getattr(settings, "agent_eval_trace_timeout_seconds", 10.0)
    try:
        return min(60.0, max(0.1, float(raw)))
    except (TypeError, ValueError):
        return 10.0


def _is_sensitive_key(key: Any) -> bool:
    name = str(key).lower()
    if name in _SENSITIVE_EXACT:
        return True
    return any(marker in name for marker in _SENSITIVE_MARKERS)


def _redact(text: str, secrets: tuple[str, ...]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    return text


def _sanitize(value: Any, secrets: tuple[str, ...], depth: int = 0) -> Any:
    if depth > MAX_DEPTH:
        return "[truncated]"
    if isinstance(value, str):
        return _redact(value[:MAX_STRING_CHARS], secrets)
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int | float):
        return value
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= MAX_COLLECTION_ITEMS:
                cleaned["_truncated_keys"] = len(value) - MAX_COLLECTION_ITEMS
                break
            if _is_sensitive_key(key):
                cleaned[str(key)] = "[redacted]"
            else:
                cleaned[str(key)] = _sanitize(item, secrets, depth + 1)
        return cleaned
    if isinstance(value, list | tuple | set):
        items = list(value)
        cleaned_items = [
            _sanitize(item, secrets, depth + 1) for item in items[:MAX_COLLECTION_ITEMS]
        ]
        if len(items) > MAX_COLLECTION_ITEMS:
            cleaned_items.append(f"[truncated {len(items) - MAX_COLLECTION_ITEMS} items]")
        return cleaned_items
    return _sanitize(str(value), secrets, depth + 1)


def _json_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str).encode())


def _cap_json(value: Any, max_bytes: int) -> Any:
    """Return ``value`` or a scalar summary that fits in ``max_bytes``."""

    if _json_bytes(value) <= max_bytes:
        return value
    summary: dict[str, Any] = {
        "truncated": True,
        "original_bytes": _json_bytes(value),
        "note": "report exceeded the export size cap; only a summary was sent",
    }
    if isinstance(value, dict):
        for key in _SUMMARY_KEYS:
            if key in value:
                summary[key] = value[key]
    while _json_bytes(summary) > max_bytes and len(summary) > 1:
        del summary[next(reversed(list(summary)))]
    if _json_bytes(summary) > max_bytes:
        return {"truncated": True}
    return summary


def sanitize_payload(value: Any, *, secrets: tuple[str, ...] = (), max_bytes: int) -> Any:
    """Sanitize a report/artifact value and guarantee a bounded JSON encoding."""

    return _cap_json(_sanitize(value, secrets), max_bytes)


def _as_mapping(report: Any) -> Any:
    if report is None:
        return {}
    if isinstance(report, dict):
        return report
    dump = getattr(report, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="json")
        except TypeError:
            return dump()
    try:
        return dict(report)
    except (TypeError, ValueError):
        return {"value": str(report)}


def _iso_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def build_langfuse_batch(
    report: Any,
    artifacts: Any = None,
    *,
    timestamp: str | None = None,
    secrets: tuple[str, ...] = (),
) -> dict:
    """Build the documented Langfuse ``batch`` ingestion payload.

    One ``trace-create`` event carries the sanitized report; one ``span-create`` event
    records the submitted artifacts. Both are id-stamped and timestamped.
    """

    stamp = timestamp or _iso_now()
    report_payload = sanitize_payload(
        _as_mapping(report), secrets=secrets, max_bytes=MAX_REPORT_BYTES
    )
    artifact_payload = sanitize_payload(
        list(artifacts or []), secrets=secrets, max_bytes=MAX_ARTIFACT_BYTES
    )
    trace_id = uuid.uuid4().hex
    metadata: dict[str, Any] = {"source": "researchos", "export_kind": "agent_eval_report"}
    output: dict[str, Any] = {}
    if isinstance(report_payload, dict):
        for key in _SUMMARY_KEYS:
            if report_payload.get(key) is not None:
                metadata[key] = report_payload[key]
        for key in _METRIC_SUMMARY_KEYS:
            if key in report_payload:
                output[key] = report_payload[key]
    return {
        "batch": [
            {
                "id": uuid.uuid4().hex,
                "type": "trace-create",
                "timestamp": stamp,
                "body": {
                    "id": trace_id,
                    "timestamp": stamp,
                    "name": TRACE_NAME,
                    "input": report_payload,
                    "output": output,
                    "metadata": metadata,
                },
            },
            {
                "id": uuid.uuid4().hex,
                "type": "span-create",
                "timestamp": stamp,
                "body": {
                    "id": uuid.uuid4().hex,
                    "traceId": trace_id,
                    "name": "agent-eval-report",
                    "startTime": stamp,
                    "endTime": stamp,
                    "input": {"artifacts": artifact_payload},
                    "output": output,
                    "metadata": {"source": "researchos", "export_kind": "agent_eval_report"},
                },
            },
        ]
    }


def _endpoint(url: str) -> str:
    if url.rstrip("/").endswith(LANGFUSE_INGESTION_PATH):
        return url.rstrip("/")
    return f"{url.rstrip('/')}{LANGFUSE_INGESTION_PATH}"


def _export_langfuse(report: Any, artifacts: Any, settings) -> TraceExportResult:
    url = str(getattr(settings, "agent_eval_trace_url", "") or "").strip()
    token = _secret_value(getattr(settings, "agent_eval_trace_token", ""))
    if not url:
        return _not_sent(
            "langfuse",
            "missing_url",
            "已选择 Langfuse 轨迹导出，但未配置导出地址；本次评测不上传任何轨迹。",
        )
    if not token:
        return _not_sent(
            "langfuse",
            "missing_token",
            "已选择 Langfuse 轨迹导出，但未配置访问令牌；本次评测不上传任何轨迹。",
        )
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return _failed(
            "langfuse",
            "invalid_url",
            "轨迹导出失败：Langfuse 导出地址不是有效的 HTTP(S) 地址。",
        )
    payload = build_langfuse_batch(report, artifacts, secrets=(token,))
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    try:
        with httpx.Client(
            timeout=_timeout(settings),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = client.post(_endpoint(url), json=payload, headers=headers)
    except httpx.TimeoutException:
        return _failed(
            "langfuse",
            "timeout",
            "轨迹导出失败：请求 Langfuse 超时（详情已隐藏）；本次评测不重试。",
        )
    except httpx.HTTPError as exc:
        return _failed(
            "langfuse",
            "transport_error",
            f"轨迹导出失败：连接 Langfuse 时发生 {type(exc).__name__}（详情已隐藏）；"
            "本次评测不重试。",
        )
    except ValueError:
        return _failed(
            "langfuse",
            "invalid_url",
            "轨迹导出失败：Langfuse 导出地址无法解析。",
        )
    except Exception as exc:  # defensive: never let an export crash a report
        return _failed(
            "langfuse",
            "export_error",
            f"轨迹导出失败：{type(exc).__name__}（详情已隐藏）；本次评测不重试。",
        )
    status = response.status_code
    if 200 <= status < 300:
        return _sent("langfuse", status)
    return _failed(
        "langfuse",
        f"http_{status}",
        f"轨迹导出失败：Langfuse 返回 HTTP {status}（响应体已隐藏）；本次评测不重试。",
        status_code=status,
    )


def _import_mlflow():
    """Lazy import so a deployment without the optional extra pays nothing."""

    import mlflow

    return mlflow


def _numeric_metrics(report: Any) -> dict[str, float]:
    if not isinstance(report, dict):
        return {}
    metrics: dict[str, float] = {}
    for item in report.get("metrics") or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        value = item.get("value")
        if isinstance(name, str) and isinstance(value, int | float) and not isinstance(value, bool):
            metrics[name[:250]] = float(value)
    cost = report.get("cost")
    if isinstance(cost, dict):
        for name in ("avg_latency_ms", "total_tokens", "total_cost", "measured_cases"):
            value = cost.get(name)
            if isinstance(value, int | float) and not isinstance(value, bool):
                metrics[name] = float(value)
    return metrics


def _export_mlflow(report: Any, artifacts: Any, settings) -> TraceExportResult:
    if not bool(getattr(settings, "mlflow_enabled", False)):
        return _not_sent(
            "mlflow",
            "mlflow_disabled",
            "已选择 MLflow 轨迹导出，但 MLFLOW_ENABLED 未开启；本次评测不上传任何轨迹。",
        )
    uri = str(getattr(settings, "mlflow_tracking_uri", "") or "").strip()
    if not uri:
        return _not_sent(
            "mlflow",
            "mlflow_tracking_uri_missing",
            "已选择 MLflow 轨迹导出，但 MLFLOW_TRACKING_URI 为空；本次评测不上传任何轨迹。",
        )
    try:
        mlflow = _import_mlflow()
    except ImportError:
        return _not_sent(
            "mlflow",
            "mlflow_not_installed",
            "已选择 MLflow 轨迹导出，但未安装 MLflow SDK；本次评测不上传任何轨迹。",
        )
    except Exception:
        return _not_sent(
            "mlflow",
            "mlflow_unavailable",
            "已选择 MLflow 轨迹导出，但 MLflow SDK 不可用；本次评测不上传任何轨迹。",
        )
    secrets = (_secret_value(getattr(settings, "agent_eval_trace_token", "")),)
    sanitized = sanitize_payload(
        _as_mapping(report), secrets=secrets, max_bytes=MAX_REPORT_BYTES
    )
    if not isinstance(sanitized, dict):
        sanitized = {"report": sanitized}
    artifact_payload = sanitize_payload(
        list(artifacts or []), secrets=secrets, max_bytes=MAX_ARTIFACT_BYTES
    )
    run_id = str(sanitized.get("run_id") or "unknown")
    experiment_name = (
        str(getattr(settings, "mlflow_experiment_name", "") or "").strip() or "researchos"
    )
    try:
        mlflow.set_tracking_uri(uri)
        mlflow.set_experiment(experiment_name)
        with mlflow.start_run(run_name=f"agent-eval-{run_id}"):
            mlflow.log_dict(sanitized, "agent_eval_report.json")
            if artifact_payload:
                mlflow.log_dict({"artifacts": artifact_payload}, "agent_eval_artifacts.json")
            metrics = _numeric_metrics(sanitized)
            if metrics:
                mlflow.log_metrics(metrics)
    except Exception as exc:
        return _failed(
            "mlflow",
            "mlflow_export_error",
            f"轨迹导出失败：MLflow 返回 {type(exc).__name__}（详情已隐藏）；本次评测不重试。",
        )
    return _sent("mlflow")


def export(report: Any, artifacts: Any, settings) -> TraceExportResult:
    """Send ``report`` to the configured adapter, at most once.

    ``report`` may be a mapping or any object exposing ``model_dump``. ``artifacts`` is an
    optional iterable of artifact descriptors. A ``None`` report is valid: the adapter still
    sends a metadata-only trace so the seam can be exercised without a full report.
    """

    adapter = _adapter_name(settings)
    if not adapter:
        return _not_sent(
            "none",
            "adapter_not_configured",
            "未配置 Langfuse/MLflow 轨迹导出适配器；本次评测不上传任何轨迹。",
        )
    if adapter not in SUPPORTED_ADAPTERS:
        return _not_sent(
            adapter,
            "adapter_not_supported",
            f"未知的轨迹导出适配器 {adapter!r}；本次评测不上传任何轨迹。",
        )
    if adapter == "langfuse":
        return _export_langfuse(report, artifacts, settings)
    return _export_mlflow(report, artifacts, settings)
