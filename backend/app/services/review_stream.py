"""DeepSeek streaming adapters that expose only content-free progress signals."""

import logging
from dataclasses import dataclass
from time import perf_counter

from langchain_openai import ChatOpenAI

from backend.app.services.model_gateway import (
    ResponseStats, check_deadline, cloud_response_budget, validate_model_messages,
)

logger = logging.getLogger(__name__)
REVIEW_STREAM_MAX_BYTES = 8 * 1024 * 1024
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


@dataclass
class _ReviewStats(ResponseStats):
    sdk_chunks: int = 0
    reasoning_ms: int | None = None
    content_ms: int | None = None
    content_chars: int = 0
    finish: str = "none"


def _log_stream(stats, attempt, error=None):
    # Only static source labels and numeric line numbers, never traceback text,
    # exception arguments, paths, provider IDs or arbitrary finish strings.
    try:
        source, line, category = "none", 0, "complete"
        if error is not None:
            tb = error.__traceback__
            while tb and tb.tb_next:
                tb = tb.tb_next
            module = tb.tb_frame.f_globals.get("__name__", "") if tb else ""
            line = tb.tb_lineno if tb else 0
            source = {
                __name__: "review_stream",
                "backend.app.services.model_gateway": "model_gateway",
                "langchain_core.language_models.chat_models": "langchain_core.chat_models",
                "langchain_core.messages.ai": "langchain_core.messages.ai",
                "langchain_core.utils._merge": "langchain_core.merge",
                "langchain_core.outputs.chat_generation": "langchain_core.chat_generation",
                "langchain_openai.chat_models.base": "langchain_openai.base",
                "openai._streaming": "openai.streaming",
                "openai._base_client": "openai.base_client",
                "openai._response": "openai.response",
                "httpx._models": "httpx.models",
                "httpx._transports.default": "httpx.transport",
                "httpcore._sync.http11": "httpcore.http11",
                "httpcore._backends.sync": "httpcore.sync",
            }.get(module, "other")
            category = stats.rejection or (
                "stream_validation" if isinstance(error, ReviewStreamError)
                else "sdk" if source.startswith(("langchain", "openai"))
                else "transport" if source.startswith(("httpx.", "httpcore."))
                else "gateway" if source == "model_gateway"
                else "other"
            )
        logger.warning(
            "Review stream diagnostics attempt=%d result=%s source=%s:%d elapsed_ms=%d "
            "wire_bytes=%d limit_bytes=%s wire_chunks=%d last_wire_ms=%s "
            "sdk_chunks=%d first_reasoning_ms=%s first_content_ms=%s content_chars=%d finish=%s",
            attempt, category, source, line, stats.elapsed_ms(), stats.received, stats.limit,
            stats.chunks, stats.last_ms, stats.sdk_chunks, stats.reasoning_ms,
            stats.content_ms, stats.content_chars, stats.finish,
        )
    except Exception:
        # Observability must never replace a generation result or its exception.
        pass


def invoke_model_stream(llm, messages, *, attempt, progress, timings=None):
    stats = _ReviewStats()
    try:
        result = _collect_stream(llm, messages, attempt, progress, timings, stats)
    except Exception as error:
        _log_stream(stats, attempt, error)
        raise
    _log_stream(stats, attempt)
    return result


def _collect_stream(llm, messages, attempt, progress, timings, stats):
    validate_model_messages(messages)
    started = perf_counter()

    def emit(event):
        progress(event, {"attempt": attempt})

    def reasoning_started():
        if stats.reasoning_ms is None:
            stats.reasoning_ms = stats.elapsed_ms()
            emit("reasoning_started")

    parts = []
    finish_reason = None
    previous_callback = getattr(llm, "_review_reasoning_started", None)
    llm._review_reasoning_started = reasoning_started
    stream = None
    try:
        emit("generation_started")
        with cloud_response_budget(REVIEW_STREAM_MAX_BYTES, stats=stats):
            stream = llm.stream(messages)
            for chunk in stream:
                stats.sdk_chunks += 1
                check_deadline()
                metadata = getattr(chunk, "response_metadata", {})
                next_finish = metadata.get("finish_reason") if isinstance(metadata, dict) else None
                if next_finish is not None:
                    stats.finish = next_finish if type(next_finish) is str and next_finish in (
                        "stop", "length", "content_filter", "tool_calls"
                    ) else "other"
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
                    if stats.content_ms is None:
                        stats.content_ms = stats.elapsed_ms()
                        emit("content_started")
                    stats.content_chars += len(content)
                    if stats.content_chars > REVIEW_CONTENT_MAX_CHARS:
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
