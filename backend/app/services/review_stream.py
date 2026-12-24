"""DeepSeek streaming adapters that expose only content-free progress signals."""

import logging
from time import perf_counter

from langchain_openai import ChatOpenAI

from backend.app.services.model_gateway import (
    check_deadline, cloud_response_budget, validate_model_messages,
)

logger = logging.getLogger(__name__)
REVIEW_STREAM_MAX_BYTES = 4 * 1024 * 1024
REVIEW_CONTENT_MAX_CHARS = 32000


class ReviewStreamError(ValueError):
    pass


class ReviewChatOpenAI(ChatOpenAI):
    def _convert_chunk_to_generation_chunk(self, chunk, default_chunk_class, base_generation_info):
        choices = chunk.get("choices") or []
        if choices:
            delta = choices[0].get("delta") or {}
            reasoning = delta.get("reasoning_content")
            if isinstance(reasoning, str) and reasoning:
                callback = getattr(self, "_review_reasoning_started", None)
                if callback is not None:
                    try:
                        callback()
                    except Exception as error:
                        logger.warning("Review reasoning signal failed (%s)", type(error).__name__)
            chunk = {**chunk, "choices": [{
                **choice,
                "delta": {key: value for key, value in (choice.get("delta") or {}).items()
                          if key != "reasoning_content"},
            } for choice in choices]}
        return super()._convert_chunk_to_generation_chunk(
            chunk, default_chunk_class, base_generation_info,
        )


def invoke_model_stream(llm, messages, *, attempt, progress, timings=None):
    validate_model_messages(messages)
    started = perf_counter()

    def emit(event):
        progress(event, {"attempt": attempt})

    def reasoning_started():
        nonlocal reasoning_seen
        if not reasoning_seen:
            reasoning_seen = True
            emit("reasoning_started")

    reasoning_seen = False
    content_seen = False
    parts = []
    content_chars = 0
    finish_reason = None
    previous_callback = getattr(llm, "_review_reasoning_started", None)
    llm._review_reasoning_started = reasoning_started
    stream = None
    try:
        emit("generation_started")
        with cloud_response_budget(REVIEW_STREAM_MAX_BYTES):
            stream = llm.stream(messages)
            for chunk in stream:
                check_deadline()
                metadata = getattr(chunk, "response_metadata", {})
                next_finish = metadata.get("finish_reason") if isinstance(metadata, dict) else None
                if finish_reason is not None:
                    if next_finish is not None:
                        raise ReviewStreamError("duplicate or conflicting finish reason")
                    if chunk.content:
                        raise ReviewStreamError("content received after finish")
                    if getattr(chunk, "usage_metadata", None) is None:
                        raise ReviewStreamError("unexpected chunk after finish")
                    continue
                if next_finish is not None:
                    if next_finish != "stop":
                        raise ReviewStreamError("review stream did not complete normally")
                    finish_reason = next_finish
                content = chunk.content
                if isinstance(content, str) and content:
                    if not content_seen:
                        content_seen = True
                        emit("content_started")
                    content_chars += len(content)
                    if content_chars > REVIEW_CONTENT_MAX_CHARS:
                        raise ReviewStreamError("review output exceeds character budget")
                    parts.append(content)
    finally:
        llm._review_reasoning_started = previous_callback
        if stream is not None:
            close = getattr(stream, "close", None)
            if callable(close):
                close()
        if timings is not None:
            timings.setdefault("invoke_ms", []).append(round((perf_counter() - started) * 1000, 3))
    check_deadline()
    if finish_reason is None:
        raise ReviewStreamError("review stream missing finish reason")
    if finish_reason != "stop":
        raise ReviewStreamError("review stream did not complete normally")
    return "".join(parts)
