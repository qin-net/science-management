"""The gateway compatibility layer: schema restatement and Markdown-fence recovery.

Native Anthropic enforces ``output_config``. Compatible gateways may accept the field and
ignore it, and often wrap the JSON object in a code fence. These tests pin the behaviour that
keeps every structured prompt usable on both kinds of provider without fabricating results.
"""

import json
import uuid

import pytest
from pydantic import ValidationError

from researchos import lab_direction, model
from researchos.config import get_settings
from tests.fake_model import ModelReply, message_reply


def _segment_answer() -> str:
    return json.dumps(
        {"answerable": True, "segments": [{"text": "一个回答", "block_numbers": [1]}]}
    )


def _ask() -> model.ModelResult[model.RawAnswer]:
    return model.ask(
        get_settings(),
        '<documents><block n="1">水在标准大气压下 100 摄氏度沸腾。</block></documents>'
        "\n问题：多少度？",
    )


def test_call_restates_the_schema_in_the_system_prompt(model_api):
    model_api.queue_reply(message_reply(text=_segment_answer()))
    result = _ask()

    assert result.answer.answerable is True
    sent = model_api.calls[0].body
    assert sent["system"].startswith(model.SYSTEM_PROMPT)
    assert model.json_contract(model.ANSWER_SCHEMA) in sent["system"]
    # The provider-native field stays in place for gateways that do honour it.
    assert sent["output_config"]["format"]["schema"] == model.ANSWER_SCHEMA


def test_output_config_can_be_disabled(model_api, settings):
    settings.set(model_send_output_config=False)
    model_api.queue_reply(message_reply(text=_segment_answer()))
    _ask()
    sent = model_api.calls[0].body
    assert "output_config" not in sent
    assert model.json_contract(model.ANSWER_SCHEMA) in sent["system"]


def test_call_recovers_json_from_a_markdown_fence(model_api):
    model_api.queue_reply(message_reply(text="```json\n" + _segment_answer() + "\n```"))
    assert _ask().answer.segments[0].text == "一个回答"


def test_call_recovers_json_surrounded_by_prose(model_api):
    model_api.queue_reply(
        message_reply(text="好的，结果如下：\n" + _segment_answer() + "\n以上。")
    )
    assert _ask().answer.answerable is True


def test_call_still_rejects_output_without_json(model_api):
    model_api.queue_reply(message_reply(text="抱歉，我无法回答。"))
    with pytest.raises(model.ModelFailure) as failure:
        _ask()
    assert failure.value.error_class == "bad_output"


def test_transient_bad_output_is_retried_once(model_api, settings):
    settings.set(model_max_attempts=2, model_retry_base_seconds=0)
    model_api.queue_reply(message_reply(text="not json at all"))
    model_api.queue_reply(message_reply(text=_segment_answer()))
    assert _ask().answer.answerable is True
    assert len(model_api.calls) == 2


def test_default_single_attempt_is_not_retried(model_api, settings):
    settings.set(model_max_attempts=1, model_retry_base_seconds=0)
    model_api.queue_reply(message_reply(text="not json at all"))
    model_api.queue_reply(message_reply(text=_segment_answer()))
    with pytest.raises(model.ModelFailure):
        _ask()
    assert len(model_api.calls) == 1


def test_a_refusal_is_never_retried(model_api, settings):
    settings.set(model_max_attempts=3, model_retry_base_seconds=0)
    model_api.queue_reply(
        ModelReply(
            body={
                "stop_reason": "refusal",
                "content": [{"type": "text", "text": "no"}],
            }
        )
    )
    with pytest.raises(model.ModelFailure) as failure:
        _ask()
    assert failure.value.error_class == "refusal"
    assert len(model_api.calls) == 1


def test_a_busy_relay_is_retried(model_api, settings):
    settings.set(model_max_attempts=2, model_retry_base_seconds=0)
    model_api.queue_reply(ModelReply(status=503, body={}, headers={"retry-after": "0"}))
    model_api.queue_reply(message_reply(text=_segment_answer()))
    assert _ask().answer.answerable is True
    assert len(model_api.calls) == 2


def test_complete_text_retries_a_busy_relay(model_api, settings):
    settings.set(model_max_attempts=2, model_retry_base_seconds=0)
    model_api.queue_reply(ModelReply(status=503, body={}))
    model_api.queue_reply(message_reply(text="hello"))
    text = model.complete_text(get_settings(), system=None, user_message="hi")
    assert text == "hello"
    assert len(model_api.calls) == 2


def test_complete_text_refusal_is_not_retried(model_api, settings):
    settings.set(model_max_attempts=3, model_retry_base_seconds=0)
    model_api.queue_reply(
        ModelReply(
            body={
                "stop_reason": "refusal",
                "content": [{"type": "text", "text": "no"}],
            }
        )
    )
    with pytest.raises(model.ModelFailure) as failure:
        model.complete_text(get_settings(), system=None, user_message="hi")
    assert failure.value.error_class == "refusal"
    assert len(model_api.calls) == 1


def test_exhausted_attempts_surface_the_last_failure(model_api, settings):
    settings.set(model_max_attempts=2, model_retry_base_seconds=0)
    model_api.queue_reply(ModelReply(status=503, body={}))
    model_api.queue_reply(ModelReply(status=503, body={}))
    with pytest.raises(model.ModelFailure) as failure:
        _ask()
    assert failure.value.error_class == "http_503"
    assert len(model_api.calls) == 2


def test_call_sends_both_auth_headers(model_api):
    model_api.queue_reply(message_reply(text=_segment_answer()))
    _ask()
    headers = model_api.calls[0].headers
    assert headers["x-api-key"] == "test-key-not-a-secret"
    assert headers["authorization"] == "Bearer test-key-not-a-secret"


def test_missing_stop_reason_is_tolerated(model_api):
    model_api.queue_reply(
        ModelReply(
            body={
                "model": "claude-sonnet-5-5",
                "content": [{"type": "text", "text": _segment_answer()}],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            }
        )
    )
    assert _ask().answer.answerable is True


def test_openai_usage_names_are_mapped(model_api):
    model_api.queue_reply(
        ModelReply(
            body={
                "model": "claude-sonnet-5-5",
                "content": [{"type": "text", "text": _segment_answer()}],
                "stop_reason": "end_turn",
                "usage": {"prompt_tokens": 7, "completion_tokens": 3},
            }
        )
    )
    result = _ask()
    assert result.input_tokens == 7
    assert result.output_tokens == 3


def test_unwrap_json_leaves_a_bare_object_untouched():
    bare = '{"ok": true}'
    assert model.unwrap_json(bare) == bare
    assert model.unwrap_json("```\n" + bare + "\n```") == bare


def _valid_report() -> dict:
    paper_id = str(uuid.uuid4())
    return {
        "directions": [
            {
                "name": "方向",
                "summary": "摘要",
                "paper_ids": [paper_id],
                "reasons": [],
                "evolution": [],
            }
        ],
        "gaps": [
            {
                "description": "空白",
                "kind": "stated_limitation",
                "evidence": [{"paper_id": paper_id, "quote": "原文"}],
            }
        ],
        "questions": [
            {
                "question": "问题？",
                "rationale": "理由",
                "gap_index": 0,
                "evidence_paper_ids": [paper_id],
                "unknowns": [],
                "validation_path": "验证路径",
            }
        ],
        "risks": [],
        "next_actions": [],
    }


def test_lab_direction_schema_bounds_match_the_parser():
    """The JSON Schema must encode the Pydantic minimums, or a schema-compliant answer
    (empty arrays) is rejected after the model call."""
    report = _valid_report()
    lab_direction.ReportIn.model_validate(report)

    properties = lab_direction.REPORT_SCHEMA["properties"]
    for section, maximum in (("directions", 8), ("gaps", 10), ("questions", 10)):
        assert properties[section]["minItems"] == 1
        assert properties[section]["maxItems"] == maximum

    empty = dict(report, directions=[], gaps=[], questions=[])
    with pytest.raises(ValidationError):
        lab_direction.ReportIn.model_validate(empty)
