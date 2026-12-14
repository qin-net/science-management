#!/usr/bin/env python3
"""Browser acceptance D1-D3 in specs/001, against a real stack.

Starts PostgreSQL, the API, workers and a production web build on their own ports, database
and storage, runs Playwright, and stops everything. The upstream sources and language model
are local fixtures. Needs Chromium: npm --prefix web exec -- playwright install chromium

Run from the repo root: backend/.venv/bin/python scripts/e2e.py [playwright arguments]
Set E2E_VERSITYGW to a VersityGW executable to run against an isolated private S3 bucket.
"""

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import defusedxml.ElementTree as ET
import pgserver
import psycopg

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
WEB = ROOT / "web"
PGDATA = ROOT / "data" / "pg-e2e"
STORAGE = ROOT / "data" / "files-e2e"
FIXTURES = WEB / "e2e" / ".fixtures"
API_PORT = 8100
WEB_PORT = 3100
START_TIMEOUT_SECONDS = 60

CONTROL_PORT = 8101

sys.path.insert(0, str(BACKEND))
from tests import pdf_samples
from tests.fake_model import FakeModel, ModelReply, answer, message_reply
from tests.fake_upstream import ARXIV_EMPTY, FakeUpstream, Reply

JSON = {"Content-Type": "application/json"}
EMPTY = {
    "arxiv": Reply(body=ARXIV_EMPTY),
    "openalex": Reply(body='{"meta": {"count": 0}, "results": []}', headers=JSON),
    "crossref": Reply(
        body='{"message": {"total-results": 0, "items": []}}', headers=JSON
    ),
    "ieee": Reply(body='{"total_records": 0, "articles": []}', headers=JSON),
    "acm": Reply(body='{"message": {"total-results": 0, "items": []}}', headers=JSON),
}
# Seconds a "slow" source stays silent: longer than SEARCH_SOURCE_TIMEOUT_SECONDS (2) so it times
# out, and the one retry makes the source take about four seconds in all.
SLOW_SECONDS = 5.0
# A "delayed" source answers normally, but late enough for a test to see the search in progress.
DELAYED_SECONDS = 1.5


def apply_mode(upstream: FakeUpstream, source: str, mode: str) -> None:
    """Make one fake source behave a certain way. Used by the browser tests."""
    defaults = FakeUpstream()
    default = defaults.handlers[source]
    if mode == "ok":
        upstream.handlers[source] = default
    elif mode == "empty":
        upstream.set(source, EMPTY[source])
    elif mode == "rate_limited":
        upstream.set(source, Reply(429, "slow down", {"Retry-After": "30"}))
    elif mode == "unavailable":
        upstream.set(source, Reply(503, "down"))
    elif mode == "slow":
        upstream.set(source, Reply(delay=SLOW_SECONDS))
    elif mode == "delayed":
        upstream.handlers[source] = lambda seen: Reply(
            **{**vars(default(seen)), "delay": DELAYED_SECONDS}
        )
    elif mode == "bad_json":
        upstream.set(source, Reply(body="{not json", headers=JSON))
    elif mode == "markup":
        upstream.handlers[source] = lambda seen: _markup(default(seen), source)
    else:
        raise ValueError(f"unknown mode {mode}")


def _markup(reply: Reply, source: str) -> Reply:
    """Put script-looking text into titles and abstracts of the recorded reply."""
    body = reply.body.decode() if isinstance(reply.body, bytes) else reply.body
    hostile = "<img src=x onerror=window.__pwned=1>PWNED-TITLE"
    if source == "arxiv":
        head, entry, rest = body.partition("<entry>")
        rest = rest.replace("<title>", f"<title>{hostile.replace('<', '&lt;')} ", 1)
        body = head + entry + rest
    elif source == "openalex":
        data = json.loads(body)
        for work in data["results"]:
            work["title"] = hostile + (work.get("title") or "")
        body = json.dumps(data)
    elif source == "ieee":
        data = json.loads(body)
        for article in data["articles"]:
            article["article_title"] = hostile + (article.get("article_title") or "")
        body = json.dumps(data)
    else:
        data = json.loads(body)
        for item in data["message"]["items"]:
            item["title"] = [hostile + ((item.get("title") or [""])[0])]
        body = json.dumps(data)
    return Reply(reply.status, body, reply.headers)


HOSTILE = "<img src=x onerror=window.__pwned=1>"

EXPERIMENT_CATEGORIES = (
    "baselines",
    "datasets",
    "metrics",
    "ablations",
    "conditions",
    "limitations",
)
EXPERIMENT_KEYWORDS = {
    "baselines": "baseline",
    "datasets": "dataset",
    "metrics": "metric",
    "ablations": "ablation",
    "conditions": "settings",
    "limitations": "limitation",
}


def experiment_design_reply(body: dict) -> ModelReply:
    """Copy an exact quote out of the block that names each category, as the real model must."""
    out: dict[str, list[dict]] = {name: [] for name in EXPERIMENT_CATEGORIES}
    content = body["messages"][0]["content"]
    try:
        root = ET.fromstring(f"<root>{content}</root>")
    except ET.ParseError:
        return message_reply(text=json.dumps(out))
    blocks = [(element.get("n"), element.text or "") for element in root.iter("block")]
    for category, keyword in EXPERIMENT_KEYWORDS.items():
        for number, text in blocks:
            if number and keyword in text.lower():
                out[category].append(
                    {
                        "text": text,
                        "inferred": False,
                        "evidence": [{"block_number": int(number), "quote": text}],
                    }
                )
                break
    if out["conditions"]:
        out["conditions"].append(
            {
                "text": "推断：实验可能只用了一张 GPU。",
                "inferred": True,
                "evidence": [],
            }
        )
    return message_reply(text=json.dumps(out))


def formula_reply(body: dict) -> ModelReply:
    """Quote the formula, symbol and assumption lines exactly as the server sent them."""
    content = body["messages"][0]["content"]
    empty = {"symbols": [], "formulas": [], "steps": [], "assumptions": []}
    try:
        root = ET.fromstring(f"<root>{content}</root>")
    except ET.ParseError:
        return message_reply(text=json.dumps(empty))
    blocks = [
        (int(element.get("n")), element.text or "")
        for element in root.iter("block")
        if element.get("n")
    ]

    def find(*words: str) -> tuple[int, str] | None:
        return next(
            (
                (number, text)
                for number, text in blocks
                if all(word in text.lower() for word in words)
            ),
            None,
        )

    formula = find("formula")
    weight = find("symbol:", "w_q")
    key = find("symbol:", "d_k")
    assumption = find("assumption")
    if not (formula or weight or key or assumption):
        return message_reply(text=json.dumps(empty))

    def evidence(found: tuple[int, str] | None) -> list[dict]:
        return [] if found is None else [{"block_number": found[0], "quote": found[1]}]

    symbols = [
        {
            "symbol": "W_q",
            "meaning": "query weight matrix",
            "shape": "d_model × d_k",
            "dimension_names": ["d_model", "d_k"],
            "inferred": False,
            "evidence": evidence(weight),
        },
        {
            "symbol": "d_k",
            "meaning": "key dimension",
            "shape": "",
            "dimension_names": [],
            "inferred": False,
            "evidence": evidence(key),
        },
        {
            "symbol": "d_in",
            "meaning": "推测的输入维度",
            "shape": "d_model",
            "dimension_names": [],
            "inferred": True,
            "evidence": [],
        },
    ]
    symbols = [entry for entry in symbols if entry["inferred"] or entry["evidence"]]
    payload = {
        "symbols": symbols,
        "formulas": [
            {
                "statement": "y = W_q x + b",
                "evidence": evidence(formula),
            }
        ]
        if formula
        else [],
        "steps": [
            {
                "text": "先用 W_q 做线性变换，再加偏置 b。",
                "inferred": False,
                "evidence": evidence(formula),
            },
            {
                "text": "这里可能省略了归一化层。",
                "inferred": True,
                "evidence": [],
            },
        ]
        if formula
        else [],
        "assumptions": [
            {
                "text": assumption[1],
                "inferred": False,
                "evidence": evidence(assumption),
            }
        ]
        if assumption
        else [],
    }
    return message_reply(text=json.dumps(payload))

def experiment_data_reply(body: dict) -> ModelReply:
    """Copy exact quotes from the blocks that mention each kind of experiment data."""
    out: dict[str, list[dict]] = {
        "datasets": [],
        "metrics": [],
        "baselines": [],
        "tables": [],
        "results": [],
    }
    content = body["messages"][0]["content"]
    try:
        root = ET.fromstring(f"<root>{content}</root>")
    except ET.ParseError:
        return message_reply(text=json.dumps(out))
    blocks = [(element.get("n"), element.text or "") for element in root.iter("block")]

    def first(*keywords: str) -> tuple[str, str] | None:
        for number, text in blocks:
            lowered = text.lower()
            if number and all(word in lowered for word in keywords):
                return number, text
        return None

    def add_ref(key: str, name: str, unit: str, *keywords: str) -> None:
        found = first(*keywords)
        if found is not None:
            number, text = found
            out[key].append(
                {"name": name, "unit": unit, "block_number": int(number), "quote": text}
            )

    add_ref("datasets", "ImageNet-1K", "", "dataset")
    add_ref("metrics", "top-1 accuracy", "%", "metric")
    add_ref("baselines", "ResNet-50", "", "baseline")

    table_block = first("table 1")
    if table_block is not None:
        number, text = table_block
        out["tables"].append(
            {
                "table_no": "Table 1",
                "caption": "Results on ImageNet-1K.",
                "block_number": int(number),
                "quote": text,
                "rows": [
                    ["Method", "Top-1 (%)", "Params (M)"],
                    ["Ours", "82.3", "25.6"],
                    ["ResNet-50", "76.5", "25.6"],
                ],
            }
        )

    text_result = first("result", "82.3")
    if text_result is not None:
        number, text = text_result
        out["results"].append(
            {
                "dataset": "ImageNet-1K",
                "metric": "top-1 accuracy",
                "method": "Ours",
                "value": "82.3",
                "unit": "%",
                "table_no": "Table 1",
                "source": "table",
                "estimated": False,
                "block_number": int(number),
                "quote": text,
            }
        )

    figure_result = first("figure 3")
    if figure_result is not None:
        number, text = figure_result
        out["results"].append(
            {
                "dataset": "ImageNet-1K",
                "metric": "top-1 accuracy",
                "method": "Ours",
                "value": "84.1" if "84.1" in text else "unknown",
                "unit": "%",
                "table_no": "Figure 3",
                "source": "figure",
                "estimated": True,
                "block_number": int(number),
                "quote": text,
            }
        )
    return message_reply(text=json.dumps(out))


def formula_explain_reply(body: dict) -> ModelReply:
    """Quote the detected formula exactly and add one unsupported reading the server must drop."""
    content = body["messages"][0]["content"]
    try:
        root = ET.fromstring(f"<root>{content}</root>")
    except ET.ParseError:
        return message_reply(text=json.dumps({"segments": []}))
    formula = next(
        (
            (int(element.get("n")), element.text or "")
            for element in root.iter("block")
            if element.get("n") and "=" in (element.text or "")
        ),
        None,
    )
    if formula is None:
        return message_reply(text=json.dumps({"segments": []}))
    number, text = formula
    return message_reply(
        text=json.dumps(
            {
                "segments": [
                    {
                        "text": "AI 解释：该式先做线性变换，再加偏置 b。",
                        "evidence": [{"block_number": number, "quote": text}],
                    },
                    {
                        "text": "AI 解释：这里一定省略了归一化层。",
                        "evidence": [
                            {"block_number": number, "quote": "This sentence is not in the paper."}
                        ],
                    },
                ]
            }
        )
    )


def echo_glossary(body: dict) -> ModelReply:
    """Translate block 1 as the glossary targets it was sent, so the browser can see them."""
    content = body["messages"][0]["content"]
    root = ET.fromstring(f"<root>{content}</root>")
    targets = [term.get("target") for term in root.iter("term")]
    words = "术语：" + "、".join(targets) if targets else "没有术语"
    return message_reply(text=json.dumps({"translations": [{"n": 1, "text": words}]}))


def echo_all_translations(body: dict, hostile: bool = False) -> ModelReply:
    """Translate every numbered block the server sent, so the whole-document view fills up."""
    content = body["messages"][0]["content"]
    root = ET.fromstring(f"<root>{content}</root>")
    mark = HOSTILE if hostile else ""
    items = [
        {"n": int(block.get("n", "1")), "text": f"{mark}译文：{block.text or ''}"}
        for block in root.iter("block")
    ]
    return message_reply(text=json.dumps({"translations": items}))


def echo_suggestion(body: dict) -> ModelReply:
    """Return the selected passage with a visible mark, keeping every citation marker."""
    content = body["messages"][0]["content"]
    root = ET.fromstring(f"<root>{content}</root>")
    selection = root.find("selection")
    text = selection.text or ""
    if selection.get("operation") == "translate":
        mark = "（已译为英文）" if selection.get("target") == "English" else "（已译为中文）"
    else:
        mark = "（已润色）"
    return message_reply(
        text=json.dumps({"suggestion": f"{text}{mark}", "notes": ["保留引用标记"]})
    )
def lab_reply(body: dict) -> ModelReply:
    """A grounded opportunity report built from the papers the prompt actually names."""
    content = body["messages"][0]["content"]
    root = ET.fromstring(f"<root>{content}</root>")
    papers = [paper for paper in root.iter("paper") if paper.get("id")]
    ids = [paper.get("id") for paper in papers]
    years: dict[str, int] = {}
    for paper in papers:
        raw = paper.get("year") or ""
        if raw.isdigit():
            years[paper.get("id")] = int(raw)
    excerpts = [element.text or "" for element in root.iter("excerpt")]
    quote = next(
        ("Marker text 1" for text in excerpts if "Marker text" in text),
        excerpts[0].strip().splitlines()[0].strip() if excerpts else "",
    )
    if not ids:
        ids = ["00000000-0000-0000-0000-000000000000"]
    evolution = [
        {
            "paper_id": paper_id,
            "year": years.get(paper_id, 2020),
            "contribution": f"关于方向的一项真实工作（{index + 1}）。",
        }
        for index, paper_id in enumerate(ids[:2])
    ]
    payload = {
        "directions": [
            {
                "name": "小样本条件下的方法比较",
                "summary": "项目文献围绕可核对的原文片段讨论方法比较，仍需人工归纳。",
                "paper_ids": ids[:2],
                "reasons": [
                    {"paper_id": ids[0], "reason": "该文提供了可定位到原文的代表工作。"}
                ],
                "evolution": evolution,
            }
        ],
        "gaps": [
            {
                "description": "现有文献没有报告同一数据划分下的对照结果。",
                "kind": "missing_comparison",
                "evidence": [{"paper_id": ids[0], "quote": quote}],
            }
        ],
        "questions": [
            {
                "question": "在统一数据划分下，两种方法能否缩小已报告的差距？",
                "rationale": "空白来自矩阵中缺少同条件比较。",
                "gap_index": 0,
                "evidence_paper_ids": ids[:2],
                "unknowns": ["缺少统一的评价脚本"],
                "validation_path": "固定数据划分与随机种子，复现两种方法并比较区间。",
            }
        ],
        "risks": ["语料较小，结论需专家复核。"],
        "next_actions": ["补齐同条件实验并核对原文。"],
    }
    return message_reply(text=json.dumps(payload))


def conflict_candidates_reply(body: dict) -> ModelReply:
    """Quote the first real block of two different papers, plus one invented quote."""
    content = body["messages"][0]["content"]
    root = ET.fromstring(f"<root>{content}</root>")
    papers = [
        paper
        for paper in root.iter("paper")
        if paper.get("id") and any((block.text or "").strip() for block in paper.iter("block"))
    ]
    if len(papers) < 2:
        return message_reply(text=json.dumps({"candidates": []}))
    first, second = papers[0], papers[1]

    def first_block(paper):
        return next(block for block in paper.iter("block") if (block.text or "").strip())

    left, right = first_block(first), first_block(second)
    return message_reply(
        text=json.dumps(
            {
                "candidates": [
                    {
                        "topic": "相同任务上的相反结论",
                        "claim_a": {"paper_id": first.get("id"), "quote": left.text or ""},
                        "claim_b": {"paper_id": second.get("id"), "quote": right.text or ""},
                        "why_uncertain": "两篇论文的数据划分和评测条件可能不同，需要人工核对。",
                    },
                    {
                        "topic": "伪造引文",
                        "claim_a": {
                            "paper_id": first.get("id"),
                            "quote": "This quote is not in any paper.",
                        },
                        "claim_b": {"paper_id": second.get("id"), "quote": right.text or ""},
                        "why_uncertain": "模型编造了引文，应被服务端丢弃。",
                    },
                ]
            }
        )
    )
def lab_code_reply(body: dict) -> ModelReply:
    """Quote one real line from the file snapshot plus one fabricated line."""
    content = body["messages"][0]["content"]
    root = ET.fromstring(f"<root>{content}</root>")
    file_element = root.find("file")
    request = root.find("request")
    action = request.get("action") if request is not None else "explain"
    text = (file_element.text or "") if file_element is not None else ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    quote = lines[0] if lines else ""
    suggestion = {
        "title": "当前逻辑",
        "explanation": "这里引用了当前文件版本中的真实一行。",
        "evidence": [
            {"quote": quote},
            {"quote": "This quote was never in the file."},
        ],
        "proposed_code": "",
    }
    payload = {
        "answerable": bool(lines),
        "summary": "当前文件包含一段可核对的代码；这只是解释，不是正确性证明。",
        "suggestions": [suggestion] if lines else [],
        "proposed_content": "print('draft')\n" if action == "generate" else "",
        "caveats": ["仅根据当前版本可见内容。"],
    }
    return message_reply(text=json.dumps(payload))
def meeting_ppt_reply(body: dict) -> ModelReply:
    """Quote the slide text the server actually sent, plus one quote it must drop."""
    content = body["messages"][0]["content"]
    root = ET.fromstring(f"<root>{content}</root>")
    slides = list(root.iter("slide"))
    if root.find(".//follow_up_question") is not None:
        quote = ""
        for slide in slides:
            text = slide.findtext("body") or ""
            quote = next((line.strip() for line in text.splitlines() if line.strip()), "")
            if quote:
                break
        payload = {
            "answerable": True,
            "answer": "这是 AI 模拟追问的回答，依据来自已导入的第 1 页。",
            "citations": [
                {"slide_number": 1, "quote": quote, "evidence_numbers": []}
            ],
        }
        return message_reply(text=json.dumps(payload))
    questions = []
    for slide in slides:
        number = int(slide.get("number", "1"))
        text = slide.findtext("body") or ""
        quote = next((line.strip() for line in text.splitlines() if line.strip()), "")
        questions.append(
            {
                "slide_number": number,
                "question": f"第 {number} 页的结论有什么依据？",
                "rationale": "听众希望核对这一页的结论。",
                "quote": quote,
                "evidence_numbers": [],
            }
        )
    questions.append(
        {
            "slide_number": 1,
            "question": "这句引用不在幻灯片里",
            "rationale": "服务端应丢弃这条问题。",
            "quote": "This sentence is not in the presentation.",
            "evidence_numbers": [],
        }
    )
    return message_reply(text=json.dumps({"questions": questions}))


def apply_model_mode(model: FakeModel, mode: str) -> None:
    """Make the fake language model behave a certain way for the browser tests."""
    if mode == "ok":
        model.default = message_reply(
            text=answer(
                True,
                [
                    {"text": "Answer with evidence.", "block_numbers": [1, 999]},
                    {"text": "Answer without a source.", "block_numbers": []},
                ],
            )
        )
    elif mode == "late_fact":
        def late_fact_reply(body: dict) -> ModelReply:
            # Cite whichever numbered source actually contains the late fact, so document
            # order and retrieved filler cannot hide it.
            root = ET.fromstring(f"<root>{body['messages'][0]['content']}</root>")
            number = next(
                (
                    int(block.get("n", "1"))
                    for block in root.iter("block")
                    if "Orion" in (block.text or "")
                ),
                None,
            )
            segments = (
                [{"text": "Answer with evidence.", "block_numbers": [number]}]
                if number is not None
                else []
            )
            return message_reply(text=answer(True, segments))
        model.responder = late_fact_reply
    elif mode == "hostile":
        model.default = message_reply(
            text=answer(True, [{"text": f"{HOSTILE}claim", "block_numbers": [1]}])
        )
    elif mode in ("survey", "survey_bad_evidence"):
        def survey_reply(body: dict) -> ModelReply:
            # Use the first block exactly as the server sent it, so the happy path cannot fail
            # because a quote was transcribed differently by the stub.
            root = ET.fromstring(f"<root>{body['messages'][0]['content']}</root>")
            block = next(root.iter("block"))
            quote = block.text or ""
            if mode == "survey_bad_evidence":
                quote = "Text that is not in the paper."
            evidence = [
                {
                    "paper": int(block.get("paper", "1")),
                    "block": int(block.get("n", "1")),
                    "quote": quote,
                    "page": int(block.get("page", "1")),
                }
            ]
            themes = [
                {
                    "heading": f"Theme {index}: marker studies",
                    "text": "The studies use marker text [1] and an invented [999].",
                    "papers": [1, 999],
                    "evidence": evidence,
                }
                for index in range(1, 5)
            ]
            return message_reply(
                text=json.dumps(
                    {
                        "title": "A survey of marker studies",
                        "introduction": {
                            "heading": "Introduction",
                            "text": "Marker text appears across the studies [1].",
                            "papers": [1],
                            "evidence": evidence,
                        },
                        "sections": themes,
                        "future_directions": {
                            "heading": "Gaps and future directions",
                            "text": "More evidence is needed [1].",
                            "papers": [1],
                            "evidence": evidence,
                        },
                        "references": [1, 999],
                    }
                )
            )

        model.responder = survey_reply
    elif mode == "unanswerable":
        model.default = message_reply(text=answer(False, []))
    elif mode == "down":
        model.default = ModelReply(500, {"type": "error"})
    elif mode == "busy":
        model.default = ModelReply(529, {"type": "error"})
    elif mode in ("translate_all", "translate_all_hostile"):
        model.responder = lambda body: echo_all_translations(
            body, hostile=mode == "translate_all_hostile"
        )
    elif mode in ("translate", "translate_hostile"):
        # Every request in the browser tests translates one block, so block 1 is the only one.
        words = f"{HOSTILE}译文" if mode == "translate_hostile" else "标记文本（译文）"
        model.default = message_reply(
            text=json.dumps({"translations": [{"n": 1, "text": words}]})
        )
    elif mode == "translate_glossary":
        model.responder = echo_glossary
    elif mode == "suggestion":
        model.responder = echo_suggestion
    elif mode in ("motivation", "motivation_hostile"):
        mark = HOSTILE if mode == "motivation_hostile" else ""
        model.default = message_reply(
            text=json.dumps(
                {
                    "author_statements": [
                        {"text": f"{mark}Authors name a gap.", "block_numbers": [1]},
                        {
                            "text": "Authors said something unfindable.",
                            "block_numbers": [999],
                        },
                    ],
                    "interpretations": [
                        {"text": f"{mark}Reading with a basis.", "block_numbers": [1]},
                        {"text": "Reading without a basis.", "block_numbers": []},
                    ],
                }
            )
        )
    elif mode in ("drafts", "drafts_hostile"):
        mark = HOSTILE if mode == "drafts_hostile" else ""
        base = {
            "description": "",
            "priority": "high",
            "after_tasks": [],
            "after_drafts": [],
        }
        model.default = message_reply(
            text=json.dumps(
                {
                    "drafts": [
                        base
                        | {
                            "title": f"{mark}Draft with a source",
                            "description": "Described by the model.",
                            "rationale": f"{mark}Needed for the goal.",
                            "block_numbers": [1],
                            "after_tasks": [1],
                        },
                        base
                        | {
                            "title": "Draft without a source",
                            "priority": "low",
                            "rationale": "Comes after the first.",
                            "block_numbers": [],
                            "after_drafts": [0],
                        },
                        base
                        | {"title": "", "rationale": "dropped", "block_numbers": []},
                    ]
                }
            )
        )
    elif mode in ("plan", "plan_hostile"):
        mark = HOSTILE if mode == "plan_hostile" else ""
        model.default = message_reply(
            text=json.dumps(
                {
                    "topic": f"{mark}Leaf disease on phones",
                    "field": "Computer vision",
                    "year_from": 2021,
                    "year_to": 0,
                    "keywords": [
                        {"language": "en", "text": f"{mark}lightweight leaf disease"},
                        {"language": "zh", "text": "叶片病害识别"},
                        {"language": "en", "text": "LIGHTWEIGHT leaf disease"},
                    ],
                }
            )
        )
    elif mode == "multi_round":
        def multi_round_reply(body: dict) -> ModelReply:
            # LIT-09 sends one model call per round. The first round has no planned queries,
            # so counting them tells the fake which round it is answering.
            content = body["messages"][0]["content"]
            if content.count("<query>") == 0:
                texts = ["transformer long sequence attention", "self attention complexity"]
            else:
                texts = ["transformer long sequence survey"]
            return message_reply(
                text=json.dumps(
                    {
                        "queries": [
                            {"text": text, "rationale": "浏览器用例的子查询"}
                            for text in texts
                        ]
                    }
                )
            )

        model.responder = multi_round_reply
    elif mode in ("memory", "memory_hostile"):
        mark = HOSTILE if mode == "memory_hostile" else ""
        model.default = message_reply(
            text=json.dumps(
                {
                    "memories": [
                        {
                            "kind": "direction",
                            "text": f"{mark}Leaf disease on phones",
                            "basis": [1],
                        },
                        {
                            "kind": "preference",
                            "text": "Recent English papers",
                            "basis": [1],
                        },
                        {"kind": "direction", "text": "Without a basis", "basis": []},
                    ]
                }
            )
        )
    elif mode in ("analysis", "analysis_slow", "analysis_external"):
        def analysis_reply(body: dict) -> ModelReply:
            if mode == "analysis_slow":
                time.sleep(4)
            content = body["messages"][0]["content"]
            if mode == "analysis_external" and (
                "<external_search_allowed>true</external_search_allowed>" in content
            ):
                payload = {"action": "external_search", "query": "", "claims": []}
            elif "<search_allowed>true</search_allowed>" in content:
                payload = {"action": "search", "query": "marker", "claims": []}
            else:
                payload = {"action": "report", "query": "", "claims": [
                    {"text": "A finding from the uploaded paper.", "sources": [1]},
                ]}
            return message_reply(text=json.dumps(payload))

        model.responder = analysis_reply
    elif mode == "limitations":
        model.default = message_reply(
            text=json.dumps(
                {
                    "author_stated": [
                        {
                            "text": "Authors name a stated limitation.",
                            "quote": "Marker text",
                            "block_numbers": [1],
                        },
                        {
                            "text": "Authors said an unfindable quote.",
                            "quote": "not in this paper",
                            "block_numbers": [1],
                        },
                    ],
                    "model_inferred": [
                        {
                            "text": "A direction grounded in the text.",
                            "quote": "Marker text",
                            "block_numbers": [1],
                        },
                        {
                            "text": "A direction without a quote.",
                            "quote": "",
                            "block_numbers": [2],
                        },
                        {"text": "A direction with no block.", "quote": "", "block_numbers": []},
                    ],
                }
            )
        )
    elif mode == "limitations_empty":
        model.default = message_reply(
            text=json.dumps({"author_stated": [], "model_inferred": []})
        )
    elif mode == "paper_code":
        model.default = message_reply(
            text=json.dumps(
                {
                    "filename": "method.py",
                    "code": (
                        "# AI-generated sketch; needs human verification.\n"
                        "import torch\n\n"
                        "class Method(torch.nn.Module):\n"
                        "    def forward(self, x):\n"
                        "        return x\n"
                    ),
                    "summary": "实现论文描述的方法草稿。",
                    "grounded_details": [
                        {"detail": "作者描述的方法。", "block_number": 1, "quote": "Marker text"},
                        {"detail": "无法核对的说明。", "block_number": 1, "quote": "not in this paper"},
                    ],
                    "dependencies": ["torch"],
                    "assumptions": ["未说明批量大小，暂用 32。"],
                    "reported_results": [
                        {"name": "正文标记", "value": "Marker", "block_number": 1, "quote": "Marker text"},
                        {"name": "Invented", "value": "99%", "block_number": 1, "quote": "Marker text"},
                    ],
                }
            )
        )
    elif mode == "paper_code_empty":
        model.default = message_reply(
            text=json.dumps(
                {
                    "filename": "",
                    "code": "",
                    "summary": "",
                    "grounded_details": [],
                    "dependencies": [],
                    "assumptions": [],
                    "reported_results": [],
                }
            )
        )
    elif mode == "experiment_design":
        model.responder = experiment_design_reply
    elif mode == "formula":
        model.responder = formula_reply

    elif mode == "experiment_data":
        model.responder = experiment_data_reply

    elif mode == "formula_explain":
        model.responder = formula_explain_reply
    elif mode == "meeting_ppt":
        model.responder = meeting_ppt_reply
    elif mode == "lab":
        model.responder = lab_reply
    elif mode == "conflicts":
        model.responder = conflict_candidates_reply
    elif mode == "lab_code":
        model.responder = lab_code_reply
    elif mode == "motivation_empty":
        model.default = message_reply(
            text=json.dumps({"author_statements": [], "interpretations": []})
        )
    elif mode == "daily_report":
        def daily_reply(body: dict) -> ModelReply:
            # Cite the first real event the server sent, plus one invented event, so the browser
            # can prove that only the real source survives.
            content = body["messages"][0]["content"]
            ids = re.findall(r'<event id="([^"]+)"', content)
            payload = {
                "summary": "今天推进了项目工作。",
                "sections": [
                    {
                        "heading": "进展",
                        "items": [
                            {"text": "完成了一项真实活动。", "source_ids": ids[:1]},
                            {
                                "text": "引用不存在的事件。",
                                "source_ids": ["00000000-0000-0000-0000-000000000000"],
                            },
                        ],
                    }
                ],
            }
            return message_reply(text=json.dumps(payload))

        model.responder = daily_reply
    elif mode == "pulse":
        model.default = message_reply(
            text=json.dumps(
                {
                    "explanation": "记录集中出现，可能与当前研究安排有关，仍需人工核实。",
                },
                ensure_ascii=False,
            )
        )

    elif mode == "copilot":
        def copilot_reply(body: dict) -> ModelReply:
            # Cite one real workspace source plus one invented source, so the browser can prove
            # the server keeps only evidence it actually sent.
            content = body["messages"][0]["content"]
            ids = re.findall(r'<source id="([^"]+)"', content)
            payload = {
                "answerable": True,
                "segments": [
                    {"text": "根据当前工作区的记录，这里有一项真实内容。", "source_ids": ids[:1]},
                    {
                        "text": "这条内容引用了不存在的来源。",
                        "source_ids": ["00000000-0000-0000-0000-000000000000"],
                    },
                ],
            }
            return message_reply(text=json.dumps(payload))

        model.responder = copilot_reply
    elif mode in ("repro", "repro_hostile"):
        mark = HOSTILE if mode == "repro_hostile" else ""
        model.default = message_reply(
            text=json.dumps(
                {
                    "items": [
                        {
                            "category": "environment",
                            "label": "运行环境",
                            "value": f"{mark}作者使用 Python 运行实验。",
                            "kind": "author_stated",
                            "quote": "Marker text",
                            "block_number": 1,
                        },
                        {
                            "category": "hyperparameters",
                            "label": "学习率",
                            "value": "作者给出固定的学习率。",
                            "kind": "author_stated",
                            "quote": "Marker text",
                            "block_number": 1,
                        },
                        {
                            "category": "seeds",
                            "label": "随机种子",
                            "value": "模型推断：作者可能使用默认种子。",
                            "kind": "inferred",
                            "quote": "",
                            "block_number": 0,
                        },
                        {
                            "category": "dataset",
                            "label": "数据集脚本",
                            "value": "作者提供下载脚本。",
                            "kind": "author_stated",
                            "quote": "This command was never in the paper.",
                            "block_number": 1,
                        },
                    ],
                    "missing": [
                        {
                            "category": "hyperparameters",
                            "label": "最优学习率",
                            "reason": "原文只给出设置，没有说明最终取值。",
                        }
                    ],
                }
            )
        )
    elif mode == "repro_empty":
        model.default = message_reply(text=json.dumps({"items": [], "missing": []}))
    elif mode == "meeting_extract":
        model.default = message_reply(
            text=json.dumps(
                {
                    "advisor_suggestions": [
                        {
                            "text": "先固定数据划分，再补一组消融实验",
                            "quote": "先固定数据划分，再补消融实验",
                        },
                        {"text": "记录中不存在的建议", "quote": "这句话不在组会记录里"},
                    ],
                    "experiment_tasks": [
                        {
                            "text": "整理数据集 v2",
                            "quote": "小王在下周五前整理数据集 v2",
                            "owner": "小王",
                            "due": "下周五",
                        }
                    ],
                    "research_decisions": [
                        {"text": "采用随机种子 42", "quote": "我们采用随机种子 42"}
                    ],
                    "open_questions": [
                        {"text": "是否加入外部对照", "quote": "是否需要加入外部对照"}
                    ],
                }
            )
        )
    elif mode == "meeting_extract_empty":
        model.default = message_reply(
            text=json.dumps(
                {
                    "advisor_suggestions": [],
                    "experiment_tasks": [],
                    "research_decisions": [],
                    "open_questions": [],
                }
            )
        )
    elif mode == "meeting_diagnose":
        model.default = message_reply(
            text=json.dumps(
                {
                    "findings": [
                        {
                            "dimension": "missing_comparison",
                            "severity": "high",
                            "rationale": "回答只报告了自建数据上的结果，没有公开基准对照。",
                            "quote": "没有与公开基准比较",
                            "suggestion": "在公开基准上复现一次，并报告同一数据划分。",
                            "experiment_ids": [],
                            "dataset_ids": [],
                        },
                        {
                            "dimension": "completeness",
                            "severity": "medium",
                            "rationale": "回答没有说明数据规模和划分方式。",
                            "quote": "只在自建数据集上",
                            "suggestion": "",
                            "experiment_ids": [],
                            "dataset_ids": [],
                        },
                        {
                            "dimension": "weak_argument",
                            "severity": "low",
                            "rationale": "这句话不在问答文本里。",
                            "quote": "回答里没有这句话",
                            "suggestion": "",
                            "experiment_ids": [],
                            "dataset_ids": [],
                        },
                    ]
                }
            )
        )
    elif mode == "quality":
        def quality_claim(
            category: str,
            severity: str,
            reason: str,
            quote: str,
        ) -> dict:
            return {
                "category": category,
                "severity": severity,
                "reason": reason,
                "suggested_fix": "改写这一句并补上缺失的前提。",
                "evidence": {
                    "section_id": "draft",
                    "section_title": "草稿",
                    "quote": quote,
                },
            }

        model.default = message_reply(
            text=json.dumps(
                {
                    "claims": [
                        quality_claim(
                            "logic",
                            "high",
                            "这一结论依赖未说明的前提。",
                            "Seed claim with details.",
                        ),
                        quality_claim(
                            "innovation",
                            "medium",
                            "创新点与已有工作的差异没有写清楚。",
                            "Seed claim with details.",
                        ),
                        quality_claim(
                            "logic",
                            "high",
                            "这条意见引用了不存在的原文。",
                            "This sentence is not in the manuscript.",
                        ),
                    ]
                }
            )
        )
    elif mode == "meeting_diagnose_empty":
        model.default = message_reply(text=json.dumps({"findings": []}))


    elif mode in ("debate", "debate_bad"):
        if mode == "debate_bad":
            model.default = message_reply(text="{not json")
        else:
            def debate_reply(body: dict) -> ModelReply:
                # Copy the first evidence prefix the server sent, so the happy path cannot fail
                # because the stub transcribed a quote differently, and add one invented source.
                root = ET.fromstring(f"<root>{body['messages'][0]['content']}</root>")
                source = next(root.iter("source"))
                number = int(source.get("n", "1"))
                text = (source.text or "").strip()
                quote = text[:24] if text else "证据"

                def say(role: str, summary: str, uncertainty: str) -> dict:
                    return {
                        "role": role,
                        "text": summary,
                        "evidence": [
                            {"source": number, "quote": quote},
                            {"source": 999, "quote": quote},
                        ],
                        "uncertainty": uncertainty,
                        "open_questions": ["还需要哪些数据才能判断？"],
                    }

                return message_reply(
                    text=json.dumps(
                        {
                            "turns": [
                                say("proposer", "提议者认为现有证据支持继续检验。", "medium"),
                                say("challenger", "质疑者指出证据缺口和替代解释。", "high"),
                                say("synthesizer", "综合者：现有证据只能部分回答，仍需核实。", "medium"),
                            ]
                        }
                    )
                )

            model.responder = debate_reply
    elif mode in ("method_animation", "method_animation_drop"):
        fields = [
            {"field": "blocks", "value": "4", "quote": "Marker text", "block_number": 1},
            {"field": "d_model", "value": "512", "quote": "Marker text", "block_number": 1},
            {"field": "heads", "value": "8", "quote": "Marker text", "block_number": 1},
            {"field": "ffn_ratio", "value": "4.0", "quote": "Marker text", "block_number": 1},
        ]
        if mode == "method_animation_drop":
            fields.append(
                {
                    "field": "dropout",
                    "value": "0.1",
                    "quote": "This quote is not in the paper.",
                    "block_number": 1,
                }
            )
        model.default = message_reply(
            text=json.dumps(
                {
                    "template": "transformer_stack",
                    "reason": "",
                    "closest_templates": [],
                    "fields": fields,
                }
            )
        )
    elif mode == "method_animation_sorting":
        model.default = message_reply(
            text=json.dumps(
                {
                    "template": "sorting_algorithm",
                    "reason": "",
                    "closest_templates": [],
                    "fields": [
                        {
                            "field": "algorithm",
                            "value": "quick_sort",
                            "quote": "Marker text",
                            "block_number": 1,
                        },
                        {
                            "field": "size",
                            "value": "8",
                            "quote": "Marker text",
                            "block_number": 1,
                        },
                        {
                            "field": "order",
                            "value": "ascending",
                            "quote": "Marker text",
                            "block_number": 1,
                        },
                        {
                            "field": "pivot",
                            "value": "middle",
                            "quote": "Marker text",
                            "block_number": 1,
                        },
                    ],
                }
            )
        )
    elif mode == "method_animation_unsupported":
        model.default = message_reply(
            text=json.dumps(
                {
                    "template": "unsupported",
                    "reason": "这篇论文的方法是图模型，不在标准模板范围内。",
                    "closest_templates": ["cnn_chain"],
                    "fields": [],
                }
            )
        )
    elif mode == "method_animation_empty":
        model.default = message_reply(
            text=json.dumps(
                {
                    "template": "transformer_stack",
                    "reason": "",
                    "closest_templates": [],
                    "fields": [],
                }
            )
        )
    elif mode == "method_animation_invalid":
        model.default = message_reply(
            text=json.dumps(
                {
                    "template": "transformer_stack",
                    "reason": "",
                    "closest_templates": [],
                    "fields": [
                        {
                            "field": "blocks",
                            "value": "4",
                            "quote": "Marker text",
                            "block_number": 1,
                        },
                        {
                            "field": "d_model",
                            "value": "10",
                            "quote": "Marker text",
                            "block_number": 1,
                        },
                        {
                            "field": "heads",
                            "value": "4",
                            "quote": "Marker text",
                            "block_number": 1,
                        },
                        {
                            "field": "ffn_ratio",
                            "value": "4.0",
                            "quote": "Marker text",
                            "block_number": 1,
                        },
                    ],
                }
            )
        )
    elif mode in ("mock_review", "mock_review_bad"):
        if mode == "mock_review_bad":
            model.default = message_reply(text="{not json")
        else:
            def review(persona: str, severity: str, summary: str, anchors: list[dict]) -> dict:
                return {
                    "persona": persona,
                    "summary": summary,
                    "strengths": [f"{persona} 优点"],
                    "weaknesses": [f"{persona} 不足"],
                    "questions": [f"{persona} 需要作者回答的问题"],
                    "severity": severity,
                    "anchors": anchors,
                }

            grounded = [
                {"section_id": "draft", "section_title": "草稿", "quote": "Seed claim"}
            ]
            model.default = message_reply(
                text=json.dumps(
                    {
                        "reviewers": [
                            review(
                                "innovation",
                                "major",
                                "贡献与已有工作的差异需要更清楚。",
                                grounded,
                            ),
                            review("method", "major", "对照与假设说明不足。", grounded),
                            review("experiment", "minor", "缺少消融实验。", grounded),
                            review("writing", "minor", "章节衔接可以更清晰。", grounded),
                            review(
                                "ethics",
                                "none",
                                "数据与代码可用性未说明。",
                                grounded
                                + [
                                    {
                                        "section_id": "draft",
                                        "section_title": "草稿",
                                        "quote": "This sentence is not in the manuscript.",
                                    }
                                ],
                            ),
                        ]
                    }
                )
            )
    elif mode in ("advisor", "advisor_bad_quote"):
        def advisor_reply(body: dict) -> ModelReply:
            # Quote the first real transcript segment the server sent; a bad mode proves the
            # server drops citations that cannot be found verbatim.
            root = ET.fromstring(f"<root>{body['messages'][0]['content']}</root>")
            segment = next(root.iter("segment"))
            quote = segment.text or ""
            if mode == "advisor_bad_quote":
                quote = "This sentence is not in the transcript."
            return message_reply(
                text=json.dumps(
                    {
                        "answerable": True,
                        "answer": "下周按计划进行消融实验。",
                        "citations": [
                            {"segment_id": int(segment.get("n", "1")), "quote": quote}
                        ],
                    }
                )
            )

        model.responder = advisor_reply
    else:
        raise ValueError(f"unknown model mode {mode}")


HOLD_FUNCTION = """
CREATE OR REPLACE FUNCTION e2e_hold_job() RETURNS trigger AS $$
BEGIN
    NEW.next_run_at := now() + interval '1 hour';
    RETURN NEW;
END $$ LANGUAGE plpgsql
"""
DROP_HOLD = "DROP TRIGGER IF EXISTS e2e_hold ON jobs"


def start_control(
    upstream: FakeUpstream, model: FakeModel, database_url: str
) -> ThreadingHTTPServer:
    """A tiny HTTP control surface so Playwright can steer the fake sources between tests.

    GET /reset                      forget handlers, requests seen, cache, cooldowns, call counts
    GET /set?source=X&mode=Y        change one source (see apply_mode)
    GET /model?mode=Y               change what the fake language model answers (apply_model_mode)
    GET /model-seen                 how many requests the fake language model received
    GET /seen?source=X              how many requests that source received since the last reset
    GET /last-query?source=X        the query string of the last request that source received
    GET /hold-jobs                  new parse jobs wait an hour before a worker may take them
    GET /release-jobs               undo /hold-jobs and let waiting jobs run
    GET /alter-anchors              make every annotation remember a different text (see below)
    GET /shift-event?event_id=X&days=N  move one recorded event back N days
    """
    dsn = database_url.replace("postgresql+psycopg://", "postgresql://", 1)

    class Control(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def do_GET(self) -> None:
            parts = urlsplit(self.path)
            query = {k: v[0] for k, v in parse_qs(parts.query).items()}
            status, payload = 200, {"ok": True}
            try:
                if parts.path == "/reset":
                    fresh = FakeUpstream()
                    upstream.handlers = fresh.handlers
                    for name in upstream.seen:
                        upstream.seen[name] = []
                    with psycopg.connect(dsn, autocommit=True) as conn:
                        conn.execute("DELETE FROM search_cache")
                        conn.execute("DELETE FROM source_state")
                        conn.execute("DELETE FROM search_calls")
                        conn.execute(DROP_HOLD)
                elif parts.path == "/set":
                    apply_mode(upstream, query["source"], query["mode"])
                elif parts.path == "/hold-jobs":
                    # A real parse of a small PDF ends in about 0.1 s, too fast for a browser
                    # test to click "cancel". Pushing next_run_at forward keeps the job queued
                    # (the worker only claims jobs that are due) without touching worker code.
                    with psycopg.connect(dsn, autocommit=True) as conn:
                        conn.execute(HOLD_FUNCTION)
                        conn.execute("DROP TRIGGER IF EXISTS e2e_hold ON jobs")
                        conn.execute(
                            "CREATE TRIGGER e2e_hold BEFORE INSERT ON jobs "
                            "FOR EACH ROW EXECUTE FUNCTION e2e_hold_job()"
                        )
                elif parts.path == "/release-jobs":
                    with psycopg.connect(dsn, autocommit=True) as conn:
                        conn.execute(DROP_HOLD)
                        conn.execute(
                            "UPDATE jobs SET next_run_at = now() WHERE status = 'queued'"
                        )
                elif parts.path == "/shift-event":
                    # Move one recorded event back in time so the time machine has days to
                    # group in a browser test. Only rows already written through the API change.
                    with psycopg.connect(dsn, autocommit=True) as conn:
                        conn.execute(
                            "UPDATE research_events "
                            "SET created_at = created_at - make_interval(days => %s) "
                            "WHERE id = %s",
                            (int(query["days"]), query["event_id"]),
                        )
                elif parts.path == "/alter-anchors":
                    # The pdfium parser is deterministic, so re-parsing the same file cannot
                    # change a page. This gives the stored quote a hash no block has, which is
                    # exactly the state a changed page leaves behind (specs/003, L3).
                    with psycopg.connect(dsn, autocommit=True) as conn:
                        conn.execute(
                            "UPDATE notes SET anchor = jsonb_set(anchor, '{content_hash}', "
                            "to_jsonb('sha256:' || repeat('ab', 32))) WHERE anchor IS NOT NULL"
                        )
                elif parts.path == "/model":
                    model.reset()
                    apply_model_mode(model, query["mode"])
                elif parts.path == "/model-seen":
                    payload = {"count": len(model.calls)}
                elif parts.path == "/seen":
                    payload = {"count": upstream.count(query["source"])}
                elif parts.path == "/last-query":
                    seen = upstream.seen[query["source"]]
                    payload = {"query": seen[-1].query if seen else None}
                else:
                    status, payload = 404, {"ok": False}
            except Exception as exc:  # noqa: BLE001 - report to the test instead of hanging it
                status, payload = 500, {"ok": False, "error": repr(exc)}
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", CONTROL_PORT), Control)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def write_fixtures() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    samples = {
        "multipage.pdf": pdf_samples.text_pdf(pages=3),
        "cross-block-annotation.pdf": pdf_samples.cross_block_annotation_pdf(),
        # Padded past the default context budget so K1 exercises private retrieval.
        "late-fact.pdf": pdf_samples.pdf_with_late_fact(min_chars=126_000),
        "unicode-range.pdf": pdf_samples.unicode_annotation_pdf(),
        "figures.pdf": pdf_samples.figure_pdf(),
        "experiment.pdf": pdf_samples.experiment_design_pdf(),
        "formula.pdf": pdf_samples.formula_pdf(),
        "references.pdf": pdf_samples.references_pdf(),

        "experiment-data.pdf": pdf_samples.experiment_data_pdf(),
        "outline.pdf": pdf_samples.outline_pdf(),
        "rotate-0.pdf": pdf_samples.transformed_pdf(),
        "rotate-90.pdf": pdf_samples.transformed_pdf(rotate=90),
        "rotate-180.pdf": pdf_samples.transformed_pdf(rotate=180),
        "rotate-270.pdf": pdf_samples.transformed_pdf(rotate=270),
        "crop.pdf": pdf_samples.transformed_pdf(crop=(30, 300, 330, 590)),
        "crop-rotate-90.pdf": pdf_samples.transformed_pdf(
            rotate=90, crop=(30, 300, 330, 590)
        ),
        "hostile.pdf": pdf_samples.text_pdf(HOSTILE),
        "scanned.pdf": pdf_samples.scanned_pdf(),
        "encrypted.pdf": pdf_samples.encrypted_pdf(),
        "corrupt.pdf": pdf_samples.corrupt_pdf(),
        "not-a-pdf.txt": b"plain text, not a PDF\n",
    }
    for name, data in samples.items():
        (FIXTURES / name).write_bytes(data)


def wait_for(url: str, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"{process.args} exited with {process.returncode}")
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError):
            pass
        time.sleep(0.5)
    raise RuntimeError(f"{url} did not become ready")


@contextmanager
def s3_gateway(binary: str, directory: Path):
    import boto3
    from botocore.config import Config

    access, secret = secrets.token_hex(12), secrets.token_hex(24)
    data = directory / "objects"
    data.mkdir()
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    endpoint = f"http://127.0.0.1:{port}"
    bucket = "researchos-browser-test"
    with (directory / "gateway.log").open("wb") as log, subprocess.Popen(
        [binary, "--port", f"127.0.0.1:{port}", "posix", str(data)],
        env={**os.environ, "ROOT_ACCESS_KEY": access, "ROOT_SECRET_KEY": secret},
        stdout=log,
        stderr=subprocess.STDOUT,
    ) as process:
        try:
            deadline = time.monotonic() + 10
            while True:
                with socket.socket() as probe:
                    if probe.connect_ex(("127.0.0.1", port)) == 0:
                        break
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("S3 acceptance gateway did not start")
                time.sleep(0.1)
            client = boto3.client(
                "s3",
                endpoint_url=endpoint,
                region_name="us-east-1",
                aws_access_key_id=access,
                aws_secret_access_key=secret,
                config=Config(s3={"addressing_style": "path"}),
            )
            try:
                client.create_bucket(Bucket=bucket)
            finally:
                client.close()
            yield {
                "STORAGE_BACKEND": "s3",
                "STORAGE_S3_BUCKET": bucket,
                "STORAGE_S3_ENDPOINT": endpoint,
                "STORAGE_S3_REGION": "us-east-1",
                "AWS_ACCESS_KEY_ID": access,
                "AWS_SECRET_ACCESS_KEY": secret,
                "AWS_SESSION_TOKEN": "",
                "AWS_SECURITY_TOKEN": "",
                "AWS_EC2_METADATA_DISABLED": "true",
            }
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main(argv: list[str]) -> int:
    gateway = os.environ.get("E2E_VERSITYGW")
    if not gateway:
        if os.environ.get("E2E_PRIVATE_MODEL_DIR"):
            # A full-text worker backfills every parse. Start with a clean corpus for this run.
            with tempfile.TemporaryDirectory(prefix="researchos-private-e2e-") as temp:
                directory = Path(temp)
                return run_e2e(argv, directory / "pg", {
                    "STORAGE_BACKEND": "local",
                    "STORAGE_DIR": str(directory / "files"),
                })
        return run_e2e(argv, PGDATA, {"STORAGE_BACKEND": "local"})
    with tempfile.TemporaryDirectory(prefix="researchos-e2e-s3-") as temp:
        directory = Path(temp)
        with s3_gateway(gateway, directory) as env:
            return run_e2e(argv, directory / "pg", {**env, "STORAGE_DIR": str(directory / "scratch")})


def run_e2e(argv: list[str], pgdata: Path, storage_env: dict[str, str]) -> int:
    for port in (API_PORT, WEB_PORT, CONTROL_PORT):
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                raise RuntimeError(f"E2E port {port} already has a listener")
    write_fixtures()
    pgdata.mkdir(parents=True, exist_ok=True)
    with pgserver.get_server(pgdata) as server:
        database_url = server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
        return run_stack(argv, database_url, storage_env)


def run_stack(argv: list[str], database_url: str, storage_env: dict[str, str]) -> int:
    upstream = FakeUpstream().start()
    model = FakeModel().start()
    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "STORAGE_DIR": str(STORAGE),
        **storage_env,
        "ALLOWED_ORIGINS": f"http://localhost:{WEB_PORT},http://127.0.0.1:{WEB_PORT}",
        "ALLOW_REGISTRATION": "true",
        "COOKIE_SECURE": "false",
        "PARSER_DEFAULT": "pdfium",
        "DOCLING_PYTHON": "",
        # The browser run never contacts a real GROBID; READ-05 uses parsed blocks here.
        "GROBID_BASE_URL": "",
        "PARSE_RETRY_BASE_SECONDS": "0",
        "API_ORIGIN": f"http://127.0.0.1:{API_PORT}",
        # Search talks to a local stand-in for the three sources; nothing leaves the machine.
        "ARXIV_BASE_URL": f"{upstream.url}/arxiv",
        "OPENALEX_BASE_URL": f"{upstream.url}/openalex",
        "CROSSREF_BASE_URL": f"{upstream.url}/crossref",
        "PUBMED_BASE_URL": f"{upstream.url}/pubmed",
        "DBLP_BASE_URL": f"{upstream.url}/dblp",
        "SEMANTIC_SCHOLAR_BASE_URL": f"{upstream.url}/semantic_scholar",
        "SEMANTIC_SCHOLAR_API_KEY": "",
        "IEEE_BASE_URL": f"{upstream.url}/ieee",
        "IEEE_API_KEY": "",
        "ACM_BASE_URL": f"{upstream.url}/acm",
        "OPENALEX_API_KEY": "",
        "SEARCH_SOURCE_TIMEOUT_SECONDS": "2",
        "SEARCH_MAX_WAIT_SECONDS": "3",
        "SEARCH_CACHE_TTL_SECONDS": "600",
        "SEARCH_EMBEDDING_BASE_URL": "",
        "SEARCH_EMBEDDING_API_KEY": "",
        "SEARCH_USER_PER_MINUTE": "1000",
        "ARXIV_MIN_INTERVAL_SECONDS": "0.3",
        # The language model is a local stand-in too; no question leaves the machine.
        "ANTHROPIC_API_KEY": "e2e-key-not-a-secret",
        "ANTHROPIC_BASE_URL": model.url,
        # Pinned so a developer's own model settings in .env cannot change the run.
        "MODEL_NAME": "claude-sonnet-5-5",
        "MODEL_MAX_OUTPUT_TOKENS": "4096",
        "PRIVATE_EMBEDDING_MODEL_DIR": os.environ.get("E2E_PRIVATE_MODEL_DIR", ""),
        "PAPERQA_ENABLED": os.environ.get("E2E_PAPERQA_ENABLED", "false"),
        "MODEL_CONTEXT_CHARS": os.environ.get("E2E_MODEL_CONTEXT_CHARS", "120000"),
        "MODEL_USER_PER_MINUTE": "1000",
        "MODEL_USER_PER_DAY": "1000",
        "MODEL_TIMEOUT_SECONDS": "10",
        # Keep the whole project surface on one page for the acceptance suite; production opens
        # the focused overview and the suite's navigation is covered by its own spec.
        "NEXT_PUBLIC_PROJECT_ENTRY": "full",
    }
    control = start_control(upstream, model, database_url)
    npm = shutil.which("npm") or "npm"
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND,
        env=env,
        check=True,
    )
    # Rewrites are compiled into the build, so API_ORIGIN has to be set here.
    subprocess.run([npm, "run", "build"], cwd=WEB, env=env, check=True)

    processes: list[subprocess.Popen] = []
    try:
        api = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "researchos.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(API_PORT),
            ],
            cwd=BACKEND,
            env=env,
        )
        processes.append(api)
        processes.append(
            subprocess.Popen(
                [sys.executable, "-m", "researchos.worker"], cwd=BACKEND, env=env
            )
        )
        processes.append(
            subprocess.Popen(
                [sys.executable, "-m", "researchos.notification_worker"],
                cwd=BACKEND,
                env=env,
            )
        )
        processes.append(subprocess.Popen(
            [sys.executable, "-m", "researchos.analysis_worker"], cwd=BACKEND, env=env
        ))
        wait_for(f"http://127.0.0.1:{API_PORT}/health/ready", api)
        web = subprocess.Popen(
            [shutil.which("node") or "node", str(WEB / "node_modules/next/dist/bin/next"),
             "start", "--hostname", "127.0.0.1", "--port", str(WEB_PORT)],
            cwd=WEB,
            env=env,
        )
        processes.append(web)
        wait_for(f"http://127.0.0.1:{WEB_PORT}/login", web)

        test_env = {
            **env,
            "E2E_BASE_URL": f"http://127.0.0.1:{WEB_PORT}",
            "E2E_FIXTURES": str(FIXTURES),
            "E2E_PYTHON": sys.executable,
            "E2E_CONTROL": f"http://127.0.0.1:{CONTROL_PORT}",
            "E2E_PANDOC": shutil.which(env.get("PANDOC_BINARY", "pandoc")) or "",
            "E2E_REAL_PAPER": str(pdf_samples.REAL_PAPER)
            if pdf_samples.REAL_PAPER.exists()
            else "",
        }
        return subprocess.run(
            [npm, "exec", "--", "playwright", "test", *argv],
            cwd=WEB,
            env=test_env,
            check=False,
        ).returncode
    finally:
        control.shutdown()
        upstream.stop()
        model.stop()
        for process in processes:
            process.terminate()
        for process in processes:
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
