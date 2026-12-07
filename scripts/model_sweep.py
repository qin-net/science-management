"""Exercise every model call site against the configured gateway.

The sweep reads the source with :mod:`ast`, finds every ``model.call(...)`` in
``backend/researchos``, resolves the prompt/schema/parser constants, and sends a
small synthetic (never user) corpus through the production ``model.call`` path.
That path performs the same HTTP request, ``stop_reason``/content checks and
Pydantic validation as the real feature, so a green sweep means the configured
gateway can serve every structured prompt in the codebase.

Dynamic prompts (built inside a request handler from request data) are skipped
and listed explicitly. Nothing here writes to the database.

Usage::

    PYTHONPATH=backend python scripts/model_sweep.py
    PYTHONPATH=backend python scripts/model_sweep.py --only translations
    PYTHONPATH=backend python scripts/model_sweep.py --json report.json
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
import time
import traceback
from dataclasses import asdict
from pathlib import Path

import httpx

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from model_sites import Site, find_sites, resolve_site
from researchos import model
from researchos.config import Settings

SYNTHETIC_MESSAGE = """\
<documents>
<block n="1" page="1">示例研究文本：本文提出方法 A，在数据集 B 上相较基线 C 提升了 5%。</block>
<block n="2" page="1">实验设置：学习率 0.001，训练 10 个 epoch，随机种子 42。</block>
</documents>
<paper id="1" title="示例论文">本文研究方法 A 的复现与局限。</paper>
<corpus>
<paper id="11111111-1111-1111-1111-111111111111" title="示例论文" year="2024">
<excerpt>本文提出方法 A，在数据集 B 上相较基线 C 提升了 5%。</excerpt>
<matrix dimension="method">方法 A</matrix>
<matrix dimension="dataset">数据集 B</matrix>
</paper>
</corpus>
<project name="示例项目">目标：验证方法 A 在数据集 B 上的效果。
背景：已有工作只在小规模数据上评估。</project>
<segments><segment id="1">光合作用在叶绿体中进行，把光能转化为化学能。</segment></segments>
<question>方法 A 在数据集 B 上的效果如何？</question>
<conversation></conversation>
要求：严格按系统提示输出一个 JSON 对象，不要 Markdown 或解释文字。\
内容只能取材于上面的示例；没有可用信息时使用空数组、空字符串或 null 等最小合法值。\
"""

# A few prompts only make sense inside their own input envelope. With the generic corpus the
# model may legally answer with an empty object, which would measure the synthetic input
# instead of the prompt/schema. These overrides keep the acceptance run meaningful.
MESSAGE_OVERRIDES = {
    "researchos.api.manuscripts": (
        '<selection operation="polish" target="zh">'
        "Photosynthesis in chloroplasts converts light energy into chemical energy [12]."
        "</selection>"
    ),
    "researchos.api.translations": (
        '<blocks target="zh">\n'
        "<block n=\"1\">Photosynthesis converts light energy into chemical energy.</block>\n"
        "</blocks>"
    ),
}


def message_for(site: Site, override: str | None = None) -> str:
    if override is not None:
        return override
    return MESSAGE_OVERRIDES.get(site.module, SYNTHETIC_MESSAGE)


def raw_probe(settings: Settings, system: str, user_message: str, schema: dict) -> str:
    """Repeat a failed request and return the raw text the model produced."""
    body = {
        "model": settings.model_name,
        "max_tokens": settings.model_max_output_tokens,
        "stream": False,
        "system": system + model.json_contract(schema),
        "messages": [{"role": "user", "content": user_message}],
    }
    response = httpx.post(
        settings.anthropic_base_url.rstrip("/") + "/v1/messages",
        json=body,
        headers={
            "x-api-key": settings.anthropic_api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        timeout=settings.model_timeout_seconds,
    )
    payload = response.json()
    content = payload.get("content") or []
    text = "".join(
        block.get("text", "")
        for block in content
        if isinstance(block, dict) and block.get("type") == "text"
    )
    return f"stop={payload.get('stop_reason')} text={text[:1200]!r}"


def run_site(
    settings: Settings, site: Site, debug: bool = False, message: str | None = None
) -> None:
    started = time.perf_counter()
    system = schema = None
    user_message = message_for(site, message)
    try:
        module = importlib.import_module(site.module)
        system, schema, parse = resolve_site(module, site)
        if not isinstance(system, str):
            raise TypeError(f"system resolved to {type(system).__name__}, not str")
        if not isinstance(schema, dict):
            raise TypeError(f"schema resolved to {type(schema).__name__}, not dict")
        result = model.call(
            settings,
            system=system,
            user_message=user_message,
            schema=schema,
            parse=parse,
        )
        site.status = "ok"
        site.model = result.model
        site.detail = f"in={result.input_tokens} out={result.output_tokens}"
    except model.ModelFailure as failure:
        site.status = "model_failure"
        site.detail = f"{failure.error_class}: {failure}"
        if debug and isinstance(system, str) and isinstance(schema, dict):
            try:
                site.detail += "\n" + raw_probe(settings, system, user_message, schema)
            except Exception as exc:  # noqa: BLE001 - report the probe failure verbatim
                site.detail += f"\nraw probe failed: {type(exc).__name__}: {exc}"
    except Exception as exc:  # noqa: BLE001 - report every failure and keep sweeping
        site.status = "error"
        site.detail = f"{type(exc).__name__}: {exc}"
        site.detail += "\n" + traceback.format_exc(limit=2)
    finally:
        site.elapsed = round(time.perf_counter() - started, 2)


def run_wrappers(settings: Settings) -> list[Site]:
    wrappers = [
        ("model.ask", model.ask),
        ("model.survey", model.survey),
        ("model.related_work", model.related_work),
    ]
    results = []
    for name, fn in wrappers:
        site = Site(
            module="researchos.model",
            line=0,
            system_expr=name,
            schema_expr=name,
            parse_expr=name,
        )
        started = time.perf_counter()
        try:
            result = fn(settings, SYNTHETIC_MESSAGE)
            site.status = "ok"
            site.model = result.model
            site.detail = f"in={result.input_tokens} out={result.output_tokens}"
        except model.ModelFailure as failure:
            site.status = "model_failure"
            site.detail = f"{failure.error_class}: {failure}"
        except Exception as exc:  # noqa: BLE001 - a wrapper failure must not stop the sweep
            site.status = "error"
            site.detail = f"{type(exc).__name__}: {exc}"
        finally:
            site.elapsed = round(time.perf_counter() - started, 2)
        results.append(site)
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="", help="substring filter on module/line")
    parser.add_argument("--json", default="", help="write the full report here")
    parser.add_argument("--synthetic", default="", help="override the synthetic user message file")
    parser.add_argument("--debug", action="store_true", help="probe failures for raw model text")
    args = parser.parse_args()

    message = SYNTHETIC_MESSAGE
    if args.synthetic:
        message = Path(args.synthetic).read_text(encoding="utf-8")
        globals()["SYNTHETIC_MESSAGE"] = message

    settings = Settings()
    if not settings.anthropic_api_key:
        print("ANTHROPIC_API_KEY is not configured", file=sys.stderr)
        return 2
    print(f"gateway={settings.anthropic_base_url} model={settings.model_name}")

    sites = find_sites()
    if args.only:
        sites = [s for s in sites if args.only in f"{s.module}:{s.line}" or args.only in s.module]
    print(f"call sites: {len(sites)} (+3 wrappers)\n")

    override = message if args.synthetic else None
    for site in sites:
        run_site(settings, site, debug=args.debug, message=override)

    wrappers = run_wrappers(settings)
    if args.only:
        wrappers = [w for w in wrappers if args.only in w.system_expr]

    rows = sites + wrappers
    for row in rows:
        mark = {
            "ok": "OK  ",
            "model_failure": "FAIL",
            "error": "ERR ",
            "pending": "SKIP",
        }[row.status]
        print(
            f"{mark} {row.module}:{row.line} [{row.system_expr} / {row.schema_expr}] "
            f"{row.elapsed:5.2f}s {row.detail.splitlines()[0] if row.detail else ''}"
        )

    ok = sum(1 for r in rows if r.status == "ok")
    print(f"\n{ok}/{len(rows)} passed")
    if args.json:
        Path(args.json).write_text(
            json.dumps([asdict(r) for r in rows], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"report: {args.json}")
    return 0 if ok == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
