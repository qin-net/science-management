"""Run the pinned PaperQA2 SDK on already authorized, versioned evidence (Spec 045)."""

import asyncio
import logging
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any

from researchos.errors import ApiError
from researchos.model import ModelFailure, ModelResult, RawAnswer

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Passage:
    number: int
    version: str
    page: int
    text: str


class _LocalOnly:
    """PaperQA2 can receive these collaborators but never call a default model."""

    async def call_single(self, **_: Any) -> None:
        raise ValueError("unexpected PaperQA2 model call")

    async def embed_documents(self, *_: Any, **__: Any) -> None:
        raise ValueError("unexpected PaperQA2 embedding call")


@cache
def _sdk():
    # The LiteLLM SDK reads these on its first import. ResearchOS uses its own transport.
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "true"
    os.environ["LITELLM_OFFLINE_MODE"] = "true"
    os.environ["LITELLM_TELEMETRY_DISABLED"] = "true"
    os.environ["LITELLM_TELEMETRY"] = "False"
    import paperqa

    return paperqa


async def _answer(
    passages: Sequence[Passage],
    question: str,
    prompt_for: Callable[[list[int]], str],
    ask_model: Callable[[str], ModelResult[RawAnswer]],
) -> tuple[ModelResult[RawAnswer], list[int]]:
    sdk = _sdk()
    from paperqa.settings import AnswerSettings, ParsingSettings, PromptSettings

    documents = {
        version: sdk.Doc(docname=version, dockey=version, citation="Project PDF")
        for version in dict.fromkeys(passage.version for passage in passages)
    }
    originals = {
        f"page-{passage.page}-block-{passage.number}": passage for passage in passages
    }
    texts = [
        sdk.Text(name=name, doc=documents[passage.version], text=passage.text)
        for name, passage in originals.items()
    ]

    used: list[int] = []
    rendered_prompt: str | None = None

    async def render_context(*, contexts, **_) -> str:
        nonlocal rendered_prompt
        selected = set()
        for context in contexts:
            original = originals.get(context.text.name)
            if (
                original is None
                or context.text.doc.dockey != original.version
                or context.text.text != original.text
            ):
                raise ValueError("PaperQA2 evidence is outside the supplied PDF scope")
            selected.add(original.number)
        if not selected:
            raise ValueError("PaperQA2 did not retain any original passages")
        used[:] = sorted(selected)
        rendered_prompt = prompt_for(used)
        return rendered_prompt

    local_only = _LocalOnly()
    result: ModelResult[RawAnswer] | None = None

    class AnswerModel:
        async def call_single(self, *, messages, name, **_):
            nonlocal result
            if name != "answer" or result is not None or len(messages) != 2 or not used:
                raise ValueError("unexpected PaperQA2 answer call")
            prompt = messages[-1].content
            if not isinstance(prompt, str) or prompt != rendered_prompt:
                raise ValueError("PaperQA2 altered the authorized answer request")
            result = ask_model(prompt)
            return sdk.LLMResult(
                model=result.model,
                text=result.answer.model_dump_json(),
                prompt_count=result.input_tokens,
                completion_count=result.output_tokens,
                cost=0.0,
            )

    settings = sdk.Settings(
        _env_file=None,
        verbosity=0,
        parsing=ParsingSettings(use_doc_details=False, multimodal=False),
        answer=AnswerSettings(
            evidence_retrieval=False,
            evidence_skip_summary=True,
            skip_evidence_citation_strip=True,
            max_concurrent_requests=1,
            get_evidence_if_no_contexts=False,
        ),
        prompts=PromptSettings(system="", qa="{context}", pre=None, post=None),
        custom_context_serializer=render_context,
    )
    docs = sdk.Docs(docs=documents, texts=texts)
    evidence = await docs.aget_evidence(
        question, settings=settings, embedding_model=local_only, summary_llm_model=local_only
    )
    await docs.aquery(
        evidence,
        settings=settings,
        llm_model=AnswerModel(),
        summary_llm_model=local_only,
        embedding_model=local_only,
    )
    if result is None:
        raise ValueError("the PaperQA2 workflow completed without a model answer")
    return result, used


def answer(
    passages: Sequence[Passage],
    question: str,
    prompt_for: Callable[[list[int]], str],
    ask_model: Callable[[str], ModelResult[RawAnswer]],
) -> tuple[ModelResult[RawAnswer], list[int]]:
    try:
        return asyncio.run(_answer(passages, question, prompt_for, ask_model))
    except (ApiError, ModelFailure):
        raise
    except Exception as error:
        # Third-party exceptions can contain source text, prompts or local paths.
        log.warning("PaperQA2 adapter failed (%s)", type(error).__name__)
        raise ModelFailure(
            ApiError(503, "paperqa_unavailable", "the configured PaperQA2 runtime failed"),
            "paperqa_adapter",
        ) from None
