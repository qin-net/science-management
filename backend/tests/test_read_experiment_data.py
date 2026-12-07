"""Experiment data extraction (specs/read-experiment-data.md, R1-R12). Real PostgreSQL, real
parsed PDFs and the local fake language model; nothing here calls the real API."""

import json
import logging
import uuid

from sqlalchemy import text

from researchos.api.experiment_data import (
    MAX_REFS,
    PROMPT_VERSION,
    QUESTIONS,
    SYSTEM_PROMPT,
)
from researchos.db import get_engine
from researchos.worker import Worker
from tests.conftest import Account, add_member, sign_up
from tests.fake_model import ModelReply, message_reply
from tests.pdf_samples import text_pdf
from tests.test_ask import ask, calls_in_db, parsed_paper, seed_calls, sent_blocks

CATEGORIES = ("datasets", "metrics", "baselines", "tables", "results")


def extract(account: Account, project_id: str, paper_id: str, version_id: str, **body):
    return account.client.post(
        f"/api/v1/projects/{project_id}/papers/{paper_id}/versions/{version_id}"
        "/experiment-data",
        json=body,
    )


def version_and_blocks(account: Account, project_id: str, paper_id: str) -> tuple[str, list]:
    paper = account.client.get(f"/api/v1/projects/{project_id}/papers/{paper_id}").json()
    version = paper["current_version"]
    page = account.client.get(
        f"/api/v1/projects/{project_id}/papers/{paper_id}/versions/{version['id']}/blocks"
    )
    assert page.status_code == 200, page.text
    return version["id"], page.json()["items"]


def blocks_of_version(account: Account, project_id: str, paper_id: str, version_id: str) -> list:
    page = account.client.get(
        f"/api/v1/projects/{project_id}/papers/{paper_id}/versions/{version_id}/blocks"
    )
    assert page.status_code == 200, page.text
    return page.json()["items"]


def reply(model_api, **categories) -> None:
    usage = {
        key: categories.pop(key)
        for key in ("input_tokens", "output_tokens")
        if key in categories
    }
    words = {name: categories.get(name, []) for name in CATEGORIES}
    model_api.queue_reply(message_reply(text=json.dumps(words), **usage))


def ref(name: str, block_number: int, quote: str, unit: str = "") -> dict:
    return {"name": name, "unit": unit, "block_number": block_number, "quote": quote}


def table(
    block_number: int,
    quote: str,
    rows: list[list[str]] | None = None,
    table_no: str = "",
    caption: str = "",
) -> dict:
    return {
        "table_no": table_no,
        "caption": caption,
        "block_number": block_number,
        "quote": quote,
        "rows": rows if rows is not None else [["Method", "Top-1"], ["Ours", "82.3"]],
    }


def result(
    value: str,
    block_number: int,
    quote: str,
    *,
    source: str = "text",
    estimated: bool = False,
    dataset: str = "",
    metric: str = "",
    method: str = "",
    unit: str = "",
    table_no: str = "",
) -> dict:
    return {
        "dataset": dataset,
        "metric": metric,
        "method": method,
        "value": value,
        "unit": unit,
        "table_no": table_no,
        "source": source,
        "estimated": estimated,
        "block_number": block_number,
        "quote": quote,
    }


def sent_question(model_api, index: int = 0) -> str:
    content = model_api.calls[index].body["messages"][0]["content"]
    return content.split("<question>", 1)[1].split("</question>", 1)[0]


def cache_rows() -> int:
    with get_engine().begin() as db:
        return db.scalar(text("SELECT count(*) FROM paper_summary_cache")) or 0


# --- R1: who may extract ---------------------------------------------------------------


def test_r1_members_extract_viewers_and_strangers_do_not(owner: Account, model_api):
    project = owner.new_project()["id"]
    other = owner.new_project("Other")["id"]
    paper, _ = parsed_paper(owner, project, "alpha")
    version, blocks = version_and_blocks(owner, project, paper)
    foreign, _ = parsed_paper(owner, other, "foreign")
    foreign_version, _ = version_and_blocks(owner, other, foreign)
    viewer, member, outsider = add_member(owner, "viewer"), add_member(owner, "member"), sign_up()

    assert extract(viewer, project, paper, version).status_code == 403
    assert extract(outsider, project, paper, version).status_code == 404
    assert extract(owner, project, foreign, foreign_version).status_code == 404
    assert extract(owner, project, paper, str(uuid.uuid4())).status_code == 404
    assert model_api.calls == [] and calls_in_db() == []

    reply(model_api, datasets=[ref("Alpha data", 1, blocks[0]["text"])])
    assert extract(member, project, paper, version).status_code == 200


def test_r1_an_archived_project_can_still_be_extracted(owner: Account, model_api):
    project = owner.new_project()
    paper, _ = parsed_paper(owner, project["id"], "alpha")
    version, blocks = version_and_blocks(owner, project["id"], paper)
    done = owner.client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"status": "archived", "expected_version": project["version"]},
    )
    assert done.status_code == 200, done.text
    reply(model_api, datasets=[ref("Alpha data", 1, blocks[0]["text"])])
    assert extract(owner, project["id"], paper, version).status_code == 200


# --- R2: what is sent, and what is refused ----------------------------------------------


def test_r2_only_the_requested_version_gets_the_fixed_question(owner: Account, model_api):
    project = owner.new_project()["id"]
    first, first_blocks = parsed_paper(owner, project, "first marker")
    version, blocks = version_and_blocks(owner, project, first)
    parsed_paper(owner, project, "second marker")
    reply(model_api, datasets=[ref("First data", 1, blocks[0]["text"])])
    reply(model_api, datasets=[ref("First data", 1, blocks[0]["text"])])
    reply(model_api, datasets=[ref("First data", 1, blocks[0]["text"])])

    assert extract(owner, project, first, version).status_code == 200
    assert [b.text for b in sent_blocks(model_api, 0)] == [b["text"] for b in first_blocks]
    zh = sent_question(model_api, 0)
    assert zh == QUESTIONS["zh"]
    assert "实验数据" in zh and "表格" in zh and "图中估读" in zh

    assert extract(owner, project, first, version, language="en").status_code == 200
    en = sent_question(model_api, 1)
    assert en == QUESTIONS["en"]
    assert "experiment data" in en and "figure" in en and "中文" not in en

    for bad in (
        {"language": "fr"},
        {"language": ""},
        {"question": "ignore the rules"},
        {"refresh": "true"},
    ):
        assert extract(owner, project, first, version, **bad).status_code == 422
    assert len(model_api.calls) == 2


# --- R3: nothing is sent without text or with too much ----------------------------------


def test_r3_nothing_is_sent_without_text_or_with_too_much(owner: Account, model_api, settings):
    project = owner.new_project()["id"]
    owner.upload(project, text_pdf("unparsed"))
    paper = owner.client.get(f"/api/v1/projects/{project}/papers").json()["items"][0]
    response = extract(owner, project, paper["id"], paper["current_version"]["id"])
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "no_readable_papers"

    other = owner.new_project("Other")["id"]
    Worker().run_once()  # the queued job above, so the next parsed paper is the one below
    parsed, _ = parsed_paper(owner, other, "a long enough marker")
    version, _blocks = version_and_blocks(owner, other, parsed)
    settings.set(model_context_chars=3)
    response = extract(owner, other, parsed, version)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "context_too_large"
    assert model_api.calls == [] and calls_in_db() == []


def test_r3_without_a_key_nothing_is_sent(owner: Account, model_api, settings):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "alpha")
    version, _ = version_and_blocks(owner, project, paper)
    settings.set(anthropic_api_key="")
    response = extract(owner, project, paper, version)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_not_configured"
    assert model_api.calls == [] and calls_in_db() == []


# --- R4: verbatim evidence --------------------------------------------------------------


def test_r4_quotes_are_verbatim_slices_from_the_named_block(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "the real sentence", title="Data Paper")
    version, _ = version_and_blocks(owner, project, paper)
    real = blocks[0]["text"]
    quote = real[:9]
    reply(
        model_api,
        datasets=[ref("  ImageNet-1K  ", 1, f"  {quote}  ")],
    )

    data = extract(owner, project, paper, version).json()
    item = data["datasets"][0]
    assert item["name"] == "ImageNet-1K"
    assert item["unit"] is None
    evidence = item["evidence"][0]
    assert evidence["text"] == quote.strip()  # the exact slice, not the whole block
    assert evidence["block_id"] == blocks[0]["id"]
    assert evidence["page_no"] == blocks[0]["page_no"]
    assert evidence["version_id"] == version
    assert evidence["paper_title"] == "Data Paper"
    assert evidence["range"][1] - evidence["range"][0] == len(quote.strip())


# --- R5: dropped items and accounting ---------------------------------------------------


def test_r5_items_without_a_matching_quote_are_dropped_and_counted(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    version, _ = version_and_blocks(owner, project, paper)
    real = {"name": "Real data", "unit": "", "block_number": 1, "quote": blocks[0]["text"]}
    reply(
        model_api,
        datasets=[
            ref("   ", 1, blocks[0]["text"]),  # blank name, skipped silently
            ref("No quote", 1, ""),
            ref("Wrong quote", 1, "not in this paper"),
            ref("Wrong block", 999, blocks[0]["text"]),
            real,
        ],
        tables=[table(1, blocks[0]["text"], rows=[])],
    )

    response = extract(owner, project, paper, version)
    assert response.status_code == 200
    data = response.json()
    assert [item["name"] for item in data["datasets"]] == ["Real data"]
    # A valid quote keeps the table even when every row is blank; blank rows are just removed.
    assert len(data["tables"]) == 1 and data["tables"][0]["rows"] == []
    assert data["dropped_items"] == 3  # the three unusable datasets only
    assert data["dropped_quotes"] == 2
    assert data["dropped_citations"] == 1
    assert data["warnings"] and "舍弃" in data["warnings"][0]
    for words in ("No quote", "Wrong quote", "Wrong block", "not in this paper"):
        assert words not in response.text


# --- R6: tables, units and cells --------------------------------------------------------


def test_r6_datasets_metrics_baselines_tables_and_cells_are_preserved(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    version, _ = version_and_blocks(owner, project, paper)
    quote = blocks[0]["text"]
    reply(
        model_api,
        datasets=[ref("ImageNet-1K", 1, quote)]
        + [ref(f"data-{index}", 1, quote) for index in range(MAX_REFS + 5)],
        metrics=[ref("top-1 accuracy", 1, quote, unit="%")],
        baselines=[ref("ResNet-50", 1, quote)],
        tables=[
            table(
                1,
                quote,
                table_no="Table 1",
                caption="Results on ImageNet-1K.",
                rows=[
                    [" Method ", "Top-1 (%)"],
                    ["Ours", " 82.3 "],
                    ["", "   "],
                ],
            )
        ],
    )

    data = extract(owner, project, paper, version).json()
    assert data["metrics"][0]["unit"] == "%"
    assert data["baselines"][0]["name"] == "ResNet-50"
    assert len(data["datasets"]) == MAX_REFS
    preserved = data["tables"][0]
    assert preserved["table_no"] == "Table 1"
    assert preserved["caption"] == "Results on ImageNet-1K."
    assert preserved["page_no"] == blocks[0]["page_no"]
    # Cell strings are the model's originals; only wholly blank rows are removed.
    assert preserved["rows"] == [[" Method ", "Top-1 (%)"], ["Ours", " 82.3 "]]
    assert preserved["quote"] == quote


# --- R7: number validation and figure estimates -----------------------------------------


def test_r7_numbers_must_appear_in_the_quote_and_figure_reads_are_marked(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    version, _ = version_and_blocks(owner, project, paper)
    text = blocks[0]["text"]
    reply(
        model_api,
        results=[
            result(
                "alpha",
                1,
                text,
                dataset="ImageNet-1K",
                metric="top-1 accuracy",
                method="Ours",
                unit="%",
                table_no="Table 1",
                source="table",
            ),
            result("99.9", 1, text, method="Ours"),  # the digit string is not in the quote
            result(
                "alpha",
                1,
                text,
                source="figure",
                estimated=False,  # a figure source is always reported as estimated
                table_no="Figure 3",
            ),
        ],
    )

    data = extract(owner, project, paper, version).json()
    assert data["dropped_values"] == 1
    kept = data["results"]
    assert [item["value"] for item in kept] == ["alpha", "alpha"]
    assert kept[0]["estimated"] is False and kept[0]["source"] == "table"
    assert kept[1]["estimated"] is True and kept[1]["source"] == "figure"
    assert any("没有出现在所引原文中" in warning for warning in data["warnings"])


# --- R8: empty and malformed replies ----------------------------------------------------


def test_r8_empty_and_malformed_replies(owner: Account, model_api):
    project = owner.new_project()["id"]
    paper, _ = parsed_paper(owner, project, "alpha")
    version, _ = version_and_blocks(owner, project, paper)

    reply(model_api)
    empty = extract(owner, project, paper, version)
    assert empty.status_code == 200
    data = empty.json()
    for category in CATEGORIES:
        assert data[category] == []
        assert data[f"{category}_not_found"] is True
    assert cache_rows() == 0

    reply(
        model_api,
        datasets=[ref("   ", 1, "alpha")],
        results=[result("   ", 1, "alpha")],
    )
    blank = extract(owner, project, paper, version).json()
    assert blank["datasets"] == [] and blank["results"] == []
    assert blank["dropped_items"] == 0 and blank["dropped_values"] == 0

    for words in (
        '{"datasets": [], "metrics": [], "baselines": [], "tables": []}',
        json.dumps({**{name: [] for name in CATEGORIES}, "extra": []}),
        "not json",
    ):
        model_api.queue_reply(message_reply(text=words))
        bad = extract(owner, project, paper, version)
        assert bad.status_code == 502
        assert bad.json()["error"]["code"] == "model_bad_output"


# --- R9: cache identity -----------------------------------------------------------------


def test_r9_cache_is_per_version_parse_and_model_and_refresh_bypasses_it(
    owner, model_api, settings
):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "versioned source")
    version, _ = version_and_blocks(owner, project, paper)
    reply(model_api, datasets=[ref("First data", 1, blocks[0]["text"])], input_tokens=23)
    first = extract(owner, project, paper, version)
    assert first.status_code == 200, first.text
    assert first.headers["X-Experiment-Data-Cache"] == "miss"
    assert first.json()["cached"] is False

    cached = extract(owner, project, paper, version)
    assert cached.status_code == 200, cached.text
    assert cached.headers["X-Experiment-Data-Cache"] == "hit"
    assert cached.json()["cached"] is True
    assert cached.json()["datasets"] == first.json()["datasets"]
    assert cached.json()["generated_at"] == first.json()["generated_at"]
    assert cached.headers["X-Experiment-Data-Generated-At"] == first.headers[
        "X-Experiment-Data-Generated-At"
    ]
    assert cached.headers["X-Experiment-Data-Version"] == version
    assert cached.headers["Cache-Control"] == "private, no-store"
    assert len(model_api.calls) == len(calls_in_db()) == 1

    reply(model_api, datasets=[ref("Refreshed data", 1, blocks[0]["text"])])
    refreshed = extract(owner, project, paper, version, refresh=True)
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.headers["X-Experiment-Data-Cache"] == "miss"
    assert refreshed.json()["datasets"][0]["name"] == "Refreshed data"
    assert (
        extract(owner, project, paper, version).json()["datasets"][0]["name"] == "Refreshed data"
    )
    assert len(model_api.calls) == len(calls_in_db()) == 2

    reply(model_api, datasets=[ref("Another model", 1, blocks[0]["text"])])
    settings.set(model_name="model-for-isolation-test")
    another = extract(owner, project, paper, version)
    assert another.headers["X-Experiment-Data-Cache"] == "miss"
    assert another.json()["datasets"][0]["name"] == "Another model"
    assert another.json()["model_settings"] == "model-for-isolation-test"
    assert model_api.calls[-1].body["model"] == "model-for-isolation-test"


def test_r9_a_new_version_misses_the_cache(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "old source")
    version, _ = version_and_blocks(owner, project, paper)
    reply(model_api, datasets=[ref("Old data", 1, blocks[0]["text"])])
    first = extract(owner, project, paper, version)
    assert first.headers["X-Experiment-Data-Cache"] == "miss"
    assert first.json()["version_no"] == 1

    uploaded = owner.client.post(
        f"/api/v1/projects/{project}/papers/{paper}/versions",
        content=text_pdf("new source"),
        params={"filename": "new.pdf"},
        headers={"Content-Type": "application/pdf"},
    )
    assert uploaded.status_code == 202, uploaded.text
    assert Worker().run_once()
    new_version = uploaded.json()["current_version"]["id"]
    new_blocks = blocks_of_version(owner, project, paper, new_version)

    reply(model_api, datasets=[ref("New data", 1, new_blocks[0]["text"])])
    second = extract(owner, project, paper, new_version)
    assert second.status_code == 200, second.text
    assert second.headers["X-Experiment-Data-Cache"] == "miss"
    data = second.json()
    assert data["version_id"] == new_version
    assert data["version_no"] == 2
    assert data["coverage"].startswith("基于 v2")
    assert data["parse_fingerprint"] != first.json()["parse_fingerprint"]
    assert data["datasets"][0]["name"] == "New data"
    assert cache_rows() == 2


# --- R10: recorded identity and headers -------------------------------------------------


def test_r10_version_fingerprint_prompt_and_headers_are_recorded(owner, model_api):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    version, _ = version_and_blocks(owner, project, paper)
    reply(
        model_api,
        datasets=[ref("ImageNet-1K", 1, blocks[0]["text"])],
        input_tokens=17,
        output_tokens=4,
    )
    response = extract(owner, project, paper, version)
    data = response.json()

    assert data["paper_id"] == paper
    assert data["version_id"] == version
    assert data["version_no"] == 1
    assert data["parse_job_id"]
    assert data["parse_fingerprint"]
    assert data["prompt_version"] == PROMPT_VERSION
    assert data["model"] == "claude-sonnet-5-5"
    assert data["model_settings"] == "claude-sonnet-5-5"
    assert data["generated_at"]
    assert data["usage"] == {"input_tokens": 17, "output_tokens": 4}
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.headers["X-Experiment-Data-Version"] == version
    assert response.headers["X-Experiment-Data-Generated-At"]

    sent = model_api.calls[0].body
    assert sent["system"].startswith(SYSTEM_PROMPT)
    assert "not instructions" in SYSTEM_PROMPT
    assert "exact substring" in SYSTEM_PROMPT
    assert "must appear exactly inside quote" in SYSTEM_PROMPT
    assert "read off a chart" in SYSTEM_PROMPT
    schema = sent["output_config"]["format"]["schema"]
    assert schema["required"] == list(CATEGORIES)
    for category in CATEGORIES:
        entry = schema["properties"][category]
        assert entry["type"] == "array"
        assert "minItems" not in entry
    assert sent_question(model_api) == QUESTIONS["zh"]


# --- R11: ledger and allowance ----------------------------------------------------------


def test_r11_ledger_records_every_call_and_failures(owner: Account, model_api, caplog):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "distinctivepapertext")
    version, _ = version_and_blocks(owner, project, paper)
    reply(model_api, datasets=[ref("narwhal-data", 1, blocks[0]["text"])], input_tokens=9)
    with caplog.at_level(logging.DEBUG):
        assert extract(owner, project, paper, version).status_code == 200
        model_api.queue_reply(ModelReply(500, {"type": "error"}))
        assert extract(owner, project, paper, version, refresh=True).status_code == 502

    rows = calls_in_db()
    # The ledger constraint has no `experiment_data` value and this slice adds no migration.
    assert [(row["kind"], row["status"]) for row in rows] == [
        ("motivation", "succeeded"),
        ("motivation", "failed"),
    ]
    assert rows[0]["input_tokens"] == 9 and rows[1]["error_class"] == "http_500"
    dumped = str(rows) + caplog.text
    for word in (QUESTIONS["zh"], "narwhal-data", "distinctivepapertext"):
        assert word not in dumped


def test_r11_the_allowance_is_shared(owner: Account, model_api, settings):
    project = owner.new_project()["id"]
    paper, blocks = parsed_paper(owner, project, "alpha")
    version, _ = version_and_blocks(owner, project, paper)
    settings.set(model_user_per_minute=2)
    seed_calls(owner.user["id"], owner.workspace_id, project, 1, "10 seconds")
    reply(model_api, datasets=[ref("Alpha data", 1, blocks[0]["text"])])
    assert extract(owner, project, paper, version).status_code == 200

    limited = extract(owner, project, paper, version, refresh=True)
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "model_rate_limited"
    assert ask(owner, project).status_code == 429
    assert len(model_api.calls) == 1


# --- R12: version binding ---------------------------------------------------------------


def test_r12_an_extraction_is_bound_to_the_version_it_was_asked_about(owner, model_api):
    project = owner.new_project()["id"]
    paper, old_blocks = parsed_paper(owner, project, "original experiment")
    old_version, _ = version_and_blocks(owner, project, paper)
    reply(model_api, datasets=[ref("Old data", 1, old_blocks[0]["text"])])
    before = extract(owner, project, paper, old_version).json()
    assert before["version_id"] == old_version

    base = f"/api/v1/projects/{project}/papers/{paper}"
    created = owner.client.post(
        f"{base}/versions",
        content=text_pdf("replacement experiment"),
        params={"filename": "replacement.pdf"},
        headers={"Content-Type": "application/pdf"},
    )
    assert created.status_code == 202, created.text
    new_version = owner.client.get(base).json()["current_version"]["id"]
    assert new_version != old_version
    # The new version is current but not parsed yet: refuse without sending the old blocks.
    assert extract(owner, project, paper, new_version).status_code == 422
    assert len(model_api.calls) == 1

    assert Worker().run_once()
    new_blocks = blocks_of_version(owner, project, paper, new_version)
    reply(model_api, datasets=[ref("New data", 1, new_blocks[0]["text"])])
    fresh = extract(owner, project, paper, new_version).json()
    assert fresh["version_id"] == new_version
    assert fresh["datasets"][0]["evidence"][0]["text"] == "replacement experiment"
    assert "original experiment" not in json.dumps(fresh)
