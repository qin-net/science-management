"""Bounded, optional CPU reranking of already retrieved literature metadata."""

import logging
import threading
from functools import lru_cache
from pathlib import Path
from time import monotonic

from researchos.literature.merge import Merged

SEMANTIC = "multilingual_e5_cosine"
FUSION = "reciprocal_rank_fusion"
BATCH_SIZE = 4
MAX_CANDIDATES = 75
MAX_INPUT_CHARS = 4000

logger = logging.getLogger(__name__)
_slot = threading.BoundedSemaphore(1)


@lru_cache(maxsize=2)
def _load(model_dir: str, max_length: int = 192, *, memory_arena: bool = True):
    # Import the optional extra only after an operator configures local weights.
    from onnxruntime import InferenceSession, SessionOptions
    from tokenizers import Tokenizer

    path = Path(model_dir)
    tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=max_length)
    padding = tokenizer.token_to_id("<pad>")
    if padding is None:
        raise ValueError("missing padding identifier")
    options = SessionOptions()
    options.enable_cpu_mem_arena = memory_arena
    options.enable_mem_pattern = memory_arena
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    return (
        tokenizer,
        padding,
        InferenceSession(
            str(path / "model.onnx"), sess_options=options, providers=["CPUExecutionProvider"]
        ),
    )


def _vectors(tokenizer, padding: int, session, texts: list[str]):
    import numpy as np

    tokens = [tokenizer.encode(text) for text in texts]
    width = max(len(item.ids) for item in tokens)
    ids = np.full((len(tokens), width), padding, dtype=np.int64)
    mask = np.zeros_like(ids)
    types = np.zeros_like(ids)
    for row, item in enumerate(tokens):
        length = len(item.ids)
        ids[row, :length] = item.ids
        mask[row, :length] = 1
        types[row, :length] = item.type_ids
    inputs = {"input_ids": ids, "attention_mask": mask, "token_type_ids": types}
    hidden = session.run(["last_hidden_state"], inputs)[0]
    # Normalizing the masked sum is equivalent to normalizing its positive scalar mean.
    pooled = np.sum(hidden * mask[..., None].astype(np.float32), axis=1)
    return pooled / np.linalg.norm(pooled, axis=1, keepdims=True)


def passage_texts(candidates: list[Merged], char_limit: int) -> list[tuple[int, str]]:
    return [
        (index, content[:char_limit])
        for index, item in enumerate(candidates)
        if (
            content := "\n".join(
                part.strip() for part in (item.title, item.abstract) if part
            ).strip()
        )
    ]


def rerank(
    model_dir: str, budget: float, query: str, candidates: list[Merged]
) -> tuple[str, list[tuple[Merged, float | None]]]:
    """Return a stable cosine ordering or the complete original fusion ordering."""
    fallback: list[tuple[Merged, float | None]] = [(item, None) for item in candidates]
    if not model_dir:
        return "disabled", fallback
    if len(candidates) > MAX_CANDIDATES:
        return "budget_exceeded", fallback

    passages = [
        (index, "passage: " + content)
        for index, content in passage_texts(candidates, MAX_INPUT_CHARS)
    ]
    if not passages:
        return "no_text", fallback
    if not _slot.acquire(blocking=False):
        return "busy", fallback

    deadline = monotonic() + budget
    try:
        import numpy as np

        tokenizer, padding, session = _load(model_dir)
        query_vector = _vectors(tokenizer, padding, session, ["query: " + query])[0]
        ranked = list(fallback)
        for start in range(0, len(passages), BATCH_SIZE):
            if monotonic() >= deadline:
                return "budget_exceeded", fallback
            batch = passages[start : start + BATCH_SIZE]
            values = (
                _vectors(tokenizer, padding, session, [text for _, text in batch]) @ query_vector
            )
            if not np.isfinite(values).all():
                raise ValueError("non-finite relevance")
            for (index, _), value in zip(batch, values, strict=True):
                ranked[index] = candidates[index], max(-1.0, min(1.0, float(value)))
        if monotonic() >= deadline:
            return "budget_exceeded", fallback
    except Exception as error:
        logger.warning("literature ranking unavailable (%s)", type(error).__name__)
        return "unavailable", fallback
    finally:
        _slot.release()
    ranked.sort(key=lambda row: -row[1] if row[1] is not None else float("inf"))
    return "semantic", ranked
